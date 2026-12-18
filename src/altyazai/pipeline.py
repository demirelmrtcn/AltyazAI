"""İndirme modu: indir -> (el yazısı altyazı | Whisper) -> çevir -> srt -> mkv'ye göm."""
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from .config import Config
from .subtitles import Segment, embed, ffmpeg_exe, is_hallucination, merge_sentences, parse_vtt, split_all, write_srt
from .transcribe import transcribe
from .translate import shorten, translate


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


def _download(url: str, out_dir: Path, progress, cfg: Config) -> tuple[Path, Path | None]:
    import yt_dlp

    hook = _download_hook(progress)
    opts = {
        "format": "bv*[height<=1080]+ba[language^=en]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mkv",
        "outtmpl": str(out_dir / "%(title).120B [%(id)s].%(ext)s"),
        "ffmpeg_location": ffmpeg_exe(),
        "writesubtitles": True,  # yalnız elle yazılmış; otomatik altyazı istenmez
        "subtitleslangs": ["en", "en-US", "en-GB"],
        "subtitlesformat": "vtt",
        "progress_hooks": [hook],
        "quiet": True, "no_warnings": True, "noplaylist": True,
    }
    # YouTube artık bir JS çalışma ortamı istiyor; pip'in kurduğu deno venv'de, PATH'te olmayabilir
    deno = shutil.which("deno", path=os.pathsep.join([getattr(sys, "_MEIPASS", ""), str(Path(sys.executable).parent)])) or shutil.which("deno")
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    if cfg.cookies_file:
        opts["cookiefile"] = cfg.cookies_file
    elif cfg.cookies_browser:
        opts["cookiesfrombrowser"] = (cfg.cookies_browser,)
    for attempt in range(3):  # yalnız ağ hatalarında yeniden dene; özel video, geçersiz URL, bot engeli kalıcıdır
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            break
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
    if not info or not info.get("requested_downloads"):
        raise RuntimeError("Video indirilemedi: yt-dlp indirilen dosyayı bildirmedi (oynatma listesi ya da desteklenmeyen bağlantı olabilir).")
    video = Path(info["requested_downloads"][0]["filepath"])
    subs = {k: Path(s["filepath"]) for k, s in (info.get("requested_subtitles") or {}).items() if s.get("filepath")}
    keep = next((k for k in ("en", "en-US", "en-GB") if k in subs), next(iter(subs), None))
    for k, p in subs.items():  # birden fazla İngilizce vtt indiyse biri kalır
        if k != keep:
            p.unlink(missing_ok=True)
    return video, subs.get(keep)


def process(video: Path, vtt: Path | None, cfg: Config, progress: Callable[[str, float], None] = _log) -> Path:
    """İndirme sonrası: altyazı (vtt ya da Whisper) -> çeviri -> srt -> mkv'ye gömme. Çıktı video'nun yanına `.tr.mkv` yazılır."""
    if vtt and vtt.exists():
        progress("Elle yazılmış İngilizce altyazı bulundu, ses çözümü atlanıyor", 0.2)
        segs = parse_vtt(vtt.read_text(encoding="utf-8"))
    else:
        progress("Ses çözülüyor (Whisper)", 0.2)

        def on_audio(done_s, total_s):
            progress(f"Ses çözülüyor: {_mmss(done_s)} / {_mmss(total_s)}", 0.20 + 0.30 * min(done_s / max(total_s, 1), 1.0))
        segs = [s for s in transcribe(str(video), cfg.whisper_model, on_audio) if not is_hallucination(s.text)]
    segs = merge_sentences(segs)  # önce cümle bütünlüğü; satır bölme çeviriden sonra
    if not segs:
        raise RuntimeError("Videoda konuşma bulunamadı.")

    progress("Türkçeye çevriliyor", 0.5)
    texts = [s.text for s in segs]
    tr = translate(texts, cfg, lambda done, n: progress(f"{done} / {n} altyazı satırı", 0.50 + 0.35 * done / n))
    progress("Uzun altyazılar kısaltılıyor", 0.85)
    tr = shorten(texts, tr, [max(s.end - s.start, 0.5) for s in segs], cfg,
                 lambda done, n: progress(f"Kısaltılıyor: {done} / {n}", 0.85 + 0.10 * done / n))
    base = video.with_suffix("")
    srt = Path(f"{base}.tr.srt")
    write_srt(split_all([Segment(s.start, s.end, t) for s, t in zip(segs, tr)]), srt)

    progress("Altyazı videoya gömülüyor", 0.95)
    return embed(video, srt, Path(f"{base}.tr.mkv"))


def run(url: str, cfg: Config, progress: Callable[[str, float], None] = _log) -> Path:
    out_dir = Path(cfg.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    progress("Video indiriliyor", 0.02)
    with tempfile.TemporaryDirectory(dir=out_dir, prefix=".altyazai-") as tmp:  # ara dosyalar burada; çıktı klasörüne yalnız sonuç mkv taşınır
        if sys.platform == "win32":  # gizli klasör
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(tmp, 0x2)
        video, vtt = _download(url, Path(tmp), progress, cfg)
        done = process(video, vtt, cfg, progress)
        out = out_dir / f"{video.stem}.mkv"
        os.replace(done, out)
    progress("Bitti", 1.0)
    return out
