"""Ana pencere: video indir, canlı altyazı, ayarlar."""
import os
import subprocess
import sys
from dataclasses import replace

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from .config import Config
from .live import LiveSession
from .overlay import Overlay


def open_folder(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path])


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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AltyazAI")
        self.resize(560, 360)
        self.cfg = Config.load()
        self.session: LiveSession | None = None
        self.overlay = Overlay()
        tabs = QTabWidget()
        tabs.addTab(self._download_tab(), "Videoyu İndir")
        tabs.addTab(self._live_tab(), "Canlı Altyazı")
        tabs.addTab(self._settings_tab(), "Ayarlar")
        self.setCentralWidget(tabs)

    def _download_tab(self) -> QWidget:
        w = QWidget()
        self.url = QLineEdit(placeholderText="Video bağlantısı (YouTube vb.)")
        self.out = QLineEdit(self.cfg.out_dir)
        browse = QPushButton("Seç...")
        browse.clicked.connect(self._pick_dir)
        self.dl_btn = QPushButton("Başlat")
        self.dl_btn.clicked.connect(self._start_download)
        self.bar = QProgressBar()
        self.step = QLabel("")
        self.open_btn = QPushButton("Klasörü aç")
        self.open_btn.hide()
        self.open_btn.clicked.connect(lambda: open_folder(self.out.text()))
        row = QHBoxLayout()
        row.addWidget(self.out)
        row.addWidget(browse)
        lay = QVBoxLayout(w)
        for x in (QLabel("Bağlantı"), self.url, QLabel("Çıktı klasörü")):
            lay.addWidget(x)
        lay.addLayout(row)
        for x in (self.dl_btn, self.bar, self.step, self.open_btn):
            lay.addWidget(x)
        lay.addStretch()
        return w

    def _live_tab(self) -> QWidget:
        w = QWidget()
        self.live_btn = QPushButton("Başlat")
        self.live_btn.clicked.connect(self._toggle_live)
        self.live_status = QLabel("Ekranda oynayan videonun sesi dinlenir ve altyazı ekranın altında gösterilir.")
        self.live_status.setWordWrap(True)
        lay = QVBoxLayout(w)
        lay.addWidget(self.live_btn)
        lay.addWidget(self.live_status)
        lay.addStretch()
        return w

    def _settings_tab(self) -> QWidget:
        w = QWidget()
        self.provider = QComboBox()
        self.provider.addItem("Yerel (Ollama)", "ollama")
        self.provider.addItem("Claude API", "anthropic")
        self.provider.setCurrentIndex(0 if self.cfg.provider == "ollama" else 1)
        self.ollama_model = QLineEdit(self.cfg.ollama_model)
        self.claude_model = QLineEdit(self.cfg.anthropic_model)
        self.api_key = QLineEdit(self.cfg.anthropic_api_key, echoMode=QLineEdit.Password,
                                 placeholderText="Boşsa ANTHROPIC_API_KEY ortam değişkeni kullanılır")
        self.whisper = QLineEdit(self.cfg.whisper_model)
        self.cookies = QComboBox()
        self.cookies.addItem("Yok", "")
        for b in ("chrome", "edge", "firefox", "safari", "brave"):
            self.cookies.addItem(b, b)
        self.cookies.setCurrentIndex(max(self.cookies.findData(self.cfg.cookies_browser), 0))
        self.cookie_file = QLineEdit(self.cfg.cookies_file, placeholderText="cookies.txt (Chrome/Edge/Opera için önerilen)")
        pick = QPushButton("Seç...")
        pick.clicked.connect(lambda: self.cookie_file.setText(
            QFileDialog.getOpenFileName(self, "Çerez dosyası", "", "Çerez dosyası (*.txt)")[0] or self.cookie_file.text()))
        cookie_row = QHBoxLayout()
        cookie_row.addWidget(self.cookie_file)
        cookie_row.addWidget(pick)
        save = QPushButton("Kaydet")
        save.clicked.connect(self._save)
        form = QFormLayout(w)
        form.addRow("Çeviri sağlayıcı", self.provider)
        form.addRow("Ollama modeli", self.ollama_model)
        form.addRow("Claude modeli", self.claude_model)
        form.addRow("API anahtarı", self.api_key)
        form.addRow("Whisper modeli", self.whisper)
        form.addRow("Tarayıcı çerezleri", self.cookies)
        form.addRow("Çerez dosyası", cookie_row)
        form.addRow(save)
        return w

    def _save(self):
        self.cfg = replace(
            self.cfg, provider=self.provider.currentData(), ollama_model=self.ollama_model.text().strip(),
            anthropic_model=self.claude_model.text().strip(), anthropic_api_key=self.api_key.text().strip(),
            whisper_model=self.whisper.text().strip(), cookies_browser=self.cookies.currentData(),
            cookies_file=self.cookie_file.text().strip(), out_dir=self.out.text().strip(),
        )
        try:
            self.cfg.save()
        except OSError as e:
            return self._error(f"Ayarlar kaydedilemedi: {e}")
        QMessageBox.information(self, "AltyazAI", "Ayarlar kaydedildi.")

    def _error(self, msg: str):
        QMessageBox.critical(self, "AltyazAI", msg)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Çıktı klasörü", self.out.text())
        if d:
            self.out.setText(d)

    def _start_download(self):
        url = self.url.text().strip()
        if not url:
            return self._error("Lütfen bir video bağlantısı girin.")
        self.cfg = replace(self.cfg, out_dir=self.out.text().strip())
        self.dl_btn.setEnabled(False)
        self.open_btn.hide()
        self.bar.setValue(0)
        self.worker = DownloadWorker(url, self.cfg)
        self.worker.progress.connect(lambda s, f: (self.step.setText(s), self.bar.setValue(int(f * 100))))
        self.worker.done.connect(self._download_done)
        self.worker.failed.connect(self._download_failed)
        self.worker.start()

    def _download_done(self, path: str):
        self.dl_btn.setEnabled(True)
        self.bar.setValue(100)
        self.step.setText(f"Tamamlandı: {path}")
        self.open_btn.show()

    def _download_failed(self, msg: str):
        self.dl_btn.setEnabled(True)
        self.step.setText("")
        self._error(f"İşlem başarısız oldu:\n{msg}")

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
    if sys.platform == "win32":
        _hide_console()
    app = QApplication.instance() or QApplication(sys.argv)
    win = MainWindow()
    win.show()
    app.exec()
