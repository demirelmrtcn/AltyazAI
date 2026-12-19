"""İndirme modu: indir ya da yerel dosya -> (el yazısı altyazı | Whisper) -> çevir -> srt -> mkv'ye göm.
Her iş kalıcı bir çalışma klasöründe ilerler (config.cache_dir); hata olursa kaldığı yerden devam eder."""
import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import Config, cache_dir
from .subtitles import Segment, embed, ffmpeg_exe, is_hallucination, merge_sentences, parse_vtt, split_all, write_srt
from .transcribe import transcribe
from .translate import GROUP, shorten, translate


TMP_PREFIX = ".altyazai-"
_NETWORK = re.compile(r"timed out|urlopen error|connection|temporary failure|HTTP Error 5\d\d|Remote end closed|IncompleteRead|unreachable|name resolution|reset|10054|10053", re.I)


def _log(step: str, frac: float) -> None:
    print(f"[{frac:4.0%}] {step}")


def _mmss(s: float) -> str:
    return f"{int(s) // 60:02d}:{int(s) % 60:02d}"


def _download_hook(progress):
    """yt-dlp video ve sesi ayrı dosya indirir (her biri 0->100); hepsini tek, geri gitmeyen 0.02-0.15 aralığına eşler."""
    st = {"file": None, "done": 0, "last": 0.0}

    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        name = d.get("filename")
        if d["status"] != "downloading" or not total or str(name).endswith(".vtt"):
            return
        if name != st["file"]:
            if st["file"] is not None:
                st["done"] += 1
            st["file"] = name
        n = len((d.get("info_dict") or {}).get("requested_formats") or [1])
        frac = min((st["done"] + min(d["downloaded_bytes"] / total, 1.0)) / n, 1.0)
        frac = max(frac, st["last"])
        if int(frac * 100) != int(st["last"] * 100):  # her yüzdede bir bildir
            progress("Video indiriliyor", 0.02 + 0.13 * frac)
        st["last"] = frac

    return hook


def _ydl_base(cfg: Config) -> dict:
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
    # YouTube artık bir JS çalışma ortamı istiyor; pip'in kurduğu deno venv'de, PATH'te olmayabilir
    deno = shutil.which("deno", path=os.pathsep.join([getattr(sys, "_MEIPASS", ""), str(Path(sys.executable).parent)])) or shutil.which("deno")
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    if cfg.cookies_file:
        opts["cookiefile"] = cfg.cookies_file
    elif cfg.cookies_browser:
        opts["cookiesfrombrowser"] = (cfg.cookies_browser,)
    return opts


def _extract(opts: dict, url: str, download: bool):
    import yt_dlp
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=download)


def _retry(fn, progress):
    """yt-dlp çağrısı: yalnız ağ hatalarında yeniden dene (özel video, geçersiz URL, bot engeli kalıcıdır); bilinen hatalara ipucu ekle."""
    import yt_dlp
    for attempt in range(3):
        try:
            return fn()
        except yt_dlp.utils.DownloadError as e:
            if "DPAPI" in str(e) or "decrypt" in str(e).lower():
                raise RuntimeError("Tarayıcı çerezleri çözülemedi: Chrome/Edge/Opera, Windows'ta çerezleri artık yt-dlp'nin "
                                   "açamayacağı şekilde şifreliyor. Çözüm: 'Get cookies.txt LOCALLY' eklentisiyle youtube.com "
                                   "çerezlerini dışa aktar ve Ayarlar'da 'Çerez dosyası' olarak seç (ya da Firefox'u seç).") from e
            if "not a bot" in str(e) or "Sign in to confirm" in str(e):
                raise RuntimeError(f"{e}\nİpucu: YouTube bot engeli. Ayarlar'dan tarayıcı çerezlerini seç "
                                   "(CLI: --cookies-browser chrome).") from e
            if not _NETWORK.search(str(e)):
                raise
            if attempt == 2:
                raise RuntimeError(f"{e}\nİpucu: Bağlantı sürekli kesiliyor. GoodbyeDPI gibi DPI/VPN araçları "
                                   "YouTube video sunucularıyla bağlantıyı koparabilir; kapatıp tekrar dene.") from e
            progress("Ağ hatası, yeniden deneniyor", 0.02)
            time.sleep(2)


