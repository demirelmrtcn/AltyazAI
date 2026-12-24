"""Canlı mod: sistem sesi -> konuşma bölütleme -> Whisper -> çeviri -> altyazı şeridi."""
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from . import library
from .capture import RATE, Capture
from .config import Config, cache_dir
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
MIN_LINES, MIN_SECONDS = 3, 30  # bundan kısa oturum kütüphaneye kaydedilmez
LOCK_AT = 1 << 30  # Windows kilidi zorunlu kilittir: dosya sonunun çok ötesindeki bayt kilitlenir, okuma etkilenmez
MONTHS = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()

class Segmenter:
    """Enerji tabanlı basit bölütleyici: feed() tamamlanan (ses, süre_sınırında_kesildi, başlangıç_sn, bitiş_sn) parçalarını döner.
    now: verilen sesin bittiği an (oturum başından sn). Başlangıç konuşma başlarken bu saatten, uzunluk sesten hesaplanır."""

    def __init__(self):
        self._rest = np.zeros(0, np.float32)
        self._buf: list[np.ndarray] = []
        self._speech = False
        self._silence = 0
        self._voiced = 0
        self._start = 0.0
        self._pre: deque = deque(maxlen=PRE_FRAMES)

    def feed(self, x: np.ndarray, now: float = 0.0) -> list[tuple[np.ndarray, bool, float, float]]:
        x = np.concatenate([self._rest, x])
        n = len(x) // FRAME * FRAME
        self._rest = x[n:]
        out = []
        for k, f in enumerate(x[:n].reshape(-1, FRAME)):
            voiced = float(np.sqrt(np.mean(f * f))) > THRESH
            if not self._speech:
                if not voiced:
                    self._pre.append(f)
                    continue
                self._speech = True
                self._start = max(now - (len(x) - k * FRAME + len(self._pre) * FRAME) / RATE, 0.0)
                self._buf = list(self._pre)
            self._buf.append(f)
            self._voiced += voiced
            self._silence = 0 if voiced else self._silence + 1
            if self._silence >= SIL_FRAMES or len(self._buf) >= MAX_FRAMES:
                if self._voiced >= MIN_VOICED:
                    end = self._start + (len(self._buf) - self._silence) * FRAME / RATE
                    out.append((np.concatenate(self._buf), self._silence < SIL_FRAMES, self._start, end))
                self._buf, self._speech, self._silence, self._voiced = [], False, 0, 0
                self._pre.clear()
        return out


class Joiner:
    """Cümle ortasında kesilen ya da çok kısa parçaları sonrakiyle birleştirir (tek kelimelik satır kalmasın)."""

    def __init__(self):
        self.text, self.since = "", 0.0
        self.start = self.end = 0.0  # dönen metnin sesteki aralığı

    def push(self, en: str, cut: bool, now: float, start: float = 0.0, end: float = 0.0) -> str | None:
        """Çevrilecek metni döner; parça bekletilecekse None."""
        if not self.text:
            self.start = start
        self.end = end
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


def _lock(fd: int) -> bool:
    """Günlüğü bu dosya tanıtıcısına kilitler (kapanınca ya da süreç ölünce kendiliğinden açılır)."""
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, LOCK_AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _write_record(rec_id: str, meta: dict, rows: list) -> str | None:
    if len(rows) < MIN_LINES or rows[-1][1] < MIN_SECONDS:
        return None
    d = datetime.fromisoformat(meta["created"])
    off = not meta.get("insights", True)
    library.save({"version": 1, "id": rec_id, "title": f"Canlı kayıt, {d.day} {MONTHS[d.month - 1]} {d.year} {d:%H:%M}",
                  "source": "live", "path": "", "created": meta["created"], "duration": rows[-1][1], "model": meta.get("model", ""),
                  "segments": rows, "status": "skipped" if off else "failed",
                  "reason": "Özet ayarı kapalı" if off else "Özet henüz çıkarılmadı",
                  "summary": "", "chapters": [], "source_chapters": [], "source_chapters_kind": "", "terms": {}})
    return rec_id


