"""Konuşmayı yazıya çevirir: macOS arm64'te mlx-whisper, diğerlerinde faster-whisper."""
import glob
import os
import platform
import subprocess
import sys
from functools import lru_cache

import numpy as np

from .subtitles import Segment, ffmpeg_exe, is_hallucination


def _add_cuda_dlls() -> None:
    """Windows'ta pip ile gelen CUDA DLL'lerini yükleyiciye tanıt."""
    if sys.platform != "win32":
        return
    if getattr(sys, "frozen", False):  # tek dosyalık exe: GPU paketi exe'nin yanındaki cuda/ klasörüne açılır
        d = os.path.join(os.path.dirname(sys.executable), "cuda")
        if os.path.isdir(d):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
    for p in sys.path:
        for d in glob.glob(os.path.join(p, "nvidia", "*", "bin")):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]


_CPU = False  # CUDA çıkarımda patlarsa kalıcı olarak True


def _mlx_repo(name: str) -> str:
    if "/" in name:
        return name
    return f"mlx-community/whisper-{name}" if name == "large-v3-turbo" else f"mlx-community/whisper-{name}-mlx"


@lru_cache(maxsize=None)
def load_model(name: str = "large-v3-turbo"):
    if sys.platform == "darwin":
        if platform.machine() != "arm64":
            raise RuntimeError("Apple Silicon gerekir: Intel Mac desteklenmiyor.")
        return _mlx_repo(name)
    _add_cuda_dlls()
    from faster_whisper import WhisperModel
    m = None
    if not _CPU:
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16")
            m.device = "cuda"
        except Exception:  # CUDA yok ya da çalışmıyor
            pass
    if m is None:
        m = WhisperModel(name, device="cpu", compute_type="int8")
        m.device = "cpu"
    m.name = name
    return m


MUSIC_BELOW = 0.3  # konuşma algılayıcısı sesin bundan azını konuşma sayarsa şarkı olabilir


class Lyrics(list):
    """VAD'siz şarkı geçişinin sonucu (çağıran şarkı olduğunu bilsin)."""


def _words(segs: list[Segment]) -> int:
    return sum(len(s.text.split()) for s in segs)


def _fw(model, audio, on_progress=None) -> list[Segment]:
    """Önce konuşma algılayıcısıyla (VAD) çözer. VAD müzik üstündeki şarkı sözünü konuşma saymaz; çok az konuşma
    bulduysa VAD'siz ikinci tur yapılır ve belirgin biçimde fazla söz çıkarsa o kullanılır."""
    global _CPU
    total = len(audio) / 16000

    def collect(min_logprob=None, **opts):
        segs, info = model.transcribe(audio, language="en", **opts)
        out = []
        for s in segs:  # üreteç tembel: her segmentte ilerleme bildir
            if s.text.strip() and (min_logprob is None or s.avg_logprob > min_logprob):
                out.append(Segment(s.start, min(s.end, total), s.text.strip()))
            if on_progress:
                on_progress(min(s.end, total), total)
        return out, info

    try:
        out, info = collect(vad_filter=True)
        if info.duration_after_vad < MUSIC_BELOW * total:
            # kelime zamanları + sessizlik eşiği + olasılık sınırı: enstrümantal bölümlerde uydurulan satırlar elenir
            sung, _ = collect(min_logprob=-1.0, vad_filter=False, condition_on_previous_text=False,
                              word_timestamps=True, hallucination_silence_threshold=2)
            sung = [s for s in sung if not is_hallucination(s.text)]
            if _words(sung) > 2 * _words(out):
                return Lyrics(sung)
        return out
    except RuntimeError:
        if model.device == "cpu":
            raise
        _CPU = True  # CUDA çalışma anında patladı: bundan sonra hep CPU (model önbellekte)
        load_model.cache_clear()
        return _fw(load_model(model.name), audio, on_progress)


def _decode(path: str) -> np.ndarray:
    """Dosyayı ffmpeg ile 16 kHz mono float32'ye çözer (faster-whisper'ın av yoluna güvenmez)."""
    cmd = [ffmpeg_exe(), "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"Ses çözülemedi: {r.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(r.stdout, np.float32)


def transcribe(audio, model_name: str = "large-v3-turbo", on_progress=None) -> list[Segment]:
    """on_progress(işlenen_sn, toplam_sn) her segmentte çağrılır (yalnız faster-whisper). Şarkı sözü bulunduysa Lyrics döner."""
    model = load_model(model_name)  # Intel Mac'te açık hata verir
    if isinstance(audio, (str, os.PathLike)):
        audio = _decode(str(audio))
    if sys.platform == "darwin":
        import mlx_whisper
        r = mlx_whisper.transcribe(audio, path_or_hf_repo=model, language="en")
        return [Segment(s["start"], s["end"], s["text"].strip()) for s in r["segments"] if s["text"].strip()]
    return _fw(model, audio, on_progress)
