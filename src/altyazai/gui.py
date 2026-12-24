"""Ana pencere: tek pencere, ana ekran (indir / canlı altyazı) ve ayarlar ekranı."""
import html
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLayout,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from . import library, live
from .config import Config
from .gui_setup import EMBED_MODEL, GlossaryPage, SetupCard
from .gui_summary import MEDIA_EXTS, LibraryPage, MiniTimeline, SummaryPage, Timeline, clean, retryable, video_exists
from .gui_widgets import DropOverlay, FocusRing, ProgressBlock, QueueList, Segmented
from .live import LiveSession
from .overlay import Overlay

MEDIA_FILTER = "Video ve ses dosyaları (" + " ".join(f"*.{e}" for e in sorted(MEDIA_EXTS)) + ");;Tüm dosyalar (*)"
MAIN_SIZE, SETTINGS_SIZE, PAGE_SIZE = (720, 480), (720, 660), (720, 617)  # PAGE_SIZE: özet ve Videolarım
SUMMARY_SIZE = (960, 720)  # özetin ilk boyutu (ekrana göre kısılır)
PLAYER_SIZE = (1080, 720)
RETRY_CLOSE_WAIT = 60  # sn: kapanırken özet denemesinin kendiliğinden bitmesi için azami bekleme
PAGE_MAIN, PAGE_SETTINGS, PAGE_SUMMARY, PAGE_LIBRARY, PAGE_GLOSSARY, PAGE_PLAYER = range(6)  # oynatıcı sonradan eklenir: en sonda
OLLAMA_URL = "https://ollama.com/download"
STEP_TITLES = ("Video indiriliyor", "Yazıya dökülüyor", "Türkçeye çevriliyor", "Altyazı gömülüyor")


@contextmanager
def _clean_env():
    """Bizim Qt ayarlarımız (paketli sürümde QT_PLUGIN_PATH) açılan programa geçmez: VLC gibi Qt kullananlar
    "could not find or load the Qt platform plugin" hatasıyla açılmıyordu."""
    ours = {k: os.environ.pop(k) for k in list(os.environ) if k.upper().startswith(("QT_", "QML"))}
    try:
        yield
    finally:
        os.environ.update(ours)


def open_folder(path: str) -> None:
    """Klasörü ya da dosyayı sistemin programında açar."""
    with _clean_env():
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path])


def open_url(url: str) -> None:
    """Bağlantıyı sistemin tarayıcısında açar."""
    with _clean_env():
        QDesktopServices.openUrl(QUrl(url))


def step_of(frac: float) -> int:
    """pipeline.py ilerleme kesri -> 1..4: indirme <0.2, yazıya dökme <0.5, çeviri (+kısaltma) <0.95, gömme."""
    return 1 if frac < 0.2 else 2 if frac < 0.5 else 3 if frac < 0.95 else 4


def fmt_remaining(elapsed: float, pct: int, start_pct: int = 0) -> str:
    """Kalan süre: geçen süre, işin ilk kesrinden (devam eden işte >0) bu yana alınan yola göre ölçeklenir."""
    done = pct - start_pct
    if done <= 3:
        return ""
    s = round(elapsed * (100 - pct) / done)
    return f"Kalan ~{s // 60} dk {s % 60} sn" if s >= 60 else f"Kalan ~{s} sn"


def display_path(p: str) -> str:
    """Giriş alanları için: ev klasörü altındaki yol "~\\..." / "~/..." görünür (config'te mutlak yol kalır)."""
    home = str(Path.home())
    return "~" + p[len(home):] if p == home or p.startswith(home + os.sep) else p


def real_path(p: str) -> str:
    return str(Path.home()) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else p


def short_path(p: str) -> str:
    home = str(Path.home())
    return ("~" + p[len(home):] if p.startswith(home) else p).replace("\\", "/")


def clean_input(text: str) -> str:
    """Giriş kutusu metni: boşlukları ve Windows'tan yapıştırılan tırnakları ("C:\\...") temizler."""
    t = text.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
        t = t[1:-1].strip()
    return t


def is_local(source: str) -> bool:
    from . import pipeline  # tembel: pipeline ağır modüller çeker

    try:
        return bool(pipeline.is_local(source))
    except Exception:
        return False


@dataclass(eq=False)
class Pull:
    """Süren model indirmesi."""
    model: str
    url: str
    cancel: threading.Event
    thread: threading.Thread | None = None
    status: str = "Başlatılıyor…"
    frac: float | None = None


@dataclass(eq=False)
class Job:
    source: str
    title: str
    state: str = "wait"  # wait | run | done | fail
    error: str = ""
    path: str = ""
    summary_id: str = ""  # bitince: özeti (ya da yeniden denenebilir hatası) olan kütüphane kaydının kimliği


class JobQueue:
    """Sıralı iş listesi (Qt'siz): tek seferde bir iş, ekleme/kaldırma/yeniden deneme kuralları."""

    def __init__(self):
        self.jobs: list[Job] = []

    def busy(self) -> bool:
        return any(j.state in ("wait", "run") for j in self.jobs)

    def add(self, pairs: list[tuple[str, str]]) -> int:
        """(kaynak, başlık) çiftlerini ekler; bekleyen/işlenen aynı kaynak atlanır, eski başarısız kopya yenisiyle değişir."""
        if not self.busy():  # boştayken: bitmiş eski liste temizlenir, başarısızlar kalır
            self.jobs = [j for j in self.jobs if j.state != "done"]
        n = 0
        for source, title in pairs:
            if any(j.source == source and j.state in ("wait", "run") for j in self.jobs):
                continue
            self.jobs = [j for j in self.jobs if not (j.source == source and j.state == "fail")]
            self.jobs.append(Job(source, title))
            n += 1
        return n

    def next_waiting(self) -> Job | None:
        return next((j for j in self.jobs if j.state == "wait"), None)

    def remove(self, job: Job) -> None:
        if job.state in ("wait", "fail"):
            self.jobs.remove(job)

    def retry(self, job: Job) -> None:
        if job.state != "fail":
            return
        if any(j.source == job.source and j.state in ("wait", "run") for j in self.jobs):
            self.jobs.remove(job)  # aynı kaynak zaten sırada
        else:
            job.state, job.error = "wait", ""

    def counts(self) -> tuple[int, int]:
        """(biten, başarısız)"""
        return (sum(j.state == "done" for j in self.jobs), sum(j.state == "fail" for j in self.jobs))


class DownloadWorker(QThread):
    progress = Signal(str, float)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, url: str, cfg: Config):
        super().__init__()
        self.url, self.cfg = url, cfg

    def run(self):
        try:
            from .pipeline import run

            self.done.emit(str(run(self.url, self.cfg, lambda s, f: self.progress.emit(s, f))))
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)


class ExpandWorker(QThread):
    """Bağlantıyı (oynatma listesi olabilir) arka planda videolara açar; ağ çağrısı yapabilir."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, source: str, cfg: Config):
        super().__init__()
        self.source, self.cfg = source, cfg

    def run(self):
        try:
            from .pipeline import expand

            self.done.emit(list(expand(self.source, self.cfg)))
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)


class InsightsWorker(QThread):
    """Kayıttaki metinden bölüm ve özeti yeniden üretir (pipeline.retry_insights); ağ/model çağrısı yapar."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, rec_id: str, cfg: Config):
        super().__init__()
        self.rec_id, self.cfg = rec_id, cfg

    def run(self):
        try:
            from .pipeline import retry_insights

            self.done.emit(retry_insights(self.rec_id, self.cfg))
        except Exception as e:
            self.failed.emit((str(e) or type(e).__name__)[:300])


