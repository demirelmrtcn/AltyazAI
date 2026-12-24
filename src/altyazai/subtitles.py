"""Altyazı okuma/yazma, bölme ve videoya gömme."""
import html
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass
class Segment:
    start: float
    end: float
    text: str


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _ts(t: float, sep: str = ",") -> str:
    ms = round(max(t, 0) * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def _sec(s: str) -> float:
    s = s.replace(",", ".")
    parts = [float(p) for p in s.split(":")]
    h, m, sec = ([0] * (3 - len(parts)) + parts)
    return h * 3600 + m * 60 + sec


def write_srt(segments: list[Segment], path) -> None:
    out = [f"{i}\n{_ts(s.start)} --> {_ts(s.end)}\n{s.text}\n" for i, s in enumerate(segments, 1)]
    Path(path).write_text("\n".join(out), encoding="utf-8")


_TIME = re.compile(r"^\s*([\d:.,]+)\s*-->\s*([\d:.,]+)")


def _parse(text: str) -> list[Segment]:
    """vtt/srt gövdesi. Blok içindeki her zaman satırı yeni cue başlatır (HLS vtt'lerde cue'lar boş satırsız art arda gelir);
    srt sıra numarası metne karışmaz; ardışık aynı (zaman + metin) cue bir kez alınır."""
    segs: list[Segment] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        cues: list[list] = []
        for i, line in enumerate(lines):
            m = _TIME.match(line)
            if m:
                cues.append([_sec(m[1]), _sec(m[2]), []])
            elif cues and not (line.strip().isdigit() and i + 1 < len(lines) and _TIME.match(lines[i + 1])):
                cues[-1][2].append(line.strip())
        for start, end, body in cues:
            body = re.sub(r"<[^>]+>", "", " ".join(l for l in body if l)).strip()  # vtt/html etiketleri
            if body and not (segs and (segs[-1].start, segs[-1].end, segs[-1].text) == (start, end, body)):
                segs.append(Segment(start, end, body))
    return segs


def read_srt(path) -> list[Segment]:
    return _parse(Path(path).read_text(encoding="utf-8-sig"))


_SOUND = re.compile(r"^\s*(?:[\[(][^\])]*[\])]\s*)+$")  # [Music], (laughter) gibi ses etiketleri

# Whisper'ın sessizlikte uydurduğu kalıplar
HALLUCINATIONS = {
    "thank you", "thanks", "thanks for watching", "thank you for watching", "bye", "you",
    "please subscribe", "subscribe to my channel", "see you next time", "see you in the next video",
}


def is_hallucination(text: str) -> bool:
    return re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUCINATIONS or not text.strip()


def parse_vtt(text: str) -> list[Segment]:
    out = []
    for s in _parse(text):
        body = re.sub(r"\s*>>\s*|^\s*>>", " ", html.unescape(s.text)).strip()  # konuşmacı işaretleri
        if body and not _SOUND.match(body):
            out.append(Segment(s.start, s.end, body))
    return out


_CUT = re.compile(r"[.?!\u2026][\"')\]]*$")
_MID = re.compile(r"[;:][\"')\]]*$")


def _cut_cost(word: str) -> int:
    """Bu kelimeden sonra satır/altyazı kesmenin maliyeti (noktalamaya göre)."""
    return 0 if _CUT.search(word) else 2 if _MID.search(word) else 4 if word.endswith(",") else 10


def _lines(words: list[str], width: int) -> list[str]:
    """Kelimeleri <= width karakterlik satırlara böler: kesim maliyeti + dengesizlik cezası en az olan bölme (DP)."""
    n = len(words)
    best, prev = [0.0] + [float("inf")] * n, [0] * (n + 1)
    for i in range(n):
        length = -1
        for j in range(i + 1, n + 1):
            length += len(words[j - 1]) + 1
            if length > width and j > i + 1:
                break
            cost = best[i] + 8 * ((max(width - length, 0)) / width) ** 2 + (_cut_cost(words[j - 1]) if j < n else 0)
            if cost < best[j]:
                best[j], prev[j] = cost, i
    out, j = [], n
    while j:
        out.append(" ".join(words[prev[j]:j]))
        j = prev[j]
    return out[::-1]


def split_segment(seg: Segment, width: int = 42, max_dur: float = 7.0) -> list[Segment]:
    """Segmenti en fazla 2 satırlık (\\n ile) altyazılara böler; kesimler noktalama yakınında, süre karakter oranında."""
    words = seg.text.split()
    if not words:
        return [seg]
    lines = _lines(words, width)
    if len(lines) <= 2 and seg.end - seg.start <= max_dur:  # 2x42 sığıyorsa bölme
        return [Segment(seg.start, seg.end, "\n".join(lines))]
    n, total, dur = len(lines), sum(map(len, lines)), seg.end - seg.start
    cut = [_cut_cost(l.split()[-1]) for l in lines]

    @lru_cache(maxsize=None)
    def best(i: int) -> tuple[float, tuple[int, ...]]:
        if i == n:
            return 0, ()
        opts = []
        for k in (1, 2):
            if i + k > n:
                break
            too_long = k == 2 and dur * sum(map(len, lines[i:i + 2])) / total > max_dur
            c, rest = best(i + k)
            opts.append((c + 2 + 1000 * too_long + (cut[i + k - 1] if i + k < n else 0), (k,) + rest))
        return min(opts)

    out, t, i = [], seg.start, 0
    for k in best(0)[1]:
        text = "\n".join(lines[i:i + k])
        d = dur * sum(map(len, lines[i:i + k])) / total
        out.append(Segment(t, t + d, text))
        t, i = t + d, i + k
    return out


_END = re.compile(r"[.?!][\"')\]]*$")


def merge_sentences(segs: list[Segment], max_chars: int = 300, max_dur: float = 10.0, max_gap: float = 2.0,
                    max_cues: int = 2) -> list[Segment]:
    """Segmentleri cümle sonuna (. ? !) kadar birleştirir; en çok max_cues kaynak satır / max_dur sn, uzun sessizlikte keser."""
    out: list[Segment] = []
    cur: Segment | None = None
    n = 0
    for s in segs:
        if cur and (n >= max_cues or len(cur.text) + 1 + len(s.text) > max_chars or s.end - cur.start > max_dur or s.start - cur.end > max_gap):
            out.append(cur)
            cur, n = None, 0
        cur, n = (Segment(cur.start, s.end, f"{cur.text} {s.text}") if cur else Segment(s.start, s.end, s.text)), n + 1
        if _END.search(cur.text):
            out.append(cur)
            cur, n = None, 0
    return out + [cur] if cur else out


def fix_timing(segs: list[Segment], max_cps: float = 17, min_dur: float = 1.2, gap: float = 0.1, max_pull: float = 0.5) -> list[Segment]:
    """Okuma hızı/süre yetmeyen altyazıyı sonrakine kadar uzatır, olmazsa başlangıcı biraz öne çeker; çakışma yok."""
    out = [Segment(s.start, s.end, s.text) for s in segs]
    for i, s in enumerate(out):
        need = max(len(s.text.replace("\n", " ")) / max_cps, min_dur)
        if s.end - s.start >= need:
            continue
        limit = out[i + 1].start - gap if i + 1 < len(out) else float("inf")
        s.end = max(s.end, min(s.start + need, limit))
        if s.end - s.start < need:
            floor = max(out[i - 1].end + gap if i else 0.0, s.start - max_pull)
            s.start = min(s.start, max(floor, s.end - need))
    return out


def split_all(segs: list[Segment]) -> list[Segment]:
    return fix_timing([p for s in segs for p in split_segment(s)])


def cues(segments: list, lang: str) -> list[tuple[float, float, str, int]]:
    """Kayıt satırlarından [start, end, en, tr] ("tr" | "en") oynatıcı altyazıları: (start, end, metin, satır no).
    "tr" cue'ları split_all'ın mkv'ye yazdıklarıyla aynıdır; boş metinli satır cue vermez."""
    col = {"en": 2, "tr": 3}[lang]
    parts = [(p, i) for i, r in enumerate(segments) for p in split_segment(Segment(r[0], r[1], r[col]))]
    timed = fix_timing([p for p, _ in parts])
    return [(s.start, s.end, s.text, i) for s, (_, i) in zip(timed, parts) if s.text.strip()]


_STREAM = re.compile(r"Stream #0:\d+\S*: (Video|Audio|Subtitle|Data|Attachment): (\w+)")
_TO_SRT = {"mov_text", "webvtt", "text"}  # mkv'ye olduğu gibi girmeyen metin altyazıları srt'ye çevrilir


def _subtitle_codecs(video_path) -> list[str]:
    """Kaynaktaki altyazı kanallarının codec adları (ffprobe yok; `ffmpeg -i` çıktısı okunur)."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(video_path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return [m[2] for m in _STREAM.finditer(r.stderr) if m[1] == "Subtitle"]


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s, flags=re.S)


def media_info(path) -> tuple[float | None, list[dict]]:
    """(süre sn, videonun kendi bölümleri [{start, end, title}]); ffprobe yok, `ffmpeg -i ... -f ffmetadata -` okunur."""
    try:
        r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path), "-f", "ffmetadata", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):  # ffmpeg yok, takıldı ya da dosya açılamadı
        return None, []
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None
    chapters = []
    for block in r.stdout.split("[CHAPTER]")[1:]:
        block = re.split(r"\n\[", block)[0]
        kv = {k: v for k, v in re.findall(r"^(\w+)=((?:[^\n\\]|\\.|\\\n)*)$", block, re.M | re.S)}
        try:
            n, d = (kv.get("TIMEBASE") or "1/1000000000").split("/")
            tb = int(n) / int(d)
            chapters.append({"start": int(kv["START"]) * tb, "end": int(kv["END"]) * tb, "title": _unescape(kv.get("title", ""))})
        except (KeyError, ValueError, ZeroDivisionError):
            continue
    return duration, chapters


def _esc(s: str) -> str:
    """ffmetadata kaçışı: = ; # \\ ters eğik çizgiyle. Satır sonu boşluk olur, sondaki \\ atılır (ffmpeg kaçışlı satır sonunu ve satır sonundaki \\\\ çiftini yanlış okuyup başlığı bozuyor)."""
    return re.sub(r"([=;#\\])", r"\\\1", " ".join(s.split()).rstrip("\\"))


def ffmetadata(chapters: list[dict]) -> str:
    """ffmpeg'in ffmetadata dosyası: yalnız bölümler (genel metadata kaynaktan -map_metadata ile gelir)."""
    out = [";FFMETADATA1"]
    for c in chapters:
        start = round(c["start"] * 1000)
        out += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={max(round(c['end'] * 1000), start + 1)}", f"title={_esc(c['title'])}"]
    return "\n".join(out) + "\n"


def _meta_file(chapters: list[dict], folder) -> str:
    fd, name = tempfile.mkstemp(dir=folder, prefix=".altyazai-", suffix=".ffmeta")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(ffmetadata(chapters))
    return name


_MKV_LOCK = threading.Lock()  # aynı mkv'yi yeniden yazan iki iş birbirinin değişikliğini ezmesin


def write_chapters(mkv, chapters: list[dict]) -> None:
    """Var olan mkv'ye bölümleri -c copy ile yazar (tüm kanallar, dil ve varsayılan durumu aynen); geçici dosya + atomik değiştirme.
    Hata olursa mkv'ye dokunulmaz."""
    mkv = Path(mkv)
    meta = tmp = None
    _MKV_LOCK.acquire()
    try:
        meta = _meta_file(chapters, mkv.parent)
        fd, tmp = tempfile.mkstemp(dir=mkv.parent, prefix=".altyazai-", suffix=".part")
        os.close(fd)
        r = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(mkv), "-i", meta, "-map", "0", "-map_metadata", "0",
                            "-map_chapters", "1", "-c", "copy", "-f", "matroska", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            raise RuntimeError(f"ffmpeg bölümleri yazamadı: {r.stderr[-300:]}")
        os.replace(tmp, mkv)
    finally:
        _MKV_LOCK.release()
        for f in (tmp, meta):
            if f:
                Path(f).unlink(missing_ok=True)


def _first_subtitle_is_ours(mkv) -> bool:
    """İlk altyazı kanalı embed'in yazdığı mı (dil tur, başlık Türkçe)."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(mkv)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    for block in re.split(r"(?m)^(?=\s*Stream #)", r.stderr)[1:]:
        m = _STREAM.search(block)
        if m and m[1] == "Subtitle":
            return "(tur)" in block.splitlines()[0] and bool(re.search(r"(?m)^\s*title\s*:\s*Türkçe\s*$", block))
    return False


def replace_subtitle(mkv, srt) -> None:
    """embed'in ürettiği mkv'de ilk (Türkçe) altyazı kanalını srt ile değiştirir; diğer her şey -c copy ile aynen kalır.
    Geçici dosya + atomik değiştirme; hata olursa mkv'ye dokunulmaz."""
    mkv = Path(mkv)
    tmp = None
    with _MKV_LOCK:
        try:
            if not _first_subtitle_is_ours(mkv):
                raise RuntimeError(f"'{mkv.name}' dosyasının ilk altyazı kanalı AltyazAI'nin Türkçe altyazısı değil ya da "
                                   "dosya okunamadı; dosyaya dokunulmadı.")
            count = len(_subtitle_codecs(mkv))
            fd, tmp = tempfile.mkstemp(dir=mkv.parent, prefix=".altyazai-", suffix=".part")
            os.close(fd)
            cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(mkv), "-i", str(srt),
                   "-map", "0", "-map", "-0:s", "-map", "1:0", "-map", "0:s", "-map", "-0:s:0",
                   "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", "-c:s:0", "srt",
                   "-disposition:s:0", "default", "-metadata:s:s:0", "language=tur", "-metadata:s:s:0", "title=Türkçe"]
            cmd += [a for k in range(1, count) for a in (f"-disposition:s:{k}", "-default")]
            r = subprocess.run([*cmd, "-f", "matroska", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode:
                raise RuntimeError(f"ffmpeg altyazıyı güncelleyemedi: {r.stderr[-300:]}")
            shutil.copymode(mkv, tmp)  # mkstemp 0600 açar
            os.replace(tmp, mkv)
        except PermissionError as e:
            raise RuntimeError(f"'{mkv.name}' güncellenemedi: video başka bir programda açık. Kapatıp tekrar dene.") from e
        except OSError as e:
            raise RuntimeError(f"'{mkv.name}' güncellenemedi: {e}") from e
        finally:
            if tmp:
                Path(tmp).unlink(missing_ok=True)


def embed(video_path, srt_path, out_path, chapters: list[dict] | None = None) -> Path:
    """Türkçe altyazı ilk altyazı kanalı ve tek varsayılan olur; video/ses kopyalanır, veri kanalları atlanır.
    Kaynağın altyazıları korunur; hiçbiri gömülemezse yalnız Türkçe ile yeniden denenir.
    chapters verilirse yazılır; verilmezse kaynağın kendi bölümleri (varsa) olduğu gibi geçer."""
    out = Path(out_path)
    codecs = _subtitle_codecs(video_path)
    meta = _meta_file(chapters, out.parent) if chapters else None

    def run(keep: list[str]) -> subprocess.CompletedProcess:
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(video_path), "-i", str(srt_path)]
        if meta:
            cmd += ["-i", meta]
        cmd += ["-map", "0:v?", "-map", "0:a?", "-map", "1:0"]
        for k in range(len(keep)):
            cmd += ["-map", f"0:s:{k}"]
        if meta:
            cmd += ["-map_metadata", "0", "-map_chapters", "2"]  # genel metadata kaynaktan, bölümler dosyadan
        cmd += ["-c", "copy", "-c:s:0", "srt"]
        cmd += [a for k, c in enumerate(keep, 1) if c in _TO_SRT for a in (f"-c:s:{k}", "srt")]
        cmd += ["-disposition:s", "0", "-disposition:s:0", "default",
                "-metadata:s:s:0", "language=tur", "-metadata:s:s:0", "title=Türkçe", "-f", "matroska", str(out)]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

    try:
        r = run(codecs)
        if r.returncode and codecs:
            r = run([])
    finally:
        if meta:
            Path(meta).unlink(missing_ok=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg altyazıyı gömemedi: {r.stderr[-500:]}")
    return out
