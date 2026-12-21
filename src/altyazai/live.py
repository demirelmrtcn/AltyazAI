"""Canlı mod: sistem sesi -> konuşma bölütleme -> Whisper -> çeviri -> altyazı şeridi."""
import sys
import threading
import time
from collections import deque

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from .capture import RATE, Capture
from .config import Config
from .overlay import Overlay
from .subtitles import is_hallucination

FRAME = RATE // 50  # 20 ms
THRESH = 0.008  # RMS; bunun altı sessizlik
SIL_FRAMES = 25  # ~0.5 sn sessizlikte kes
MAX_FRAMES = 300  # en fazla ~6 sn
MIN_VOICED = 15  # ~0.3 sn'den az konuşma parçayı at
PRE_FRAMES = 10  # ~200 ms ön tampon: ilk hece kırpılmasın
NO_AUDIO_S = 15  # bu kadar sn gerçek ses gelmezse uyar
MAX_FAILS = 5  # ardışık parça hatasında oturumu durdur
LIVE_TIMEOUT = 20  # canlı çeviri isteği zaman aşımı (sn)
PENDING_MAX = 2  # işlenmeyi bekleyen parça sınırı; aşılırsa en eskiler atılır (gecikme birikmesin)
SHORT_WORDS = 4  # bundan az kelimeli parça tek başına satır olmaz, sonrakiyle birleşir
CARRY_MAX_WORDS = 40  # bekletilen metin bu kadar kelimeyi geçince beklemeden çevrilir
CARRY_IDLE_S = 2.0  # bekletilen metin, bu kadar sn sonra tek başına çevrilir (kısa parça konuşma sürdükçe bekler)

class Segmenter:
    """Enerji tabanlı basit bölütleyici: feed() tamamlanan (ses, süre_sınırında_kesildi) parçalarını döner."""

    def __init__(self):
        self._rest = np.zeros(0, np.float32)
        self._buf: list[np.ndarray] = []
        self._speech = False
        self._silence = 0
        self._voiced = 0
        self._pre: deque = deque(maxlen=PRE_FRAMES)

    def feed(self, x: np.ndarray) -> list[tuple[np.ndarray, bool]]:
        x = np.concatenate([self._rest, x])
        n = len(x) // FRAME * FRAME
        self._rest = x[n:]
        out = []
        for f in x[:n].reshape(-1, FRAME):
            voiced = float(np.sqrt(np.mean(f * f))) > THRESH
            if not self._speech:
                if not voiced:
                    self._pre.append(f)
                    continue
                self._speech = True
                self._buf = list(self._pre)
            self._buf.append(f)
            self._voiced += voiced
            self._silence = 0 if voiced else self._silence + 1
            if self._silence >= SIL_FRAMES or len(self._buf) >= MAX_FRAMES:
                if self._voiced >= MIN_VOICED:
                    out.append((np.concatenate(self._buf), self._silence < SIL_FRAMES))
                self._buf, self._speech, self._silence, self._voiced = [], False, 0, 0
                self._pre.clear()
        return out


class Joiner:
    """Cümle ortasında kesilen ya da çok kısa parçaları sonrakiyle birleştirir (tek kelimelik satır kalmasın)."""

    def __init__(self):
        self.text, self.since = "", 0.0

    def push(self, en: str, cut: bool, now: float) -> str | None:
        """Çevrilecek metni döner; parça bekletilecekse None."""
        en = f"{self.text} {en}".strip()
        if len(en.split()) < CARRY_MAX_WORDS and (cut or len(en.split()) < SHORT_WORDS):
            # kesilen parçaya Whisper'ın koyduğu nokta cümleyi bölmesin
            self.text, self.since = (en.rstrip(" .") if cut else en), now
            return None
        self.text = ""
        return en

    def flush(self, now: float, speaking: bool = False) -> str | None:
        if speaking and len(self.text.split()) < SHORT_WORDS:
            self.since = now  # devamı söyleniyor: kısa parça onu bekler (uzun yarım parça beklemez, gecikme büyümesin)
        if self.text and now - self.since >= CARRY_IDLE_S:
            text, self.text = self.text, ""
            return text
        return None