def recover() -> list[str]:
    """Çökmeden kalan günlükleri kayda çevirir (açılışta çağrılır). Süren oturumun (başka süreçte de) günlüğüne dokunmaz."""
    out = []
    for p in sorted((cache_dir() / "live").glob("live-*.jsonl")):
        try:
            fd = os.open(p, os.O_RDWR | getattr(os, "O_BINARY", 0))
            with os.fdopen(fd, "rb") as f:
                if not _lock(fd):
                    continue
                f.seek(0)
                meta, rows = {}, []
                for line in f.read().decode("utf-8", "replace").splitlines():
                    try:
                        v = json.loads(line)
                    except ValueError:  # yarım kalan son satır
                        continue
                    if isinstance(v, dict):
                        meta = v
                    elif (isinstance(v, list) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v[:2])
                          and all(isinstance(x, str) for x in v[2:])):
                        rows.append(v)
                if not isinstance(meta.get("created"), str):
                    meta["created"] = datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                if library.load(p.stem) is None and (rid := _write_record(p.stem, meta, rows)):
                    out.append(rid)
            p.unlink()
        except (OSError, ValueError):  # okunamadı ya da yazılamadı: günlük sonraki açılışa kalır
            continue
    return out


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
        self._jlock = threading.Lock()
        self._reset()

    def _reset(self):
        now = datetime.now().astimezone()
        self.id = f"live-{now:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        self.meta = {"created": now.isoformat(timespec="seconds"), "insights": self.cfg.insights,
                     "model": f"{self.cfg.provider}:{self.cfg.anthropic_model if self.cfg.provider == 'anthropic' else self.cfg.ollama_model}"}
        self.lines: list[list] = []  # [başlangıç_sn, bitiş_sn, İngilizce, Türkçe]
        self._fd: int | None = None
        self._closed, self._saved = False, None

    def _record(self, start: float, end: float, en: str, tr: str) -> None:
        """Satırı belleğe ve günlüğe ekler; disk hatası canlı altyazıyı bozmaz. Yalnız metin yazılır, ses asla."""
        row = [round(start, 2), round(end, 2), en, tr]
        with self._jlock:
            if self._closed:
                return
            self.lines.append(row)
            if not self.cfg.live_save:
                return
            try:
                data = json.dumps(row, ensure_ascii=False) + "\n"
                if self._fd is None:
                    p = library.journal_path(self.id)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    self._fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0))
                    _lock(self._fd)
                    data = json.dumps(self.meta, ensure_ascii=False) + "\n" + "".join(
                        json.dumps(r, ensure_ascii=False) + "\n" for r in self.lines)
                os.write(self._fd, data.encode("utf-8", "replace"))
            except OSError:
                pass

    def save(self) -> str | None:
        """Oturum durduktan sonra çağrılır: kaydı kütüphaneye yazar, günlüğü siler. Kayıt kimliği ya da None
        (kayıt kapalı, çok kısa oturum, ya da yazılamadı: o zaman günlük kalır, recover() sonra dener)."""
        with self._jlock:
            if self._closed:
                return self._saved
            self._closed = True
            fd, self._fd = self._fd, None
        try:
            if self.cfg.live_save:
                self._saved = _write_record(self.id, self.meta, self.lines)
            done = True
        except OSError:
            done = False
        try:
            if fd is not None:
                os.close(fd)
            if done:
                library.journal_path(self.id).unlink(missing_ok=True)
        except OSError:
            pass
        return self._saved

    def start(self):
        self._stop.clear()
        self._reset()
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
                audio, cut, start, end = item
                en = " ".join(s.text.strip() for s in transcribe(audio, self.cfg.whisper_model)).strip()
                if not is_hallucination(en):
                    show(joiner.push(en, cut, time.monotonic(), start, end))

            def show(en):
                if not en:
                    return
                start, end = joiner.start, joiner.end
                try:
                    tr = translate_one(en, self.cfg, ctx[-3:], timeout=LIVE_TIMEOUT)
                except Exception:
                    self._record(start, end, en, "")  # çevrilemese de döküm eksik kalmasın
                    raise
                ctx.append(tr)
                if not self._stop.is_set():
                    self.text.emit(tr)
                    self._record(start, end, en, tr)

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
                    last_audio = t0 = time.monotonic()
                    warned = False
                    while not self._stop.is_set():
                        chunk = cap.read()
                        now = time.monotonic()
                        pending.extend(seg.feed(chunk, now - t0))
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
    recover()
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
    session.stop()
    session.wait(2)
    if session.save():
        print("Döküm kütüphaneye kaydedildi.")
