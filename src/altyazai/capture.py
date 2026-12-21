"""Sistem sesini 16 kHz mono float32 olarak yakalar (Windows: WASAPI loopback, macOS: BlackHole)."""
import queue
import sys
import time

import numpy as np

RATE = 16000
CHUNK_S = 0.1


def resample(x: np.ndarray, src_rate: int, channels: int) -> np.ndarray:
    """Çok kanallı float32 diziyi 16 kHz mono'ya çevirir (lineer)."""
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    if src_rate == RATE or len(x) == 0:
        return x.astype(np.float32)
    n = int(len(x) * RATE / src_rate)
    # ponytail: filtresiz lineer yeniden örnekleme; Whisper kalitesi düşerse scipy resample_poly/durumlu filtre
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


class Capture:
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._rate = RATE
        self._ch = 1

    def __enter__(self):
        if sys.platform == "win32":
            self._open_windows()
        elif sys.platform == "darwin":
            self._open_mac()
        else:
            raise RuntimeError("Canlı mod yalnızca Windows ve macOS'ta desteklenir.")
        return self

    def __exit__(self, *exc):
        if sys.platform == "win32":
            self._stream.stop_stream()
            self._stream.close()
            self._pa.terminate()
        else:
            self._stream.stop()
            self._stream.close()

    def read(self, timeout: float = 0.5) -> np.ndarray:
        """Bir parça (~0.1 sn) döner; ses gelmiyorsa (loopback sessizken veri vermez) sıfırlarla doldurur."""
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return np.zeros(int(RATE * CHUNK_S), np.float32)

    def _push(self, raw: np.ndarray):
        self._q.put(resample(raw, self._rate, self._ch))

    def _open_windows(self):
        import pyaudiowpatch as pa

        self._pa = pa.PyAudio()
        try:
            dev = self._pa.get_default_wasapi_loopback()
        except Exception as e:
            self._pa.terminate()
            raise RuntimeError(f"Sistem sesi yakalanamadı (WASAPI loopback bulunamadı): {e}")
        self._rate, self._ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])

        def cb(data, frames, t, status):
            self._push(np.frombuffer(data, np.float32))
            return None, pa.paContinue

        try:
            self._stream = self._pa.open(
                format=pa.paFloat32, channels=self._ch, rate=self._rate, input=True,
                input_device_index=dev["index"], frames_per_buffer=int(self._rate * CHUNK_S), stream_callback=cb,
            )
        except Exception:
            self._pa.terminate()
            raise

    def _open_mac(self):
        # ponytail: BlackHole kurulumu gerekir; sonraki adım ScreenCaptureKit ile kurulumsuz yakalama.
        import sounddevice as sd

        idx = next((i for i, d in enumerate(sd.query_devices())
                    if "blackhole" in d["name"].lower() and d["max_input_channels"] > 0), None)
        if idx is None:
            raise RuntimeError(
                "BlackHole sanal ses aygıtı bulunamadı.\n"
                "1) 'brew install blackhole-2ch' ile kurun.\n"
                "2) Audio MIDI Setup'ta BlackHole + hoparlörlerinizden bir 'Multi-Output Device' oluşturun.\n"
                "3) Sistem çıkışını bu Multi-Output Device yapın, sonra tekrar deneyin."
            )
        d = sd.query_devices(idx)
        self._rate, self._ch = int(d["default_samplerate"]), int(d["max_input_channels"])
        for attempt in range(3):
            self._stream = sd.InputStream(
                device=idx, channels=self._ch, samplerate=self._rate, dtype="float32",
                blocksize=int(self._rate * CHUNK_S), callback=lambda data, f, t, s: self._push(data.copy().reshape(-1)),
            )
            try:
                self._stream.start()
                return
            except sd.PortAudioError:
                # Core Audio aygıt değişiminde (ör. Bluetooth kulaklık bağlanırken) geçici -9986 verebiliyor
                self._stream.close()
                if attempt == 2:
                    raise
                time.sleep(0.5)
                sd._terminate()
                sd._initialize()  # aygıt listesini tazeler; sıra numarası değişmiş olabilir
                idx = next(i for i, d in enumerate(sd.query_devices())
                           if "blackhole" in d["name"].lower() and d["max_input_channels"] > 0)