class AskWorker(QThread):
    """Soruyu yanıtlar: rec_id doluysa o kaydın metnine göre (ask.answer), boşsa bütün videolara (search.answer_all);
    ağ/model çağrısı yapar."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, rec_id: str, question: str, cfg: Config):
        super().__init__()
        self.rec_id, self.question, self.cfg = rec_id, question, cfg

    def run(self):
        try:
            if not self.rec_id:
                from . import search

                return self.done.emit(search.answer_all(self.question, self.cfg))
            from .ask import answer

            rec = library.load(self.rec_id)
            if not rec:
                raise RuntimeError("Bu videonun kaydı bulunamadı.")
            self.done.emit(answer(rec, self.question, self.cfg))
        except Exception as e:
            self.failed.emit((str(e) or type(e).__name__)[:300])


class ApplyWorker(QThread):
    """Düzeltmeleri videoya yazar (edits.apply_edits): ffmpeg, saniyeler-dakika sürer."""

    failed = Signal(str)

    def __init__(self, rec_id: str):
        super().__init__()
        self.rec_id = rec_id

    def run(self):
        try:
            from . import edits

            edits.apply_edits(self.rec_id)
        except Exception as e:
            self.failed.emit((str(e) or type(e).__name__)[:300])


def _summary_id(source: str) -> str:
    """Biten işin kütüphane kaydı özetliyse ya da özeti yeniden denenebilirse kimliği, yoksa boş."""
    from . import pipeline  # tembel: pipeline ağır modüller çeker

    try:
        rid = pipeline.record_id(source)
        rec = library.load(rid)
    except Exception:
        return ""
    return rid if rec and rec.get("status") in ("ok", "failed") else ""


def _field(label: str, w: QWidget) -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lay.addWidget(QLabel(label, objectName="field"))
    lay.addWidget(w)
    return box


def _column(*items) -> QVBoxLayout:
    col = QVBoxLayout()
    col.setSpacing(12)  # ayarlar 660 px'e paylı sığsın (macOS yazı ölçüleri daha yüksek)
    for it in items:
        if isinstance(it, int):
            col.addSpacing(it)
        elif isinstance(it, QLayout):
            col.addLayout(it)
        else:
            col.addWidget(it)
    col.addStretch()
    return col


class MainWindow(QMainWindow):
    # arka plan iş parçacıklarından (Python thread) arayüze
    _checked = Signal(int, str)  # denetim sırası, "ok" | "no_server" | "no_model"
    _pull_progress = Signal(object, str, object)  # Pull, durum metni, kesir ya da None
    _pull_ended = Signal(object, str)  # Pull, hata metni (boş: hata yok)
    _recovered = Signal(object)  # çökmeden kalan canlı kayıtların kimlikleri

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AltyazAI")
        self.setWindowIcon(theme.app_icon())
        self.setAcceptDrops(True)
        self.cfg = Config.load()
        self.session: LiveSession | None = None
        self.overlay = Overlay()
        self.worker: DownloadWorker | None = None
        self.q = JobQueue()
        self.expander: ExpandWorker | None = None
        self.retrier: InsightsWorker | None = None  # özet yeniden denemesi (tek seferde bir tane; altyazı kuyruğuyla yan yana çalışmaz)
        self._retry_id = ""
        self.asker: AskWorker | None = None  # videoya soru (tek seferde bir tane; kuyruk, özet denemesi ve canlı modla yan yana çalışmaz)
        self._ask_id = ""  # "": soru bütün videolara
        self._saved_id = ""  # canlı sekmede "Videolarım'a eklendi" satırının kaydı
        self._ask_res: tuple | None = None
        self._retry_res: tuple | None = None
        self._retry_err: dict[str, str] = {}  # kayıt kimliği -> son yeniden denemenin hatası (oturum boyunca)
        self._sum_from = PAGE_MAIN
        self.player_page = None  # ilk izlemede kurulur: QtMultimedia açılışı yavaşlatmasın
        self._play_from = PAGE_MAIN
        self.writer: ApplyWorker | None = None  # düzeltmeleri videoya yazma (kuyruk ve özet denemesiyle yan yana çalışmaz)
        self._write_id = self._write_err = ""
        self._prog_rec = ""  # ilerleme bloğundaki "Özet" bağlantısının kaydı
        self._expand_q: list[str] = []  # incelenmeyi bekleyen bağlantılar (sırayla, tek seferde biri)
        self._expand_res: tuple | None = None
        self._expand_src = ""
        self._step1 = STEP_TITLES[0]
        self._first = 0.0
        self._link = "#0f766e"
        self._prog_on = False  # ilerleme / bitti bloğu görünür mü
        self.cur: Job | None = None
        self._closing = False
        self._setup = ""  # kurulum kartı: "" | "no_server" | "no_model"
        self._setup_note = ""  # duran / başarısız indirmenin notu
        self._check_gen = 0  # eski denetimin geç gelen sonucu yok sayılır
        self._pull: Pull | None = None
        self._embed_need = False  # soru kutusunda embeddinggemma indirme düğmesi
        self._embed_note = ""
        self._checked.connect(self._on_checked)
        self._pull_progress.connect(self._on_pull_progress)
        self._pull_ended.connect(self._on_pull_ended)
        self._fail_msg = ""  # kuyruk durduğunda gösterilecek son hata (tam metin)
        self._last_path = ""  # son biten işin çıktı yolu
        self._drop_ok = False
        self._t0 = 0.0
        self._last_frac = 0.0
        self.stack = QStackedWidget()
        self.stack.addWidget(self._main_page())
        self.stack.addWidget(self._settings_page())
        self.sum_page, self.lib_page = SummaryPage(), LibraryPage()
        self.stack.addWidget(self.sum_page)
        self.stack.addWidget(self.lib_page)
        self.gloss_page = GlossaryPage()
        self.gloss_page.done.connect(lambda: self._show_page(PAGE_SETTINGS))
        self.stack.addWidget(self.gloss_page)
        self._wire_pages()
        root = QWidget(objectName="root")
        root.setFocusPolicy(Qt.ClickFocus)
        QVBoxLayout(root).setContentsMargins(0, 0, 0, 0)
        root.layout().addWidget(self.stack)
        self.setCentralWidget(root)
        self.drop = DropOverlay(root)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.cfg.theme == "system" and self._apply_theme())
        self._apply_theme()
        self._show_page(0)
        self._check_setup()
        self._recover()

    # ---------- tema ----------
    def _is_dark(self) -> bool:
        return theme.tokens(self.cfg.theme) is theme.DARK

    def _apply_theme(self):
        t = theme.tokens(self.cfg.theme)
        pal = QApplication.palette()
        pal.setColor(QPalette.Link, QColor(t["link"]))
        pal.setColor(QPalette.LinkVisited, QColor(t["link"]))
        QApplication.setPalette(pal)
        self.setStyleSheet(theme.stylesheet(t))
        self.brand.setPixmap(theme.logo_pixmap(t))
        dark = t is theme.DARK
        self.theme_btn.setIcon(theme.icon("sun" if dark else "moon", t["muted"]))
        self.theme_btn.setToolTip("Açık temaya geç" if dark else "Koyu temaya geç")
        self.gear_btn.setIcon(theme.icon("gear", t["muted"]))
        for b, name in ((self.back_btn, "chevron-left"), (self.lib_btn, "library"), (self.sum_page.back_btn, "chevron-left"),
                        (self.lib_page.back_btn, "chevron-left"), (self.sum_page.detail.prev, "chevron-left"),
                        (self.gloss_page.back_btn, "chevron-left"),
                        (self.sum_page.detail.next, "chevron-right")):
            b.setIcon(theme.icon(name, t["muted"]))
        theme.CUR["t"] = t
        for cls in (Timeline, MiniTimeline):  # kendi çizen parçalar yeni renkleri okusun
            for w in self.findChildren(cls):
                w.update()
        self.sum_page.lst.viewport().update()
        if self.sum_page.lines is not None:
            self.sum_page.lines.viewport().update()
        self.link_icon.setPixmap(theme.icon("link", t["icon_link"], 18).pixmap(18, 18))
        self.pick_btn.setIcon(theme.icon("folder", t["muted"]))
        r, g, b, a = t["shadow"]
        self.shadow.setColor(QColor(r, g, b, a))
        self.prog.set_colors(t)
        self.setup_card.set_colors(t)
        self.drop.set_colors(t)
        segs = [self.seg, self.provider, self.theme_seg, self.insights_seg, self.save_seg]
        if self.player_page:
            self.player_page.apply_theme(t)
            segs.append(self.player_page.seg)
        for sg in segs:
            sg.set_shadow(not dark)
        self._link = t["link"]
        self._refresh_meta()

    def _toggle_theme(self):
        self.cfg = replace(self.cfg, theme="light" if self._is_dark() else "dark")
        self._apply_theme()
        try:
            self.cfg.save()
        except OSError as e:
            self._error(f"Ayarlar kaydedilemedi: {e}")

    # ---------- sayfalar ----------
    def _icon_btn(self, tip: str, slot) -> QPushButton:
        b = QPushButton(objectName="iconBtn")
        b.setFixedSize(44, 44)
        b.setIconSize(QSize(20, 20))
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(slot)
        return b

    def _main_page(self) -> QWidget:
        w = QWidget()
        self.brand = QLabel(objectName="brandText")
        self.lib_btn = self._icon_btn("Videolarım", lambda: self._show_page(PAGE_LIBRARY))
        self.lib_btn.setAccessibleName("Videolarım")
        self.theme_btn = self._icon_btn("", self._toggle_theme)
        self.gear_btn = self._icon_btn("Ayarlar", lambda: self._show_page(1))
        self.head = head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 18)
        head.setSpacing(4)
        head.addWidget(self.brand)
        head.addStretch()
        head.addWidget(self.lib_btn)
        head.addWidget(self.theme_btn)
        head.addWidget(self.gear_btn)

        self.seg = Segmented(["Videoyu indir", "Canlı altyazı"])
        self.seg.changed.connect(lambda _: self._sync_segment())
        self.h1 = QLabel(objectName="h1", alignment=Qt.AlignCenter)

        # indirme kartı
        self.link_icon = QLabel()
        self.url = QLineEdit(objectName="urlInput", placeholderText="Bağlantı yapıştır ya da dosya sürükle")
        self.url.setFixedHeight(44)
        self.url.setAccessibleName("Video bağlantısı ya da dosya yolu")
        self.url.setAcceptDrops(False)  # QLineEdit bırakılan dosyayı metin olarak yutmasın: pencere işler
        self.url.returnPressed.connect(self._submit)
        self.url.textChanged.connect(self._sync_btn_text)
        self.pick_btn = self._icon_btn("Dosya seç", self._pick_files)
        self.pick_btn.setAccessibleName("Dosya seç")
        self.dl_btn = QPushButton("İndir", objectName="primary")
        self.dl_btn.setFixedHeight(44)
        self.dl_btn.setCursor(Qt.PointingHandCursor)
        self.dl_btn.clicked.connect(self._submit)
        self.card_dl = self._card(self.link_icon, self.url, self.pick_btn, self.dl_btn)
        self.ring = FocusRing(self.url, self.card_dl)
        self.shadow = QGraphicsDropShadowEffect(blurRadius=24, xOffset=0, yOffset=6)
        self.card_dl.setGraphicsEffect(self.shadow)

        # canlı kart
        self.live_status = QLabel("Ekranda oynayan videonun sesi dinlenir ve altyazı ekranın altında gösterilir.", objectName="meta")
        self.live_status.setWordWrap(True)
        self.live_btn = QPushButton("Başlat", objectName="primary")
        self.live_btn.setFixedHeight(44)
        self.live_btn.setMinimumWidth(110)
        self.live_btn.setCursor(Qt.PointingHandCursor)
        self.live_btn.clicked.connect(self._toggle_live)
        self.card_live = self._card(self.live_status, self.live_btn, stretch_first=True)
        # canlı yazının saklanması: anahtar ve dürüst bir satır
        self.save_note = QLabel(objectName="hint", wordWrap=True, textFormat=Qt.PlainText)
        self.save_seg = Segmented(["Kaydet", "Kaydetme"], small=True)
        self.save_seg.setFixedWidth(196)
        self.save_seg.set_index(0 if self.cfg.live_save else 1)
        self.save_seg.changed.connect(self._set_live_save)
        self.live_opts = QWidget()
        opts = QHBoxLayout(self.live_opts)
        opts.setContentsMargins(18, 0, 0, 0)
        opts.setSpacing(12)
        opts.addWidget(self.save_note, 1)
        opts.addWidget(self.save_seg)
        self.saved_lbl = QLabel(objectName="rowTitle", textFormat=Qt.PlainText, wordWrap=True)
        self.sum_btn = QPushButton("Özetle", objectName="rowBtn")
        self.sum_btn.clicked.connect(self._summarize_saved)
        self.open_saved_btn = QPushButton("Kaydı aç", objectName="rowBtn")
        self.open_saved_btn.clicked.connect(lambda: self._open_rec(self._saved_id, PAGE_MAIN))
        self.saved_box = QFrame(objectName="queueRow")
        saved = QHBoxLayout(self.saved_box)
        saved.setContentsMargins(18, 8, 8, 8)
        saved.setSpacing(4)
        saved.addWidget(self.saved_lbl, 1)
        for b in (self.sum_btn, self.open_saved_btn):
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            saved.addWidget(b)
        self._sync_save_note()

        self.meta = QLabel(objectName="meta", alignment=Qt.AlignCenter, textFormat=Qt.RichText)
        self.meta.setWordWrap(True)
        self.meta.linkActivated.connect(lambda _: self._pick_dir())
        self.prog = ProgressBlock()
        self.prog.link_clicked.connect(lambda: open_folder(str(Path(self._last_path).parent) if self._last_path else self.cfg.out_dir))
        self.prog.summary_clicked.connect(lambda: self._open_rec(self._prog_rec, PAGE_MAIN))
        self.busy_lbl = QLabel("Bağlantı inceleniyor…", objectName="meta", alignment=Qt.AlignCenter, textFormat=Qt.PlainText)
        self.qlist = QueueList()
        self.qlist.remove.connect(self._remove_job)
        self.qlist.retry.connect(self._retry_job)
        self.qlist.summary.connect(lambda job: self._open_rec(job.summary_id, PAGE_MAIN))
        self._refresh_meta()
        self.setup_card = SetupCard()
        self.setup_card.download.connect(lambda: self._start_pull(self.cfg.ollama_model))
        self.setup_card.stop.connect(self._stop_pull)
        self.setup_card.open_site.connect(lambda: open_url(OLLAMA_URL))
        self.setup_card.recheck.connect(self._recheck)

        col = QVBoxLayout()
        col.setSpacing(22)
        col.addWidget(self.seg, 0, Qt.AlignHCenter)
        col.addWidget(self.h1)
        col.addWidget(self.card_dl)
        col.addWidget(self.card_live)
        col.addWidget(self.live_opts)
        col.addWidget(self.saved_box)
        col.addWidget(self.busy_lbl)
        col.addWidget(self.meta)
        col.addWidget(self.prog)
        col.addWidget(self.qlist)
        col.addWidget(self.setup_card)
        body = QVBoxLayout()
        body.setContentsMargins(56, 0, 56, 50)
        body.addStretch(1)
        body.addLayout(col)
        body.addStretch(1)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addLayout(body, 1)
        return w

    @staticmethod
    def _card(*items, stretch_first: bool = False) -> QFrame:
        card = QFrame(objectName="card")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 8, 8, 8)
        lay.setSpacing(8)
        for i, it in enumerate(items):
            lay.addWidget(it, 1 if (i == 0 and stretch_first) or isinstance(it, QLineEdit) else 0)
        return card

    def _set_meta(self, text: str, error: bool = False):
        """error=True: dış kaynaklı düz metin, HTML olarak yorumlanmaz (satır sonları korunur)."""
        self.meta.setText(html.escape(text).replace("\n", "<br>") if error else text)
        self.meta.setProperty("error", error)
        self.meta.style().unpolish(self.meta)
        self.meta.style().polish(self.meta)

    def _refresh_meta(self):
        c = self.cfg
        model = f"Yerel ({c.ollama_model})" if c.provider == "ollama" else f"Claude ({c.anthropic_model})"
        self._set_meta(f'Kayıt yeri: {short_path(c.out_dir)} · <a href="pick" style="color:{self._link}"><span style="color:{self._link}">değiştir</span></a> · Çeviri: {model}')

    def _sync_segment(self):
        dl = self.seg.index() == 0
        self.h1.setText("Hangi videoyu Türkçe izlemek istersin?" if dl else "Ekrandaki videoya canlı Türkçe altyazı")
        self.card_dl.setVisible(dl)
        self.card_live.setVisible(not dl)
        self.live_opts.setVisible(not dl)
        if self._saved_id and not dl:
            rec = clean(library.load(self._saved_id) or {})
            if rec:
                self.sum_btn.setVisible(retryable(rec))
            else:  # kayıt silinmiş
                self._saved_id = ""
        self.saved_box.setVisible(not dl and bool(self._saved_id))
        busy = bool(self.expander or self._expand_q)
        self.busy_lbl.setVisible(dl and busy)
        self.meta.setVisible(dl and not busy and (not self._prog_on or bool(self._fail_msg)))
        self.prog.setVisible(dl and self._prog_on)
        done, fail = self.q.counts()
        self.qlist.setVisible(dl and (len(self.q.jobs) > 1 or fail > 0 or bool(self._held() and self.q.next_waiting())))
        self._fit()

    def _col_widgets(self):
        return [self.seg, self.h1, self.card_dl, self.card_live, self.live_opts, self.saved_box, self.busy_lbl, self.meta, self.prog, self.qlist, self.setup_card]

    def _fit(self):
        """Ana ekran liste/ek satırla uzayabilir: en küçük yükseklik içeriğe göre (en az MAIN_SIZE); sığmıyorsa pencere büyür."""
        if self.stack.currentIndex() != PAGE_MAIN:
            return
        w = self.width() - 112  # yan boşluklar 56+56
        hs = [(x.heightForWidth(w) if x.hasHeightForWidth() else max(x.sizeHint().height(), x.minimumHeight())) for x in self._col_widgets() if not x.isHidden()]
        old, need = self.minimumHeight(), max(MAIN_SIZE[1], 80 + 50 + sum(hs) + 22 * (len(hs) - 1))  # başlık 80, alt boşluk 50, aralık 22
        self.setMinimumHeight(need)
        if self.height() < need or (self.height() == old and need < old):
            self.resize(self.width(), need)

    def _show_page(self, i: int):
        if self.stack.currentIndex() == PAGE_PLAYER and i != PAGE_PLAYER and not self.player_page.leave():
            return
        prev = self.stack.currentIndex()
        if prev == PAGE_GLOSSARY and i != PAGE_GLOSSARY and not self.gloss_page.confirm_discard():
            return
        self.stack.setCurrentIndex(i)
        w, h = {PAGE_MAIN: MAIN_SIZE, PAGE_SETTINGS: SETTINGS_SIZE, PAGE_GLOSSARY: SETTINGS_SIZE}.get(i, PAGE_SIZE)
        self.setMinimumSize(w, h)
        big = {PAGE_SUMMARY: SUMMARY_SIZE, PAGE_PLAYER: PLAYER_SIZE}.get(i)
        if big:  # özet ve oynatıcı daha ferah açılır, ama ekrana sığar (en küçük boyutun altına inmez)
            a, fr = self.screen().availableGeometry(), self.frameSize() - self.size()
            w, h = max(w, min(big[0], a.width() - fr.width())), max(h, min(big[1], a.height() - fr.height()))
        if not self.isMaximized():  # kullanıcının ekranı kaplayan penceresine dokunma
            self.resize(w, h)
            if big and not self.isFullScreen():  # büyüyen pencere ekran dışına taşmasın
                g = self.frameGeometry()
                self.move(max(a.left(), min(g.x(), a.right() + 1 - g.width())), max(a.top(), min(g.y(), a.bottom() + 1 - g.height())))
        if i == PAGE_MAIN:
            self._sync_segment()
            self.url.setFocus()
        else:
            if i == PAGE_SETTINGS and prev != PAGE_GLOSSARY:  # sözlükten dönüşte yarım kalan ayarlar korunur
                self._load_settings()
            elif i == PAGE_GLOSSARY:
                self.gloss_page.load()
            elif i == PAGE_LIBRARY:
                self._load_library()
            (self.player_page if i == PAGE_PLAYER else self.centralWidget()).setFocus()

    def _settings_page(self) -> QWidget:
        w = QWidget()
        self.back_btn = self._icon_btn("Geri", lambda: self._show_page(0))
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 8)
        head.setSpacing(8)
        head.addWidget(self.back_btn)
        head.addWidget(QLabel("Ayarlar", objectName="h1s"))
        head.addStretch()

        self.provider = Segmented(["Yerel (Ollama)", "Claude API"], small=True)
        self.ollama_model = QLineEdit()
        self.claude_model = QLineEdit()
        self.api_key = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Boşsa ANTHROPIC_API_KEY kullanılır")
        self.theme_seg = Segmented(["Açık", "Koyu", "Sistem"], small=True)
        self.insights_seg = Segmented(["Açık", "Kapalı"], small=True)
        self.whisper = QLineEdit()
        self.out_edit = QLineEdit()
        out_pick = QPushButton("Seç…", objectName="pick")
        out_pick.clicked.connect(lambda: self._pick_into(self.out_edit))
        self.cookies = QComboBox()
        self.cookies.addItem("Yok", "")
        for b in ("chrome", "edge", "firefox", "safari", "brave"):
            self.cookies.addItem(b, b)
        self.cookie_file = QLineEdit(placeholderText="cookies.txt")
        file_pick = QPushButton("Seç…", objectName="pick")
        file_pick.clicked.connect(self._pick_cookie_file)
        hint = QLabel("Chrome ve Edge çerezleri okunamıyor; cookies.txt dosyası seç.", objectName="hint")
        hint.setWordWrap(True)
        for e in (self.ollama_model, self.claude_model, self.api_key, self.whisper, self.out_edit, self.cookie_file):
            e.setFixedHeight(42)  # tasarımda input content-box: 40 + 2 px kenarlık
        self.cookies.setFixedHeight(40)
        for b in (out_pick, file_pick):
            b.setFixedHeight(42)
            b.setCursor(Qt.PointingHandCursor)

        def row(edit, btn):
            r = QHBoxLayout()
            r.setSpacing(8)
            r.addWidget(edit, 1)
            r.addWidget(btn)
            box = QWidget()
            box.setLayout(r)
            r.setContentsMargins(0, 0, 0, 0)
            return box

        gloss = QPushButton("Sözlüğü düzenle", objectName="rowBtn")
        gloss.setFixedHeight(24)
        gloss.setCursor(Qt.PointingHandCursor)
        gloss.clicked.connect(lambda: self._show_page(PAGE_GLOSSARY))
        tr_head = QHBoxLayout()
        tr_head.addWidget(QLabel("Çeviri", objectName="h2"))
        tr_head.addStretch()
        tr_head.addWidget(gloss)
        left = _column(tr_head, self.provider, _field("Ollama modeli", self.ollama_model),
                       _field("Claude modeli", self.claude_model), _field("API anahtarı", self.api_key),
                       _field("Bölüm ve özet çıkar", self.insights_seg), 10, QLabel("Görünüm", objectName="h2"), self.theme_seg)
        rec_head = QLabel("Ses ve kayıt", objectName="h2")
        rec_head.setFixedHeight(gloss.height())  # iki sütunun başlığı aynı hizada
        right = _column(rec_head, _field("Whisper modeli", self.whisper),
                        _field("Kayıt yeri", row(self.out_edit, out_pick)),
                        10, QLabel("YouTube erişimi", objectName="h2"), _field("Tarayıcı çerezleri", self.cookies),
                        _field("Çerez dosyası", row(self.cookie_file, file_pick)), hint)
        cols = QHBoxLayout()
        cols.setContentsMargins(40, 12, 40, 0)
        cols.setSpacing(32)
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)

        cancel = QPushButton("Vazgeç", objectName="ghost")
        cancel.setFixedHeight(44)
        cancel.clicked.connect(lambda: self._show_page(0))
        save = QPushButton("Kaydet", objectName="primary")
        save.setFixedHeight(44)
        save.setProperty("wide", True)
        save.setDefault(True)
        save.clicked.connect(self._save)
        for b in (cancel, save):
            b.setCursor(Qt.PointingHandCursor)
        foot = QHBoxLayout()
        foot.setContentsMargins(40, 10, 40, 20)
        foot.setSpacing(8)
        foot.addStretch()
        foot.addWidget(cancel)
        foot.addWidget(save)

        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addLayout(cols, 1)
        lay.addLayout(foot)
        return w

    def _load_settings(self):
        c = self.cfg
        self.provider.set_index(0 if c.provider == "ollama" else 1)
        self.ollama_model.setText(c.ollama_model)
        self.claude_model.setText(c.anthropic_model)
        self.api_key.setText(c.anthropic_api_key)
        self.theme_seg.set_index({"light": 0, "dark": 1}.get(c.theme, 2))
        self.insights_seg.set_index(0 if c.insights else 1)
        self.whisper.setText(c.whisper_model)
        self.out_edit.setText(display_path(c.out_dir))
        self.cookies.setCurrentIndex(max(self.cookies.findData(c.cookies_browser), 0))
        self.cookie_file.setText(display_path(c.cookies_file))
        for e in (self.out_edit, self.cookie_file, self.ollama_model, self.claude_model, self.whisper):
            e.setCursorPosition(0)

    def _save(self):
        self.cfg = replace(
            self.cfg, provider="ollama" if self.provider.index() == 0 else "anthropic",
            ollama_model=self.ollama_model.text().strip(), anthropic_model=self.claude_model.text().strip(),
            anthropic_api_key=self.api_key.text().strip(), whisper_model=self.whisper.text().strip(),
            cookies_browser=self.cookies.currentData(), cookies_file=real_path(self.cookie_file.text().strip()),
            out_dir=real_path(self.out_edit.text().strip()), theme=("light", "dark", "system")[self.theme_seg.index()],
            insights=self.insights_seg.index() == 0,
        )
        try:
            self.cfg.save()
        except OSError as e:
            return self._error(f"Ayarlar kaydedilemedi: {e}")
        self._apply_theme()
        self._refresh_meta()
        self._settings_changed()
        self._show_page(0)

    def _error(self, msg: str):
        box = QMessageBox(QMessageBox.Critical, "AltyazAI", msg, parent=self)
        box.setTextFormat(Qt.PlainText)  # hata metni HTML sayılmasın
        box.exec()

    def _pick_into(self, edit: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "Çıktı klasörü", edit.text())
        if d:
            edit.setText(display_path(d))
            edit.setCursorPosition(0)

    def _pick_cookie_file(self):
        f = QFileDialog.getOpenFileName(self, "Çerez dosyası", "", "Çerez dosyası (*.txt)")[0]
        if f:
            self.cookie_file.setText(display_path(f))
            self.cookie_file.setCursorPosition(0)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Çıktı klasörü", self.cfg.out_dir)
        if d:
            self.cfg = replace(self.cfg, out_dir=d)
            self._refresh_meta()

    # ---------- model kurulumu (Ollama) ----------
    def _check_setup(self):
        """Ollama ve çeviri modeli arka planda denetlenir (ollama.status birkaç saniye bekleyebilir)."""
        self._check_gen += 1
        if self.cfg.provider != "ollama":
            self._setup = ""
            return self._render_setup()
        gen, cfg = self._check_gen, self.cfg

        def work():
            try:
                from . import ollama

                res = ollama.status(cfg, cfg.ollama_model)
            except Exception:  # denetlenemedi: kart çıkmaz, iş sırasındaki hata zaten söyler
                res = "ok"
            try:
                self._checked.emit(gen, res)
            except RuntimeError:  # pencere bu arada yok edildi
                pass

        threading.Thread(target=work, daemon=True).start()

    def _on_checked(self, gen: int, res: str):
        if gen != self._check_gen or self._closing:
            return
        self._setup = "" if res == "ok" else res
        if not self._setup:
            self._setup_note = ""
        self._render_setup()
        self._sync_ask()

    def _recheck(self):
        self.setup_card.show_no_server(checking=True)
        self._check_setup()

    def _render_setup(self):
        p = self._pull
        if self.cfg.provider != "ollama":
            self.setup_card.hide()
        elif p:
            waits = "Sıradaki videolar indirme bitince başlar." if self._held() and self.q.next_waiting() else ""
            self.setup_card.show_pull(p.model, p.status, p.frac, waits, p.cancel.is_set())
        elif self._setup == "no_model":
            self.setup_card.show_missing(self.cfg.ollama_model, self._setup_note)
        elif self._setup == "no_server":
            self.setup_card.show_no_server()
        else:
            self.setup_card.hide()
        self._fit()

    def _held(self) -> bool:
        """Kuyruk, süren çeviri modeli indirmesini bekliyor mu (başarısız olmasın)."""
        p = self._pull
        return bool(p) and self.cfg.provider == "ollama" and p.model == self.cfg.ollama_model

    def _settings_changed(self):
        p = self._pull
        if p and (self.cfg.provider != "ollama" or p.url != self.cfg.ollama_url
                  or p.model not in (self.cfg.ollama_model, EMBED_MODEL)):
            p.cancel.set()  # artık istenmeyen indirme (Ollama indirilen kısmı saklar)
            self._pull = None
        self._setup_note = self._embed_note = ""
        if not self._pull or self._pull.model == EMBED_MODEL:
            self._setup = ""
        self._check_setup()
        self._render_setup()
        self._sync_ask()
        self._refresh_list()
        self._pump()

    def _start_pull(self, model: str):
        if self._pull or self._closing or self.cfg.provider != "ollama":
            return
        self._pull = p = Pull(model, self.cfg.ollama_url, threading.Event())
        cfg = self.cfg
        if model == EMBED_MODEL:
            self._embed_note = ""
        else:
            self._setup_note = ""

        def emit(signal, *args):
            try:
                signal.emit(p, *args)
            except RuntimeError:  # pencere bu arada yok edildi
                pass

        def work():
            err = ""
            try:
                from . import ollama

                ollama.pull(cfg, model, lambda s, f: emit(self._pull_progress, s, f), p.cancel.is_set)
            except Exception as e:
                err = (str(e) or type(e).__name__)[:300]
            emit(self._pull_ended, err)

        p.thread = threading.Thread(target=work, daemon=True)
        p.thread.start()
        self._render_setup()
        self._sync_ask()
        self._refresh_list()

    def _stop_pull(self):
        if self._pull:
            self._pull.cancel.set()
            self._render_setup()
            self._sync_ask()

    def _on_pull_progress(self, p: Pull, status: str, frac: float | None):
        if p is not self._pull:
            return
        p.status, p.frac = status, frac
        self._render_setup()
        self._sync_ask()

    def _on_pull_ended(self, p: Pull, err: str):
        if p is not self._pull:
            return
        self._pull = None
        stopped = p.cancel.is_set()
        note = ("Durduruldu. Sonraki sefer kaldığı yerden sürer." if stopped else
                f"İndirilemedi: {err}" if err else "")
        if p.model == EMBED_MODEL:
            self._embed_need = bool(note)
            self._embed_note = note or "Soru modeli indirildi. Soruyu yeniden sorabilirsin."
        else:
            self._setup_note = note
            if not note:
                self._setup = ""
        if note:  # durum değişmiş olabilir (ör. Ollama kapandı); not korunur
            self._check_setup()
        self._render_setup()
        self._sync_ask()
        self._refresh_list()
        self._pump()  # indirme bitti, durdu ya da olmadı: bekleyen işler başlar (olmadıysa olağan hatayı verir)

    # ---------- giriş: bağlantı / dosya ----------
    def _sync_btn_text(self):
        self.dl_btn.setText("Altyazı ekle" if is_local(clean_input(self.url.text())) else "İndir")

    def _submit(self):
        text = clean_input(self.url.text())
        if not text:
            return self._error("Lütfen bir video bağlantısı ya da dosya yolu girin.")
        self.url.clear()
        if is_local(text):
            self._enqueue([(os.path.abspath(real_path(text)), Path(text).name)])  # C:/a ile C:\\a aynı iş
        else:  # bağlantı oynatma listesi olabilir: ağ gerekir, arka planda açılır
            self._expand_q.append(text)
            self._expand_next()

    def _pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Video seç", "", MEDIA_FILTER)
        self._enqueue([(os.path.abspath(f), Path(f).name) for f in files])

    # sürükle-bırak: pencerenin her yerinde; yalnız ana ekran + indirme sekmesi, yalnız video/ses dosyaları
    @staticmethod
    def _dropped(ev) -> list[str]:
        return [os.path.abspath(p) for u in ev.mimeData().urls()
                if (p := u.toLocalFile()) and Path(p).is_file() and Path(p).suffix[1:].lower() in MEDIA_EXTS]

    def _drop_show(self, files: list[str] | None):
        if self.stack.currentIndex() == PAGE_MAIN:
            card = QRect(self.card_dl.mapTo(self.centralWidget(), QPoint(0, 0)), self.card_dl.size())
            top = self.head.geometry().bottom() + 1  # üst çubuk yerinde kalır
        else:  # özet / Videolarım: ana ekrandaki kartın yaklaşık yeri; bırakınca ana ekrana geçilir
            card, top = QRect(56, 150, self.centralWidget().width() - 112, 60), 80
        if files:
            self.drop.show_files([Path(f).name for f in files], self.q.busy(), card, top)
        else:
            self.drop.show_invalid(card, top)

    def dragEnterEvent(self, ev):
        # Geçersizde de enter kabul edilir (dragLeave garantisi için); bırakma dragMove'da reddedilir.
        # Dosya denetimi yalnız burada; dragMove sonucu kullanır.
        if self.stack.currentIndex() in (PAGE_SETTINGS, PAGE_GLOSSARY) or self.seg.index():  # ayarlarda yarım kalan düzenleme olabilir
            return
        files = self._dropped(ev)
        self._drop_ok = bool(files)
        ev.acceptProposedAction()
        self._drop_show(files)

    def dragMoveEvent(self, ev):
        if self._drop_ok:
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragLeaveEvent(self, ev):
        self._drop_ok = False
        self.drop.hide_soft()

    def dropEvent(self, ev):
        ok, self._drop_ok = self._drop_ok, False
        self.drop.hide_now()
        files = self._dropped(ev) if ok else []
        if files:
            ev.acceptProposedAction()
            if self.stack.currentIndex() != PAGE_MAIN:  # özet / Videolarım: kuyruk ana ekranda görünür
                self._show_page(PAGE_MAIN)
            self._enqueue([(f, Path(f).name) for f in files])

    # ---------- bağlantı inceleme (oynatma listesi) ----------
    def _expand_next(self):
        if self.expander or not self._expand_q or self._closing:
            return
        self._expand_src = self._expand_q.pop(0)
        self._expand_res = None
        self.expander = w = ExpandWorker(self._expand_src, self.cfg)
        w.done.connect(lambda items: setattr(self, "_expand_res", ("ok", items)))
        w.failed.connect(lambda msg: setattr(self, "_expand_res", ("err", msg)))
        w.finished.connect(self._expand_finished)
        w.start()
        self._sync_segment()

    def _expand_finished(self):
        """İş parçacığı bitti: sonucu işle (iletişim kutuları burada), sonra sıradaki bağlantıya geç."""
        if self._closing:  # kapatma sorusu açık: sonuç "Hayır"da işlenir
            return
        self.expander.wait()
        kind, val = self._expand_res or ("err", "Bağlantı incelenemedi.")
        if kind == "ok" and not val:
            kind, val = "err", "Bu bağlantıda video bulunamadı."
        if kind == "err":
            if not self.url.text().strip():
                self.url.setText(self._expand_src)
            self._error(val)
        elif len(val) == 1 or QMessageBox.question(
            self, "AltyazAI",
            f"Bu bağlantıda {len(val)} video var. Hepsi kuyruğa eklensin mi? Uzun sürebilir ve çok yer kaplayabilir.",
        ) == QMessageBox.Yes:
            self._enqueue([(i.source, i.title) for i in val])
        self.expander = None
        self._expand_next()
        self._sync_segment()

    # ---------- kuyruk ----------
    def _enqueue(self, pairs: list[tuple[str, str]]):
        if self.q.add(pairs):
            self._refresh_list()
            self._pump()

    def _refresh_list(self):
        self.qlist.set_jobs(self.q.jobs)
        self._sync_segment()
        if self._pull:  # karttaki "sıradakiler bekliyor" notu
            self._render_setup()

    def _remove_job(self, job: Job):
        self.q.remove(job)
        if not self.worker and not self.q.next_waiting():  # boşta: ekranı kalan işlere göre yeniden kur
            self._show_summary()
        self._refresh_list()

    def _retry_job(self, job: Job):
        self.q.retry(job)
        self._refresh_list()
        self._pump()

    def _pump(self):
        """Sıradaki bekleyen işi başlatır (tek seferde bir iş; ayarlar şimdi okunur)."""
        job = self.q.next_waiting()
        if self.worker or self.retrier or self.asker or self.writer or not job or self._closing:  # özet denemesi, soru (aynı model) ya da videoya yazma sürerken kuyruk bekler
            return
        if self._held():  # model iniyor
            return
        job.state, self.cur = "run", job
        self._fail_msg = ""
        self._step1 = "Video hazırlanıyor" if is_local(job.source) else STEP_TITLES[0]
        self._t0 = time.monotonic()
        self._prog_on = True
        self._last_frac = 0.0
        self._first = None
        self.prog.update_state(1, self._step1, 0, "", "")
        self.worker = w = DownloadWorker(job.source, self.cfg)
        w.progress.connect(self._progress)
        w.done.connect(self._job_done)
        w.failed.connect(self._job_failed)
        w.finished.connect(self._worker_finished)
        self._refresh_list()
        w.start()
        self._sync_retry()
        self._sync_ask()

    def _progress(self, stage: str, frac: float):
        if self._first is None:
            self._first = frac
        if frac < self._last_frac:  # geri gitme: yalnız ayrıntı metni güncellenir
            self.prog.detail.setText(stage)
            return
        self._last_frac = frac
        pct = int(frac * 100)
        step = step_of(frac)
        title = self._step1 if step == 1 else STEP_TITLES[step - 1]
        remaining = fmt_remaining(time.monotonic() - self._t0, pct, int(self._first * 100))
        self.prog.update_state(step, title, pct, stage, remaining)

    def _job_done(self, path: str):
        self.cur.state, self.cur.path = "done", path
        self.cur.summary_id = _summary_id(self.cur.source)
        self._last_path = path

    def _job_failed(self, msg: str):
        self.cur.state, self.cur.error = "fail", msg
        self._check_setup()  # neden eksik kurulumsa kart çıkar

    def _worker_finished(self):
        """İş parçacığı gerçekten bitti (sinyaller sıralı geldi): sıradakine geç ya da özeti göster."""
        self.worker.wait()
        self.worker = None
        if self.cur and self.cur.state == "run":  # sinyal vermeden bitti: "İşleniyor"da kalmasın
            self.cur.state, self.cur.error = "fail", "İşlem beklenmedik şekilde sona erdi."
        self._refresh_list()
        self._sync_retry()
        self._sync_ask()
        if self.q.next_waiting() and not self._held():
            return self._pump()
        self._show_summary()

    def _show_summary(self):
        """Kuyruk durdu: özet bloğu + (başarısız varsa) son hatanın tam metni; liste boşaldıysa başlangıç hali."""
        done, fail = self.q.counts()
        total = len(self.q.jobs)
        failed = [j for j in self.q.jobs if j.state == "fail"]
        self.prog.stop()
        if failed:
            last = failed[-1]
            self._fail_msg = f"İşlem başarısız oldu: {last.error}" if total == 1 else f"“{last.title}” işlenemedi: {last.error}"
            self._set_meta(self._fail_msg, error=True)
        else:
            self._fail_msg = ""
            self._refresh_meta()
        if done == 0:
            self._prog_on = False
        else:
            self._prog_on = True
            if total == 1:
                self._prog_rec = self.q.jobs[0].summary_id
                self.prog.show_done(self._last_path, summary=bool(self._prog_rec))
            else:
                folder = short_path(str(Path(self._last_path).parent)) if self._last_path else short_path(self.cfg.out_dir)
                self.prog.show_done(folder, f"{done} video hazır" + (f", {fail} başarısız" if fail else ""))
        self._sync_segment()

    # ---------- özet ve videolarım ----------
    def _wire_pages(self):
        sp, lp = self.sum_page, self.lib_page
        sp.back.connect(lambda: self._show_page(self._sum_from))
        sp.open_video.connect(lambda: self._open_video(sp.rec))
        sp.watch.connect(lambda t: self._open_video(sp.rec, t))
        sp.retry.connect(lambda: self._start_retry(sp.rec["id"]))
        sp.ask.connect(self._start_ask)
        sp.model_action.connect(lambda: self._stop_pull() if self._pull else self._start_pull(EMBED_MODEL))
        lp.back.connect(lambda: self._show_page(PAGE_MAIN))
        lp.add_video.connect(lambda: self._show_page(PAGE_MAIN))
        lp.open_summary.connect(self._open_from_library)
        lp.open_video.connect(self._open_video)
        lp.delete.connect(self._delete_rec)
        lp.open_text.connect(self._open_text)
        lp.ask_all.connect(self._start_ask_all)
        lp.open_hit.connect(self._open_hit)
        lp.model_action.connect(self._library_model)

    def _open_from_library(self, r: dict):
        """Özeti olan kayıt açılır; "Yeniden dene" / "Özet çıkar" ikinci bir tık istemeden denemeyi de başlatır."""
        self._open_summary(r, PAGE_LIBRARY)
        if retryable(r):
            self._start_retry(r["id"])

    def _open_text(self, r: dict):
        self._open_summary(r, PAGE_LIBRARY)
        self.sum_page.show_text()

    def _open_hit(self, rec_id: str, t: float | None):
        """Arama sonucu / yanıt kaynağı: video duruyorsa o saniyeden oynatıcı, yoksa özet (canlı kayıtta yazının o satırı)."""
        r = clean(library.load(rec_id) or {})
        if not r:
            return self._error("Bu videonun kaydı bulunamadı.")
        if t is not None and video_exists(r):
            return self._open_video(r, t)
        self._open_summary(r, PAGE_LIBRARY)
        if t is not None:
            self.sum_page.show_text(t)

    def _open_rec(self, rec_id: str, frm: int):
        self._open_summary(library.load(rec_id) if rec_id else None, frm)

    def _open_summary(self, rec: dict | None, frm: int):
        r = clean(rec) if rec else None
        if not r:
            return self._error("Bu videonun kaydı bulunamadı.")
        self._sum_from = frm
        self._load_summary(r)
        self._show_page(PAGE_SUMMARY)

    def _load_summary(self, r: dict):
        self.sum_page.load(r, err=self._retry_err.get(r["id"], ""))
        self._sync_retry()
        self._sync_ask()

    def _load_library(self, confirm: str | None = None):
        try:
            recs = [r for x in library.list_records() if (r := clean(x))]
        except OSError:
            recs = []
        self.lib_page.busy_id = self._retry_id if self.retrier else ""
        self.lib_page.load(recs, confirm)
        self._sync_ask()

    def _open_video(self, rec: dict | None, at: float | None = None):
        """Videoyu uygulama içi oynatıcıda açar (at: başlanacak saniye)."""
        if not rec or not video_exists(rec):  # path dış veri: yalnız var olan video/ses dosyası açılır
            return self._error("Video bulunamadı.")
        if self._remaking(rec["id"]):  # açık dosyanın üstüne Windows yazdırmaz: bölümler ya da yeni altyazı videoya giremezdi
            return self._error("Bu video şu anda işleniyor. Bitince izleyebilirsin.")
        if not self.player_page:
            from .gui_player import PlayerPage

            self.player_page = p = PlayerPage()
            self.stack.addWidget(p)
            p.back.connect(lambda: self._show_page(self._play_from))
            p.open_system.connect(lambda: self._open_system(p.rec))
            p.write.connect(self._start_write)
            self._apply_theme()
        self._play_from = self.stack.currentIndex()
        self.player_page.writing_id = self._write_id if self.writer else ""
        self.player_page.load(rec, at)
        self._sync_player()
        self._show_page(PAGE_PLAYER)

    def _remaking(self, rec_id: str) -> bool:
        """Bu kaydın videosu şimdi yeniden yazılacak mı (özet denemesi ya da kuyruktaki aynı video)."""
        if self.retrier and self._retry_id == rec_id:
            return True
        if not (self.worker and self.cur):
            return False
        from . import pipeline

        try:
            return pipeline.record_id(self.cur.source) == rec_id
        except OSError:  # kaynak dosya bu arada silindi
            return False

    def _open_system(self, rec: dict | None):
        if not rec or not video_exists(rec):
            return self._error("Video bulunamadı.")
        try:
            open_folder(rec["path"])  # dosyayı sistemin varsayılan oynatıcısında açar
        except OSError as e:
            self._error(f"Video açılamadı: {e}")

    # ---------- düzeltmeleri videoya yazma ----------
    def _sync_player(self):
        p = self.player_page
        if not p or not p.rec:
            return
        rid = p.rec["id"]
        write = ("Başka bir videoya yazılıyor." if self.writer and self._write_id != rid else
                 "Altyazı kuyruğu çalışırken videoya yazılamaz." if self.worker else
                 "Özet hazırlanırken videoya yazılamaz." if self.retrier else "")
        edit = ("Videoya yazılırken düzeltilemez." if self.writer and self._write_id == rid else
                "Bu video işlenirken düzeltilemez." if self._remaking(rid) else "")
        p.set_block(write, edit)

    def _start_write(self):
        p = self.player_page
        if self.writer or self.worker or self.retrier or self._closing or not p.rec:
            return
        self._write_id, self._write_err = p.rec["id"], ""
        self.writer = w = ApplyWorker(self._write_id)
        w.failed.connect(lambda msg: setattr(self, "_write_err", msg))
        w.finished.connect(self._write_finished)
        p.begin_write()  # Windows açık dosyanın üstüne yazdırmaz: önce bırak
        w.start()
        self._sync_retry()
        self._sync_ask()

    def _write_finished(self):
        if self._closing or not self.writer:  # kapatma sorusu açık: sonuç "Hayır"da işlenir
            return
        self.writer.wait()
        self.writer = None
        self.player_page.write_done(self._write_id, self._write_err, self.stack.currentIndex() == PAGE_PLAYER)
        self._sync_retry()
        self._sync_ask()
        self._pump()

    def _delete_rec(self, rec_id: str):
        """Yalnız kayıt JSON'u silinir. Özeti hazırlanan kayıt silinmez: iş bitince kaydı yeniden yazardı."""
        if self.retrier and self._retry_id == rec_id:
            return
        if self.writer and self._write_id == rec_id:
            return self._error("Düzeltmeler videoya yazılırken kayıt silinemez.")
        try:
            library.delete(rec_id)
        except (OSError, ValueError) as e:
            self._error(f"Kayıt silinemedi: {e}")
        self._retry_err.pop(rec_id, None)
        self.sum_page.hist.pop(rec_id, None)
        self._load_library()

    def _sync_retry(self):
        """Özet sayfasındaki "Yeniden dene": altyazı işi ya da başka bir deneme sürerken kapalı, kendi denemesi sürerken "hazırlanıyor"."""
        rid = (self.sum_page.rec or {}).get("id")
        if self.retrier:
            state, note = ("run", "") if self._retry_id == rid else ("block", "Başka bir özet hazırlanıyor.")
        elif self.asker:
            state, note = "block", "Soru yanıtlanırken yeniden denenemez."
        elif self.worker:
            state, note = "block", "Altyazı kuyruğu çalışırken yeniden denenemez."
        elif self.writer:
            state, note = "block", "Videoya yazılırken yeniden denenemez."
        else:
            state, note = "", ""
        self.sum_page.set_retry(state, note)
        self._sync_player()

    def _ask_block(self, rid: str | None) -> tuple[str, str]:
        """Soru kutusunun durumu ve nedeni; rid "" bütün videolara soru."""
        if self.asker:
            return ("run", "") if self._ask_id == rid else ("block", "Başka bir soru yanıtlanıyor.")
        if self.worker:
            return "block", "Altyazı kuyruğu çalışırken soru sorulamaz."
        if self.retrier:
            return "block", "Özet hazırlanırken soru sorulamaz."
        if self.session:
            return "block", "Canlı altyazı açıkken soru sorulamaz."
        return "", ""

    def _sync_ask(self):
        """Soru kutuları (özet sayfası ve Videolarım): kuyruk, özet denemesi, canlı mod ya da başka soru sürerken kapalı (neden gösterilir)."""
        state, note = self._ask_block((self.sum_page.rec or {}).get("id"))
        action, p = "", self._pull
        if self.cfg.provider == "ollama":
            if p and p.model == EMBED_MODEL:
                pct = "" if p.frac is None else f" %{int(p.frac * 100)}"
                action, note = "Durdur", note or f"Soru modeli indiriliyor…{pct}"
            elif self._embed_need and not p:
                action, note = "Soru modelini indir", note or self._embed_note
            else:
                note = note or self._embed_note
        self.sum_page.set_ask(state, note, action)
        # Videolarım: soru modeli gerekmez (sözcükle de seçilir); eksik olabilecek tek şey çeviri modeli
        state, note = self._ask_block("")
        if self.writer and not state:
            state, note = "block", "Videoya yazılırken soru sorulamaz."
        action = ""
        if self.cfg.provider == "ollama":
            if p and p.model == self.cfg.ollama_model:
                pct = "" if p.frac is None else f" %{int(p.frac * 100)}"
                action, note = "Durdur", note or f"Çeviri modeli indiriliyor…{pct}"
            elif self._setup == "no_model" and not p:
                action, note = "Modeli indir", note or f"{self.cfg.ollama_model} modeli yüklü değil."
        self.lib_page.set_ask(state, note, action)

    def _library_model(self):
        self._stop_pull() if self._pull else self._start_pull(self.cfg.ollama_model)

    def _start_ask(self, question: str):
        rid = (self.sum_page.rec or {}).get("id")
        if rid:
            self._ask(rid, question, lambda: self.sum_page.begin_ask(question))

    def _start_ask_all(self, question: str):
        if not self.writer:
            self._ask("", question, lambda: self.lib_page.begin_ask(question))

    def _ask(self, rid: str, question: str, begin):
        if not question or self.asker or self.worker or self.retrier or self.session or self._closing:
            return
        self._ask_id, self._ask_res = rid, None
        self.asker = w = AskWorker(rid, question, self.cfg)
        w.done.connect(lambda res: setattr(self, "_ask_res", ("ok", res)))
        w.failed.connect(lambda msg: setattr(self, "_ask_res", ("err", msg)))
        w.finished.connect(self._ask_finished)
        begin()
        w.start()
        self._sync_ask()
        self._sync_retry()

    def _ask_finished(self):
        """İş parçacığı bitti: yanıt (açık kayıt hâlâ aynıysa) sayfaya yazılır, bekleyen kuyruk sürer."""
        if self._closing or not self.asker:  # kapatma sorusu açık: sonuç "Hayır"da işlenir (geç gelen sinyal ikinci kez işlemez)
            return
        self.asker.wait()
        kind, val = self._ask_res or ("err", "Yanıt alınamadı.")
        rid, self.asker, self._ask_res = self._ask_id, None, None
        self._embed_note = ""
        self._embed_need = kind == "err" and self.cfg.provider == "ollama" and f"ollama pull {EMBED_MODEL}" in val
        if self._embed_need:  # terminal komutu yerine tek tık
            val = f"Uzun videolarda soru sormak için {EMBED_MODEL} modeli gerekiyor. Aşağıdan bir kez indirmen yeter."
        elif kind == "err":
            self._check_setup()
        if rid:
            self.sum_page.answered(rid, kind, val)
        else:
            self.lib_page.answered(kind, val)
        self._sync_ask()
        self._sync_retry()
        self._pump()

    def _start_retry(self, rec_id: str):
        if self.retrier or self.worker or self.asker or self.writer or self._closing:
            return
        self._retry_id, self._retry_res = rec_id, None
        self.retrier = w = InsightsWorker(rec_id, self.cfg)
        w.done.connect(lambda rec: setattr(self, "_retry_res", ("ok", rec)))
        w.failed.connect(lambda msg: setattr(self, "_retry_res", ("err", msg)))
        w.finished.connect(self._retry_finished)
        w.start()
        self._sync_retry()
        self._sync_ask()

    def _retry_finished(self):
        """İş parçacığı bitti: sonuç sayfaya/listeye yansır, bekleyen kuyruk sürer."""
        if self._closing:  # kapatma sorusu açık: sonuç "Hayır"da işlenir
            return
        self.retrier.wait()
        kind, val = self._retry_res or ("err", "Özet hazırlanamadı.")
        rid, self.retrier, self._retry_res = self._retry_id, None, None
        if kind == "ok":
            self._retry_err.pop(rid, None)
        else:
            self._retry_err[rid] = val
            self._check_setup()
        if self.sum_page.rec and self.sum_page.rec["id"] == rid and (r := clean(library.load(rid) or {})):
            self._load_summary(r)
        if self.stack.currentIndex() == PAGE_LIBRARY:
            self._load_library(self.lib_page.confirm)
        self._sync_retry()
        self._sync_ask()
        self._pump()

    # ---------- canlı ----------
    def _set_live_save(self, i: int):
        self.cfg = replace(self.cfg, live_save=i == 0)
        self._sync_save_note()
        self._fit()
        try:
            self.cfg.save()
        except OSError as e:
            self._error(f"Ayarlar kaydedilemedi: {e}")

    def _sync_save_note(self):
        on = self.cfg.live_save
        if self.session:
            text = "● Yazı kaydediliyor. Ses kaydedilmez." if on else "Bu oturum kaydedilmiyor."
        else:
            text = ("Durdurunca konuşulanların yazısı Videolarım'a eklenir. Ses saklanmaz." if on else
                    "Yazı saklanmaz: durdurunca hiçbir şey kalmaz.")
        self.save_note.setText(text)
        self.save_seg.setEnabled(not self.session)  # süren oturumun ayarı değişmez

    def _recover(self):
        """Çökmeden kalan canlı günlükleri arka planda kayda çevrilir: pencere beklemez."""
        self._recovered.connect(self._on_recovered)

        def work():
            try:
                ids = live.recover()
                if ids:
                    self._recovered.emit(ids)
            except Exception:  # kurtarılamayan günlük yerinde kalır; açılışı bozmasın (ya da pencere kapandı)
                pass

        threading.Thread(target=work, daemon=True).start()

    def _on_recovered(self, ids: list):
        if self._closing:
            return
        self._show_saved(ids[-1], "Yarım kalan canlı kayıt Videolarım'a eklendi")
        if self.stack.currentIndex() == PAGE_LIBRARY:
            self._load_library(self.lib_page.confirm)

    def _show_saved(self, rec_id: str, text: str):
        self._saved_id = rec_id
        self.saved_lbl.setText(text)
        self._sync_segment()

    def _summarize_saved(self):
        """Özet sayfasını açar ve var olan özet denemesini başlatır (pahalı iş yalnız bu tıkla)."""
        rid = self._saved_id
        self._open_rec(rid, PAGE_MAIN)
        if (self.sum_page.rec or {}).get("id") == rid and retryable(self.sum_page.rec):
            self._start_retry(rid)

    def _toggle_live(self):
        if self.session:  # durdur: bloklamadan; bitişi finished sinyali bildirir
            self.live_btn.setEnabled(False)
            self.live_btn.setText("Durduruluyor...")
            self.session.text.disconnect(self.overlay.show_text)
            self.session.stop()
            self.overlay.clear()
            self.live_status.setText("Durduruluyor...")
            return
        if self.asker:  # aynı model: soru bitene kadar canlı mod başlamaz
            self.live_status.setText("Soru yanıtlanırken canlı altyazı başlatılamaz.")
            return
        self.session = LiveSession(self.cfg)
        self.session.text.connect(self.overlay.show_text)
        self.session.status.connect(self.live_status.setText)
        self.session.error.connect(self._live_error)
        self.session.finished.connect(self._live_finished)
        self.session.start()
        self.live_btn.setText("Durdur")
        self._saved_id = ""
        self._sync_save_note()
        self._sync_segment()
        self._sync_ask()

    def _live_finished(self):
        session, self.session = self.session, None
        self.live_btn.setText("Başlat")
        self.live_btn.setEnabled(True)
        self.live_status.setText("Durduruldu.")
        self._sync_save_note()
        if session and (rid := session.save()):
            self._show_saved(rid, "Canlı kayıt Videolarım'a eklendi")
            if self.stack.currentIndex() == PAGE_LIBRARY:
                self._load_library(self.lib_page.confirm)
        self._sync_segment()
        self._sync_ask()

    def _live_error(self, msg: str):
        self._check_setup()
        self._error(f"Canlı altyazı durdu:\n{msg}")


    def closeEvent(self, e):
        if self.player_page and not self.player_page.confirm_discard():
            return e.ignore()
        if not self.gloss_page.confirm_discard():
            return e.ignore()
        if self.worker or self.expander or self.retrier or self.writer or self.q.next_waiting() or self._expand_q:
            self._closing = True  # soru açıkken yeni iş/inceleme başlamasın
            only_write = not (self.worker or self.expander or self.retrier or self.q.next_waiting() or self._expand_q)
            only_retry = not (self.worker or self.expander or self.q.next_waiting() or self._expand_q)
            if QMessageBox.question(
                self, "AltyazAI",
                "Düzeltmeler videoya yazılıyor. Yazma bitince program kapanır. Kapatılsın mı?" if only_write else
                "Özet hazırlanıyor. Kapatırsanız durdurulur; sonra yeniden deneyebilirsiniz. Kapatılsın mı?" if only_retry else
                "Yarım kalan iş var. Kapatırsanız durdurulur; aynı video yeniden eklenince kaldığı yerden sürer. Kapatılsın mı?",
            ) != QMessageBox.Yes:
                self._closing = False  # soru sırasında biten iş olduysa kuyruk kaldığı yerden sürer
                if self.expander and not self.expander.isRunning():
                    self._expand_finished()
                if self.retrier and not self.retrier.isRunning():
                    self._retry_finished()
                if self.writer and not self.writer.isRunning():
                    self._write_finished()
                if self.asker and not self.asker.isRunning():
                    self._ask_finished()
                self._pump()
                self._expand_next()
                return e.ignore()
        self._closing = True  # kuyruktaki geç olaylar yeni iş başlatmasın
        self._expand_q.clear()
        if p := self._pull:  # indirme işbirliğiyle durur; takılırsa daemon iş parçacığı programla birlikte biter
            self._pull = None
            p.cancel.set()
            p.thread.join(2)
        if self.player_page:
            self.player_page.release()
        if self.writer:  # ffmpeg videoyu yazıyor: asla sonlandırma, bitmesini bekle
            self.writer.blockSignals(True)
            self.hide()
            while self.writer.isRunning():
                self.writer.wait(50)
                QApplication.processEvents()
        for t in [t for t in (self.worker, self.expander, self.retrier, self.asker) if t]:  # liste soru sonrası yeniden alınır
            t.blockSignals(True)  # geç gelen sinyal yok edilmiş pencereye ulaşmasın
            if t is self.retrier:  # ffmpeg bölüm yazıyor olabilir: terminate büyük geçici dosya bırakır; pencere gizli, olaylar işlenerek beklenir
                self.hide()
                end = time.monotonic() + RETRY_CLOSE_WAIT
                while t.isRunning() and time.monotonic() < end:
                    t.wait(50)
                    QApplication.processEvents()
            if not t.wait(300 if t is self.asker else 2000):  # soru yalnız ağ bekler: uzun beklenmez
                t.terminate()
                t.wait(500)
        if self.session:
            self.session.stop()
            self.session.wait(2)
            self.session.save()
            self.session = None  # geç gelen finished ikinci kez kaydetmesin
        self.overlay.close()
        super().closeEvent(e)


