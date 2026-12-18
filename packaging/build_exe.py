"""dist/AltyazAI.exe üretir (tek dosya, pencereli, NVIDIA CUDA kütüphaneleri olmadan).

Çalıştır: uv run --no-sync --with pyinstaller python packaging/build_exe.py
"""
import shutil
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "altyazai"
deno = shutil.which("deno", path=str(Path(sys.executable).parent)) or shutil.which("deno")
if not deno:
    sys.exit("deno bulunamadı (venv'de 'deno' paketi kurulu olmalı)")

args = [
    str(ROOT / "packaging" / "entry.py"),
    "--onefile", "--windowed", "--noconfirm", "--clean",
    "--name", "AltyazAI",
    "--icon", str(PKG / "assets" / "altyazai.ico"),
    "--paths", str(ROOT / "src"),
    "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
    "--add-data", f"{PKG / 'assets'};altyazai/assets",
    "--add-data", f"{PKG / 'glossary.txt'};altyazai",
    "--add-binary", f"{deno};.",
    "--collect-all", "faster_whisper", "--collect-all", "ctranslate2", "--collect-all", "onnxruntime",
    "--collect-all", "av", "--collect-all", "imageio_ffmpeg", "--collect-all", "pyaudiowpatch",
    "--collect-all", "yt_dlp", "--collect-all", "anthropic",
    "--hidden-import", "altyazai.check",
    "--exclude-module", "nvidia", "--exclude-module", "tkinter",
]
PyInstaller.__main__.run(args)