def drain(pending: deque, stop: threading.Event, handle, idle=None) -> None:
    """Bekleyen parçaları sırayla işler (en yeni PENDING_MAX parça tutulur); boşta idle() çağrılır."""
    while not stop.is_set():
        try:
            item = pending.popleft()
        except IndexError:
            if idle:
                idle()
            time.sleep(0.05)
            continue
        handle(item)


class LiveSession(QObject):
    text = Signal(str)
    status = Signal(str)
    error = Signal(str)
    finished = Signal()

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()  # bloklamaz; bitişi `finished` sinyali bildirir

    def wait(self, timeout: float) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self):
        from .transcribe import transcribe
        from .translate import translate_one

        try:
            seg, ctx, pending = Segmenter(), [], deque(maxlen=PENDING_MAX)
            ready, fails, joiner = threading.Event(), [0], Joiner()

            def handle(item):
                audio, cut = item
                en = " ".join(s.text.strip() for s in transcribe(audio, self.cfg.whisper_model)).strip()
                if not is_hallucination(en):
                    show(joiner.push(en, cut, time.monotonic()))

            def show(en):
                if not en:
                    return
                tr = translate_one(en, self.cfg, ctx[-3:], timeout=LIVE_TIMEOUT)
                ctx.append(tr)
                if not self._stop.is_set():
                    self.text.emit(tr)

            def idle():
                # boş turda safe() çağrılmaz: hata sayacını sıfırlardı
                if en := joiner.flush(time.monotonic(), seg._speech):
                    safe(show, en)

            def safe(fn, *a):
                try:
                    fn(*a)
                    fails[0] = 0
                except Exception as e:
                    fails[0] += 1
                    if fails[0] >= MAX_FAILS:
                        self.error.emit(f"{MAX_FAILS} parça üst üste işlenemedi, durduruldu: {e}")
                        self._stop.set()
                    else:
                        self.status.emit(f"Uyarı: bir parça atlandı ({str(e)[:80]})")

            def work():
                try:
                    self.status.emit("Model yükleniyor...")
                    transcribe(np.zeros(RATE, np.float32), self.cfg.whisper_model)  # ısınma, modelin kullanılacağı thread'de
                    ready.set()
                    drain(pending, self._stop, lambda item: safe(handle, item), idle)
                except Exception as e:
                    self.error.emit(str(e))
                    self._stop.set()

            worker = threading.Thread(target=work, daemon=True)
            worker.start()
            while not ready.is_set() and not self._stop.is_set():
                time.sleep(0.05)
            if ready.is_set():
                with Capture() as cap:
                    self.status.emit("Dinleniyor...")
                    last_audio = time.monotonic()
                    warned = False
                    while not self._stop.is_set():
                        chunk = cap.read()
                        pending.extend(seg.feed(chunk))
                        now = time.monotonic()
                        if np.abs(chunk).max(initial=0) > 1e-4:
                            last_audio = now
                            if warned:
                                warned = False
                                self.status.emit("Dinleniyor...")
                        elif not warned and now - last_audio > NO_AUDIO_S:
                            warned = True
                            self.status.emit("Ses gelmiyor: ses aygıtı/izinleri kontrol edin"
                                             + (" (BlackHole + Çoklu Çıkış Aygıtı kurulu mu?)" if sys.platform == "darwin" else ""))
            self._stop.set()
            worker.join(timeout=5)
            self.status.emit("Durduruldu.")
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self._stop.set()  # hata yolunda da işçi iş parçacığı dursun
            self.finished.emit()


def run_live(cfg: Config) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    overlay = Overlay()
    session = LiveSession(cfg)
    session.text.connect(overlay.show_text)
    session.status.connect(print)
    session.error.connect(lambda m: (print("Hata:", m), app.quit()))
    app.aboutToQuit.connect(lambda: (session.stop(), session.wait(2)))
    session.start()
    print("Canlı altyazı çalışıyor. Çıkmak için Ctrl+C.")
    import signal
    from PySide6.QtCore import QTimer
    signal.signal(signal.SIGINT, lambda *a: app.quit())
    QTimer(app, interval=300, timeout=lambda: None).start()  # Ctrl+C'nin işlenmesi için
    app.exec()