def _download(url: str, out_dir: Path, progress, cfg: Config) -> tuple[Path, Path | None]:
    import yt_dlp

    hook = _download_hook(progress)
    opts = _ydl_base(cfg) | {
        "format": "bv*[height<=1080]+ba[language^=en]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mkv",
        "outtmpl": str(out_dir / "%(title).120B [%(id)s].%(ext)s"),
        "ffmpeg_location": ffmpeg_exe(),
        "writesubtitles": True,  # yalnız elle yazılmış; otomatik altyazı istenmez
        "subtitleslangs": ["en", "en-US", "en-GB"],
        "subtitlesformat": "vtt",
        "progress_hooks": [hook],
    }
    info = _retry(lambda: _extract(opts, url, True), progress)
    if not info or not info.get("requested_downloads"):
        raise RuntimeError("Video indirilemedi: yt-dlp indirilen dosyayı bildirmedi (oynatma listesi ya da desteklenmeyen bağlantı olabilir).")
    video = Path(info["requested_downloads"][0]["filepath"])
    subs = {k: Path(s["filepath"]) for k, s in (info.get("requested_subtitles") or {}).items() if s.get("filepath")}
    keep = next((k for k in ("en", "en-US", "en-GB") if k in subs), next(iter(subs), None))
    for k, p in subs.items():  # birden fazla İngilizce vtt indiyse biri kalır
        if k != keep:
            p.unlink(missing_ok=True)
    return video, subs.get(keep)


@dataclass
class Item:
    source: str
    title: str


def is_local(source: str) -> bool:
    try:
        return Path(source).is_file()
    except (OSError, ValueError):  # URL ve geçersiz yol
        return False


def _flatten(info: dict) -> list[Item]:
    out = []
    for e in info.get("entries") or []:
        if not e:  # silinmiş/erişilemeyen girdi
            continue
        if e.get("entries") is not None:  # kanalda iç içe liste (sekmeler)
            out += _flatten(e)
            continue
        url, title = e.get("url") or e.get("webpage_url"), e.get("title") or ""
        if url and url.startswith("http") and title not in ("[Private video]", "[Deleted video]"):
            out.append(Item(url, title or url))
    return out


def expand(source: str, cfg: Config, progress: Callable[[str, float], None] = _log) -> list[Item]:
    """Dosya -> tek Item; video URL'si -> tek Item; liste/kanal -> videolar sırayla (indirme yok)."""
    source = source.strip()
    if is_local(source):
        return [Item(source, Path(source).name)]
    if not re.match(r"https?://", source, re.I):
        raise RuntimeError(f"Dosya bulunamadı ya da bağlantı geçersiz: {source}")
    import yt_dlp
    opts = _ydl_base(cfg) | {"extract_flat": "in_playlist", "skip_download": True}
    try:
        info = _retry(lambda: _extract(opts, source, False), progress)
    except yt_dlp.utils.DownloadError as e:
        raise RuntimeError(f"Bağlantı çözülemedi: {e}") from e
    if not info:
        raise RuntimeError(f"Bağlantı çözülemedi: {source}")
    if info.get("entries") is None:
        return [Item(source, info.get("title") or source)]
    items = _flatten(info)
    if not items:
        raise RuntimeError("Oynatma listesinde indirilebilir video yok (liste boş, özel ya da silinmiş olabilir).")
    return items


def preflight(cfg: Config) -> None:
    """Çeviri sağlayıcısı hazır değilse, uzun işlere başlamadan açık bir hata verir."""
    if cfg.provider == "anthropic":
        if not cfg.api_key():
            raise RuntimeError("Claude API anahtarı yok: Ayarlar'a gir ya da ANTHROPIC_API_KEY ortam değişkenini ayarla.")
        return
    model = cfg.ollama_model
    try:
        with urllib.request.urlopen(cfg.ollama_url.rstrip("/") + "/api/tags", timeout=3) as r:
            names = {m.get("name") for m in json.load(r).get("models", [])}
    except (OSError, ValueError, AttributeError) as e:
        raise RuntimeError(f"Ollama'ya ulaşılamadı ({cfg.ollama_url}). Ollama'yı başlat; model kurulu değilse: "
                           f"ollama pull {model}  (ya da Ayarlar'dan Claude API'yi seç).") from e
    if (model if ":" in model else f"{model}:latest") not in names:
        raise RuntimeError(f"'{model}' modeli Ollama'da kurulu değil. Kur: ollama pull {model}")


