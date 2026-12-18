"""Ana pencere: tek pencere, ana ekran (indir / canlı altyazı) ve ayarlar ekranı."""
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSize, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLayout,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .config import Config
from .gui_widgets import FocusRing, ProgressBlock, Segmented
from .live import LiveSession
from .overlay import Overlay

MAIN_SIZE, SETTINGS_SIZE = (720, 480), (720, 600)
STEP_TITLES = ("Video indiriliyor", "Yazıya dökülüyor", "Türkçeye çevriliyor", "Altyazı gömülüyor")


def open_folder(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path])


def step_of(frac: float) -> int:
    """pipeline.py ilerleme kesri -> 1..4: indirme <0.2, yazıya dökme <0.5, çeviri (+kısaltma) <0.95, gömme."""
    return 1 if frac < 0.2 else 2 if frac < 0.5 else 3 if frac < 0.95 else 4


def fmt_remaining(elapsed: float, pct: int) -> str:
    if pct <= 3:
        return ""
    s = round(elapsed * (100 - pct) / pct)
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
            self.failed.emit(str(e))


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
    col.setSpacing(14)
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
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AltyazAI")
        self.setWindowIcon(theme.app_icon())
        self.cfg = Config.load()
        self.session: LiveSession | None = None
        self.overlay = Overlay()
        self.worker: DownloadWorker | None = None
        self._link = "#0f766e"
        self._prog_on = False  # ilerleme / bitti bloğu görünür mü
        self._t0 = 0.0
        self._last_frac = 0.0
        self.stack = QStackedWidget()
        self.stack.addWidget(self._main_page())
        self.stack.addWidget(self._settings_page())
        root = QWidget(objectName="root")
        root.setFocusPolicy(Qt.ClickFocus)
        QVBoxLayout(root).setContentsMargins(0, 0, 0, 0)
        root.layout().addWidget(self.stack)
        self.setCentralWidget(root)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.cfg.theme == "system" and self._apply_theme())
        self._apply_theme()
        self._show_page(0)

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
        self.back_btn.setIcon(theme.icon("chevron-left", t["muted"]))
        self.link_icon.setPixmap(theme.icon("link", t["icon_link"], 18).pixmap(18, 18))
        r, g, b, a = t["shadow"]
        self.shadow.setColor(QColor(r, g, b, a))
        self.prog.set_colors(t)
        for sg in (self.seg, self.provider, self.theme_seg):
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
        self.theme_btn = self._icon_btn("", self._toggle_theme)
        self.gear_btn = self._icon_btn("Ayarlar", lambda: self._show_page(1))
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 18)
        head.setSpacing(4)
        head.addWidget(self.brand)
        head.addStretch()
        head.addWidget(self.theme_btn)
        head.addWidget(self.gear_btn)

        self.seg = Segmented(["Videoyu indir", "Canlı altyazı"])
        self.seg.changed.connect(lambda _: self._sync_segment())
        self.h1 = QLabel(objectName="h1", alignment=Qt.AlignCenter)

        # indirme kartı
        self.link_icon = QLabel()
        self.url = QLineEdit(objectName="urlInput", placeholderText="Bağlantıyı yapıştır")
        self.url.setFixedHeight(44)
        self.url.setAccessibleName("Video bağlantısı")
        self.url.returnPressed.connect(self._start_download)
        self.dl_btn = QPushButton("İndir", objectName="primary")
        self.dl_btn.setFixedHeight(44)
        self.dl_btn.setCursor(Qt.PointingHandCursor)
        self.dl_btn.clicked.connect(self._start_download)
        self.card_dl = self._card(self.link_icon, self.url, self.dl_btn)
        FocusRing(self.url, self.card_dl)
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

        self.meta = QLabel(objectName="meta", alignment=Qt.AlignCenter, textFormat=Qt.RichText)
        self.meta.setWordWrap(True)
        self.meta.linkActivated.connect(lambda _: self._pick_dir())
        self.prog = ProgressBlock()
        self.prog.link_clicked.connect(lambda: open_folder(self.cfg.out_dir))
        self._refresh_meta()

        col = QVBoxLayout()
        col.setSpacing(22)
        col.addWidget(self.seg, 0, Qt.AlignHCenter)
        col.addWidget(self.h1)
        col.addWidget(self.card_dl)
        col.addWidget(self.card_live)
        col.addWidget(self.meta)
        col.addWidget(self.prog)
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
        self.meta.setText(text)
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
        self.meta.setVisible(dl and not self._prog_on)
        self.prog.setVisible(dl and self._prog_on)

    def _show_page(self, i: int):
        self.stack.setCurrentIndex(i)
        w, h = SETTINGS_SIZE if i else MAIN_SIZE
        self.setMinimumSize(w, h)
        self.resize(w, h)
        if i == 0:
            self._sync_segment()
            self.url.setFocus()
        else:
            self._load_settings()
            self.centralWidget().setFocus()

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

        left = _column(QLabel("Çeviri", objectName="h2"), self.provider, _field("Ollama modeli", self.ollama_model),
                       _field("Claude modeli", self.claude_model), _field("API anahtarı", self.api_key),
                       10, QLabel("Görünüm", objectName="h2"), self.theme_seg)
        right = _column(QLabel("Ses ve kayıt", objectName="h2"), _field("Whisper modeli", self.whisper),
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
        foot.setContentsMargins(40, 16, 40, 24)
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
        )
        try:
            self.cfg.save()
        except OSError as e:
            return self._error(f"Ayarlar kaydedilemedi: {e}")
        self._apply_theme()
        self._refresh_meta()
        self._show_page(0)

    def _error(self, msg: str):
        QMessageBox.critical(self, "AltyazAI", msg)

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

    # ---------- indirme ----------
    def _start_download(self):
        if self.worker and self.worker.isRunning():
            return
        url = self.url.text().strip()
        if not url:
            return self._error("Lütfen bir video bağlantısı girin.")
        self.dl_btn.setEnabled(False)
        self.url.setEnabled(False)
        self._t0 = time.monotonic()
        self._prog_on = True
        self._last_frac = 0.0
        self.prog.update_state(1, STEP_TITLES[0], 0, "", "")
        self._sync_segment()
        self.worker = DownloadWorker(url, self.cfg)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(self._download_done)
        self.worker.failed.connect(self._download_failed)
        self.worker.start()

    def _progress(self, stage: str, frac: float):
        if frac < self._last_frac:  # geri gitme: yalnız ayrıntı metni güncellenir
            self.prog.detail.setText(stage)
            return
        self._last_frac = frac
        pct = int(frac * 100)
        step = step_of(frac)
        self.prog.update_state(step, STEP_TITLES[step - 1], pct, stage, fmt_remaining(time.monotonic() - self._t0, pct))

    def _end_download(self):
        self.dl_btn.setEnabled(True)
        self.url.setEnabled(True)

    def _download_done(self, path: str):
        self._end_download()
        self.prog.show_done(path)

    def _download_failed(self, msg: str):
        self._end_download()
        self.prog.stop()
        self._prog_on = False
        self._set_meta(f"İşlem başarısız oldu: {msg}", error=True)
        self._sync_segment()

    # ---------- canlı ----------
    def _toggle_live(self):
        if self.session:  # durdur: bloklamadan; bitişi finished sinyali bildirir
            self.live_btn.setEnabled(False)
            self.live_btn.setText("Durduruluyor...")
            self.session.text.disconnect(self.overlay.show_text)
            self.session.stop()
            self.overlay.clear()
            self.live_status.setText("Durduruluyor...")
            return
        self.session = LiveSession(self.cfg)
        self.session.text.connect(self.overlay.show_text)
        self.session.status.connect(self.live_status.setText)
        self.session.error.connect(self._live_error)
        self.session.finished.connect(self._live_finished)
        self.session.start()
        self.live_btn.setText("Durdur")

    def _live_finished(self):
        self.session = None
        self.live_btn.setText("Başlat")
        self.live_btn.setEnabled(True)
        self.live_status.setText("Durduruldu.")

    def _live_error(self, msg: str):
        self._error(f"Canlı altyazı durdu:\n{msg}")


    def closeEvent(self, e):
        worker = getattr(self, "worker", None)
        if worker and worker.isRunning():
            if QMessageBox.question(self, "AltyazAI", "İndirme sürüyor. Kapatırsanız iptal edilir. Kapatılsın mı?") != QMessageBox.Yes:
                return e.ignore()
            if not worker.wait(2000):
                worker.terminate()
                worker.wait(500)
        if self.session:
            self.session.stop()
            self.session.wait(2)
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
