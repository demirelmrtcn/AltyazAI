"""Kurulum kartı (Ollama / model eksikse ana ekranda) ve kişisel sözlük sayfası."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from . import config
from .gui_widgets import ShineBar

DEFAULT_MODEL, DEFAULT_SIZE = "gemma4:e4b", "yaklaşık 9,5 GB"
EMBED_MODEL = "embeddinggemma"  # ask.py uzun videolarda bunu kullanır


def _button(text: str, name: str, slot) -> QPushButton:
    b = QPushButton(text, objectName=name)
    b.setFixedHeight(36 if name == "pick" else 44)
    b.setCursor(Qt.PointingHandCursor)
    b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    b.clicked.connect(slot)
    return b


class SetupCard(QFrame):
    """Sakin uyarı kartı: model yok (İndir), indiriliyor (çubuk, Durdur) ya da Ollama yok."""

    download = Signal()
    stop = Signal()
    open_site = Signal()
    recheck = Signal()

    def __init__(self):
        super().__init__(objectName="card")
        self.title = QLabel(objectName="cardTitle", wordWrap=True, textFormat=Qt.PlainText)
        self.note = QLabel(objectName="meta", wordWrap=True, textFormat=Qt.PlainText)
        policy = self.title.sizePolicy()  # sizePolicy kopyası satır kaydırmanın yükseklik hesabını korur
        policy.setHorizontalPolicy(QSizePolicy.Expanding)
        self.title.setSizePolicy(policy)  # boş yer yazıya gitsin, düğmelerin arasına değil
        self.bar = ShineBar()
        self.status = QLabel(objectName="detail", textFormat=Qt.PlainText)
        self.status.setMinimumWidth(0)
        self.pct = QLabel(objectName="detail")
        self.get_btn = _button("İndir", "pick", self.download)
        self.stop_btn = _button("Durdur", "pick", self.stop)
        self.check_btn = _button("Yeniden denetle", "pick", self.recheck)
        self.site_btn = _button("Ollama'yı indir", "pick", self.open_site)

        line = QHBoxLayout()
        line.addWidget(self.status, 1)
        line.addWidget(self.pct)
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(self.title)
        col.addWidget(self.note)
        col.addWidget(self.bar)
        col.addLayout(line)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 12, 12, 12)
        lay.setSpacing(8)
        lay.addLayout(col, 1)
        for b in (self.get_btn, self.stop_btn, self.check_btn, self.site_btn):
            lay.addWidget(b)
        self.hide()

    def set_colors(self, t: dict) -> None:
        self.bar.set_style(t["track"], t["bar"], t["shine"])

    def _show(self, title: str, note: str, buttons: tuple, pulling: bool = False) -> None:
        self.title.setText(title)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        for w in (self.bar, self.status, self.pct):
            w.setVisible(pulling)
        for b in (self.get_btn, self.stop_btn, self.check_btn, self.site_btn):
            b.setVisible(b in buttons)
        self.bar.run(pulling)
        self.show()

    def show_missing(self, model: str, note: str = "") -> None:
        name = f"{model}, {DEFAULT_SIZE}" if model == DEFAULT_MODEL else model
        self._show(f"Çeviri modeli kurulu değil ({name})", note, (self.get_btn,))

    def show_no_server(self, checking: bool = False) -> None:
        self.check_btn.setEnabled(not checking)
        self.check_btn.setText("Denetleniyor…" if checking else "Yeniden denetle")
        self._show("Ollama çalışmıyor ya da kurulu değil", "", (self.check_btn, self.site_btn))

    def show_pull(self, model: str, status: str, frac: float | None, note: str, stopping: bool) -> None:
        kind = "Soru modeli" if model == EMBED_MODEL else "Çeviri modeli"
        self.stop_btn.setEnabled(not stopping)
        self._show(f"{kind} indiriliyor ({model})", note, (self.stop_btn,), pulling=True)
        pct = None if frac is None else max(0, min(100, int(frac * 100)))
        self.bar.setValue(pct or 0)
        self.pct.setText("" if pct is None else f"%{pct}")
        self.status.setText("Durduruluyor…" if stopping else status)


class GlossaryPage(QWidget):
    """Kişisel sözlük düzenleyici; kaydedilmemiş yazı sorulmadan silinmez."""

    done = Signal()  # Kaydet / Vazgeç / geri: ayarlara dön

    def __init__(self):
        super().__init__()
        self._saved = ""
        self.back_btn = QPushButton(objectName="iconBtn", toolTip="Geri")
        self.back_btn.setFixedSize(44, 44)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(self.done)
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 8)
        head.setSpacing(8)
        head.addWidget(self.back_btn)
        head.addWidget(QLabel("Sözlük", objectName="h1s"))
        head.addStretch()

        help_text = QLabel("Her satıra bir terim yaz. Yalnız terim yazarsan İngilizce kalır (prompt). "
                           "“workshop = atölye” yazarsan hep öyle çevrilir. # ile başlayan satır nottur.", wordWrap=True)
        scope = QLabel("Değişiklik bundan sonra işlenen videolarda geçerli olur.", objectName="meta", wordWrap=True)
        self.edit = QPlainTextEdit(objectName="glossEdit")
        self.edit.setTabChangesFocus(True)
        self.edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.edit.setAccessibleName("Kişisel sözlük")
        self.edit.setPlaceholderText("# örnek\nprompt\nworkshop = atölye")
        self.error = QLabel(objectName="errorText", wordWrap=True, textFormat=Qt.PlainText)
        self.error.hide()
        body = QVBoxLayout()
        body.setContentsMargins(40, 8, 40, 0)
        body.setSpacing(8)
        body.addWidget(help_text)
        body.addWidget(scope)
        body.addSpacing(4)
        body.addWidget(self.edit, 1)
        body.addWidget(self.error)

        cancel = _button("Vazgeç", "ghost", self.done)
        self.save_btn = _button("Kaydet", "primary", self._save)
        self.save_btn.setProperty("wide", True)
        foot = QHBoxLayout()
        foot.setContentsMargins(40, 16, 40, 24)
        foot.setSpacing(8)
        foot.addStretch()
        foot.addWidget(cancel)
        foot.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addLayout(body, 1)
        lay.addLayout(foot)

    def _fail(self, msg: str) -> None:
        self.error.setText(msg)
        self.error.show()

    def load(self) -> None:
        self.error.hide()
        ok = True
        try:
            text = config.read_user_glossary()
        except (OSError, UnicodeError) as e:  # okunamayan dosyanın üstüne boş metin yazılmasın
            text, ok = "", False
            self._fail(f"Sözlük okunamadı: {e}")
        self.edit.setPlainText(text)
        self._saved = self.edit.toPlainText()  # Qt satır sonlarını düzler: karşılaştırma aynı biçimde
        self.edit.setReadOnly(not ok)
        self.save_btn.setEnabled(ok)

    def dirty(self) -> bool:
        return self.edit.toPlainText() != self._saved

    def confirm_discard(self) -> bool:
        """Kaydedilmemiş yazı varsa sorar; True: devam edilebilir."""
        if self.dirty():
            if QMessageBox.question(self, "AltyazAI", "Sözlük kaydedilmedi. Yazdıkların silinsin mi?") != QMessageBox.Yes:
                return False
            self.edit.setPlainText(self._saved)
        return True

    def _save(self) -> None:
        text = self.edit.toPlainText()
        try:
            config.write_user_glossary(text)
        except OSError as e:
            return self._fail(f"Sözlük kaydedilemedi: {e}")
        self._saved = text
        self.done.emit()