def _load(job: Path) -> dict:
    try:
        d = json.loads((job / "state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):  # yok ya da bozuk kayıt: sıfırdan
        return {}


def _save(job: Path, **kw) -> None:
    d = _load(job) | kw
    tmp = job / "state.json.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, job / "state.json")  # atomik: yarım kayıt görünmez


def _job_dir(source: str) -> Path:
    if is_local(source):
        p = Path(source).resolve()
        st = p.stat()
        key = f"{p}|{st.st_size}|{st.st_mtime_ns}"
    else:
        key = source
    return cache_dir() / hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _prune(keep: Path, days: int = 7) -> None:
    """Eski (yarım kalmış) iş klasörlerini siler; yalnız cache_dir() içinde, çalışılan iş hariç."""
    root = cache_dir()
    if not root.is_dir():
        return
    for d in root.iterdir():
        try:
            if d.is_dir() and d != keep and time.time() - d.stat().st_mtime > days * 86400:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _free_name(out_dir: Path, stem: str) -> Path:
    """Var olan hiçbir dosyanın üstüne yazmaz: `ad.mkv`, `ad (Türkçe).mkv`, `ad (Türkçe 2).mkv`..."""
    p = out_dir / f"{stem}.mkv"
    n = 1
    while p.exists():
        n += 1
        p = out_dir / f"{stem} (Türkçe{'' if n == 2 else f' {n - 1}'}).mkv"
    return p


def _publish(src: Path, out: Path) -> None:
    """src'yi nihai ada taşır. Farklı diskteyse önce out'un yanında geçici adla kopyalar (yarım dosya nihai adla görünmez)."""
    try:
        os.replace(src, out)
        return
    except OSError as e:
        if e.errno != errno.EXDEV and getattr(e, "winerror", None) != 17:  # 17: Windows'ta farklı sürücü
            raise RuntimeError(f"Çıktı '{out.name}' yazılamadı (dosya başka bir programda açık olabilir): {e}") from e
    fd, part = tempfile.mkstemp(dir=out.parent, prefix=TMP_PREFIX, suffix=".part")
    os.close(fd)
    try:
        shutil.copyfile(src, part)
        os.replace(part, out)
    except OSError as e:
        Path(part).unlink(missing_ok=True)
        raise RuntimeError(f"Çıktı '{out.name}' yazılamadı: {e}") from e
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    src.unlink(missing_ok=True)


def process(video: Path, vtt: Path | None, cfg: Config, progress: Callable[[str, float], None], job: Path) -> Path:
    """Altyazı (vtt ya da Whisper) -> çeviri -> srt -> mkv'ye gömme (job klasöründeki out.mkv'ye; yolu döner). Adımlar job klasöründe kaydedilir."""
    st = _load(job)
    segs = parse_vtt(vtt.read_text(encoding="utf-8")) if vtt and vtt.exists() else None
    if segs:
        progress("Elle yazılmış İngilizce altyazı bulundu, ses çözümü atlanıyor", 0.2)
    else:  # altyazı yok ya da yalnız [Music] gibi etiketler içeriyor
        segs = None
        tc = st.get("transcribe")
        if isinstance(tc, dict) and tc.get("model") == cfg.whisper_model and tc.get("segs"):  # boş sonuç kayıt sayılmaz: yeniden denenir
            try:
                segs = [Segment(a, b, t) for a, b, t in tc["segs"]]
                progress("Yazıya dökme kayıttan alındı", 0.5)
            except (KeyError, TypeError, ValueError):
                segs = None
        if segs is None:
            progress("Ses çözülüyor (Whisper)", 0.2)

            def on_audio(done_s, total_s):
                progress(f"Ses çözülüyor: {_mmss(done_s)} / {_mmss(total_s)}", 0.20 + 0.30 * min(done_s / max(total_s, 1), 1.0))
            segs = [s for s in transcribe(str(video), cfg.whisper_model, on_audio) if not is_hallucination(s.text)]
            _save(job, transcribe={"model": cfg.whisper_model, "segs": [[s.start, s.end, s.text] for s in segs]})
    segs = merge_sentences(segs)  # önce cümle bütünlüğü; satır bölme çeviriden sonra
    if not segs:
        raise RuntimeError("Videoda İngilizce konuşma ya da şarkı sözü bulunamadı.")

    progress("Türkçeye çevriliyor", 0.5)
    texts = [s.text for s in segs]
    model = cfg.anthropic_model if cfg.provider == "anthropic" else cfg.ollama_model
    digest = hashlib.sha1("\n".join(texts).encode("utf-8")).hexdigest()[:12]
    key = f"{cfg.provider}:{model}:{digest}"
    ts, done, complete = st.get("translate"), [], False
    if isinstance(ts, dict) and ts.get("key") == key and isinstance(ts.get("done"), list) and all(isinstance(x, str) for x in ts["done"]):
        done, complete = ts["done"], bool(ts.get("complete"))
        if len(done) > len(texts) or (len(done) % GROUP and len(done) != len(texts)):
            done, complete = [], False

    def on_tr(n_done, n):
        progress(f"{n_done} / {n} altyazı satırı", 0.50 + 0.35 * n_done / n)
    if complete:
        tr = done
        on_tr(len(texts), len(texts))
    else:
        if done:
            on_tr(len(done), len(texts))
        tr = translate(texts, cfg, on_tr, resume=done,
                       checkpoint=lambda part: _save(job, translate={"key": key, "done": part, "complete": False}))
        _save(job, translate={"key": key, "done": tr, "complete": True})
    progress("Uzun altyazılar kısaltılıyor", 0.85)
    tr = shorten(texts, tr, [max(s.end - s.start, 0.5) for s in segs], cfg,
                 lambda done, n: progress(f"Kısaltılıyor: {done} / {n}", 0.85 + 0.10 * done / n))
    srt = job / "tr.srt"
    write_srt(split_all([Segment(s.start, s.end, t) for s, t in zip(segs, tr)]), srt)

    progress("Altyazı videoya gömülüyor", 0.95)
    return embed(video, srt, job / "out.mkv")  # çıktı klasörüne dokunmaz; taşıma run()'da


def run(source: str, cfg: Config, progress: Callable[[str, float], None] = _log) -> Path:
    """URL ya da yerel dosya -> Türkçe altyazılı mkv (out_dir'e). Başarıda iş klasörü silinir, hatada kalır."""
    preflight(cfg)
    out_dir = Path(cfg.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(TMP_PREFIX + "*.part"):  # kapanmada kalmış eski geçici dosyalar
        try:
            old.unlink()
        except OSError:  # kullanımda
            pass
    job = _job_dir(source)
    job.mkdir(parents=True, exist_ok=True)
    os.utime(job)
    _prune(job)
    local = is_local(source)
    d = _load(job).get("download")
    video = vtt = None
    if local:
        video = Path(source)
    elif isinstance(d, dict) and isinstance(d.get("video"), str) and (job / d["video"]).exists() \
            and (d.get("vtt") is None or (isinstance(d["vtt"], str) and (job / d["vtt"]).exists())):
        video, vtt = job / d["video"], (job / d["vtt"] if d.get("vtt") else None)
        progress("Video önceki denemeden alındı", 0.15)
    else:
        progress("Video indiriliyor", 0.02)
        video, vtt = _download(source, job, progress, cfg)
        _save(job, download={"video": video.name, "vtt": vtt.name if vtt else None})
    done = process(video, vtt, cfg, progress, job)
    out = _free_name(out_dir, video.stem) if local else out_dir / f"{video.stem}.mkv"
    _publish(done, out)
    shutil.rmtree(job, ignore_errors=True)
    progress("Bitti", 1.0)
    return out
