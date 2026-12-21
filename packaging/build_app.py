"""dist/AltyazAI.app ve yayın için dist/AltyazAI-macOS.zip üretir (Apple Silicon, pencereli).

Çalıştır (macOS): uv run --no-sync --with pyinstaller python packaging/build_app.py
"""
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import PyInstaller.__main__
from importlib.metadata import version

__version__ = version("altyazai")
ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "altyazai"
DIST = ROOT / "dist"
deno = shutil.which("deno", path=str(Path(sys.executable).parent)) or shutil.which("deno")
if not deno:
    sys.exit("deno bulunamadı (venv'de 'deno' paketi kurulu olmalı)")

# .icns: icon-1024.png'den iconutil ile
tmp = Path(tempfile.mkdtemp())
iconset = tmp / "AltyazAI.iconset"
iconset.mkdir()
for s in (16, 32, 128, 256, 512):
    for scale, px in (("", s), ("@2x", s * 2)):
        subprocess.run(["sips", "-z", str(px), str(px), str(PKG / "assets" / "icon-1024.png"),
                        "--out", str(iconset / f"icon_{s}x{s}{scale}.png")], check=True, capture_output=True)
icns = tmp / "AltyazAI.icns"
subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=True)

PyInstaller.__main__.run([
    str(ROOT / "packaging" / "entry.py"),
    "--windowed", "--noconfirm", "--clean",
    "--name", "AltyazAI",
    "--icon", str(icns),
    "--osx-bundle-identifier", "io.github.demirelmrtcn.altyazai",
    "--paths", str(ROOT / "src"),
    "--distpath", str(DIST), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
    "--add-data", f"{PKG / 'assets'}:altyazai/assets",
    "--add-data", f"{PKG / 'glossary.txt'}:altyazai",
    "--add-binary", f"{deno}:.",
    "--collect-all", "mlx", "--collect-all", "mlx_whisper", "--collect-all", "sounddevice",
    "--collect-all", "_sounddevice_data", "--collect-all", "imageio_ffmpeg",
    "--collect-all", "yt_dlp", "--collect-all", "anthropic",
    # torch yalnız mlx_whisper.torch_whisper'da (model dönüştürme); çıkarınca ~850 MB küçülür
    "--exclude-module", "tkinter", "--exclude-module", "torch",
])

app = DIST / "AltyazAI.app"
plist_path = app / "Contents" / "Info.plist"
info = plistlib.loads(plist_path.read_bytes())
info.update({
    "CFBundleShortVersionString": __version__,
    "CFBundleVersion": __version__,
    # canlı mod BlackHole'u bir giriş aygıtı olarak okur; macOS bunu mikrofon izniyle sorar
    "NSMicrophoneUsageDescription": "Canlı altyazı için BlackHole üzerinden sistem sesini dinler.",
    "LSMinimumSystemVersion": "13.0",
})
plist_path.write_bytes(plistlib.dumps(info))
# mlx, metallib'i yüklenen libmlx.dylib'in yanında arar; PyInstaller onu Frameworks/ köküne de kopyalıyor
(app / "Contents" / "Frameworks" / "mlx.metallib").symlink_to("../Resources/mlx/lib/mlx.metallib")
# plist değişince imza bozulur: yeniden ad-hoc imzala (Developer ID yok)
subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)

zip_path = DIST / "AltyazAI-macOS.zip"
zip_path.unlink(missing_ok=True)
subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(zip_path)], check=True)
for leftover in (app, DIST / "AltyazAI"):  # dağıtılan zip; dist'teki .app Launchpad'de ikinci AltyazAI olarak görünüyordu
    shutil.rmtree(leftover)
print(f"Hazır: {zip_path} ({zip_path.stat().st_size / 1e6:.0f} MB)")
