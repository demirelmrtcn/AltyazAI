"""Gizli `--check`: paketlenmiş sürümün parçalarını sınar, raporu %APPDATA% (macOS: ~/Library/Application Support)/AltyazAI/check.txt'ye yazar."""
import math
import os
import shutil
import struct
import sys
import tempfile
import wave
from pathlib import Path


def _wav(path: str) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(32000)))


def _try(device: str, wav: str) -> str:
    try:
        from faster_whisper import WhisperModel
        from .transcribe import _add_cuda_dlls
        _add_cuda_dlls()
        m = WhisperModel("tiny", device=device, compute_type="float16" if device == "cuda" else "int8")
        import numpy as np
        with wave.open(wav) as w:  # av yoluna güvenme: uygulama da diziyi doğrudan verir
            a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        segs, _ = m.transcribe(a, language="en", vad_filter=False)
        return f"OK ({len(list(segs))} segments)"
    except Exception as e:
        return f"FAIL {type(e).__name__}: {e}"


def _try_mlx(wav: str) -> str:
    try:
        import mlx_whisper
        from .transcribe import _mlx_repo
        import numpy as np
        with wave.open(wav) as w:  # uygulama gibi diziyi ver: dosya yolu PATH'te ffmpeg ister
            a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        r = mlx_whisper.transcribe(a, path_or_hf_repo=_mlx_repo("tiny"), language="en")
        return f"OK ({len(r['segments'])} segments)"
    except Exception as e:
        return f"FAIL {type(e).__name__}: {e}"


def _try_player(wav: str) -> str:
    """Oynatıcı bileşenleri pakette mi: kısa sesi QMediaPlayer ile yükler."""
    try:
        from PySide6.QtCore import QEventLoop, QTimer, QUrl
        from PySide6.QtMultimedia import QMediaPlayer
        from . import gui_player  # noqa: F401  (içe aktarma sınaması)
        p, loop = QMediaPlayer(), QEventLoop()
        p.mediaStatusChanged.connect(lambda s: s in (QMediaPlayer.LoadedMedia, QMediaPlayer.InvalidMedia) and loop.quit())
        QTimer.singleShot(10000, loop.quit)
        p.setSource(QUrl.fromLocalFile(wav))
        if p.mediaStatus() not in (QMediaPlayer.LoadedMedia, QMediaPlayer.InvalidMedia):
            loop.exec()
        return "OK" if p.mediaStatus() == QMediaPlayer.LoadedMedia and p.duration() > 0 else f"FAIL {p.mediaStatus()} {p.errorString()}"
    except Exception as e:
        return f"FAIL {type(e).__name__}: {e}"


def run() -> None:
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from . import gui_theme as theme
    from .pipeline import _download  # noqa: F401  (içe aktarma sınaması)
    from .subtitles import ffmpeg_exe
    from .transcribe import _add_cuda_dlls

    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1] + ["-platform", "offscreen"])
    n0 = len(QFontDatabase.families())
    theme.load_fonts()
    fonts = len(QFontDatabase.families()) - n0
    mac = sys.platform == "darwin"
    if not mac:
        _add_cuda_dlls()
        import ctranslate2
    deno = shutil.which("deno", path=os.pathsep.join([getattr(sys, "_MEIPASS", ""), str(Path(sys.executable).parent)])) or shutil.which("deno")
    wav = os.path.join(tempfile.mkdtemp(), "t.wav")
    _wav(wav)
    lines = [
        f"frozen: {getattr(sys, 'frozen', False)}",
        f"ffmpeg: {ffmpeg_exe()} exists={os.path.exists(ffmpeg_exe())}",
        f"imageio ffmpeg: {__import__('imageio_ffmpeg').get_ffmpeg_exe()}",
        f"deno: {deno}",
        f"fonts loaded: {fonts}",
        f"player: {_try_player(wav)}",
        f"glossary exists: {Path(__import__('altyazai.config', fromlist=['x']).GLOSSARY_PATH).exists()}",
    ] + ([f"mlx transcribe: {_try_mlx(wav)}"] if mac else [
        f"ctranslate2 cuda devices: {ctranslate2.get_cuda_device_count()}",
        f"cpu transcribe: {_try('cpu', wav)}",
        f"cuda transcribe: {_try('cuda', wav)}",
    ])
    base = Path.home() / "Library" / "Application Support" if mac else Path(os.environ.get("APPDATA", "."))
    out = base / "AltyazAI" / "check.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    del app