def _hide_console() -> None:
    """Windows: kısayoldan açılınca beliren konsolu kapat; alt süreçler (ffmpeg, yt-dlp) de pencere açmasın."""
    import ctypes

    k32 = ctypes.windll.kernel32
    # Konsol yalnız bize aitse (kısayol/çift tık) bırak; terminalden çalıştırıldıysa dokunma.
    if k32.GetConsoleWindow() and k32.GetConsoleProcessList((ctypes.c_uint * 2)(), 2) <= 1:
        k32.FreeConsole()
    # ponytail: Popen'e genel CREATE_NO_WINDOW; tek başına exe (PyInstaller --windowed) gelince gereksizleşir
    orig = subprocess.Popen.__init__

    def init(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | 0x08000000
        orig(self, *a, **kw)

    subprocess.Popen.__init__ = init


def main() -> None:
    if "--check" in sys.argv:  # gizli: paketlenmiş sürümü pencere açmadan sına
        from .check import run
        return run()
    if sys.platform == "win32":
        _hide_console()
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AltyazAI")  # görev çubuğunda kendi simgesi
    app = QApplication.instance() or QApplication(sys.argv)
    theme.load_fonts()
    f = QFont("Inter")
    f.setPixelSize(14)
    app.setFont(f)
    win = MainWindow()
    win.show()
    app.exec()
