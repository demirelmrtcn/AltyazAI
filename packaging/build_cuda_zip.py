"""dist/AltyazAI-CUDA.zip üretir: exe'nin yanına açılacak cuda/ klasörü (yalnız cuBLAS; ctranslate2 için gereken ikisi)."""
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SP = ROOT / ".venv" / "Lib" / "site-packages"
DLLS = ["cublas64_12.dll", "cublasLt64_12.dll"]  # check.txt ile denendi: ikisi de gerekli, cuDNN gerekmiyor
LICENSE = next(SP.glob("nvidia_cublas_cu12-*.dist-info/licenses/License.txt"))

out = ROOT / "dist" / "AltyazAI-CUDA.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for d in DLLS:
        z.write(SP / "nvidia" / "cublas" / "bin" / d, f"cuda/{d}")
    z.write(LICENSE, "cuda/NVIDIA-cuBLAS-License.txt")
print(out, out.stat().st_size)
