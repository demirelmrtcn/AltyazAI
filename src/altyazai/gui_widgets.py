"""GUI parçaları: segmentli denetim, ilerleme bloğu, kuyruk listesi."""
from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget,
)


class Segmented(QFrame):
    """Yuvarlak köşeli segmentli denetim. small=False: ana ekran (40 px düğme), True: ayarlar (36 px, esnek genişlik)."""

    changed = Signal(int)

    def __init__(self, labels: list[str], small: bool = False):
        super().__init__()
        self.setObjectName("segS" if small else "seg")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self._shadow = False
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, text in enumerate(labels):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(36 if small else 40)
            if not small:  # seçili yazı 600 ağırlıkta: genişliği ona göre ayır (yoksa kırpılır)
                bold = QFont("Inter")
                bold.setPixelSize(14)
                bold.setWeight(QFont.DemiBold)
                b.setMinimumWidth(QFontMetrics(bold).horizontalAdvance(text) + 40)
            else:
                b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            fx = QGraphicsDropShadowEffect(b, blurRadius=2, xOffset=0, yOffset=1)  # 0 1px 2px rgba(0,0,0,.08), yalnız açık tema
            fx.setColor(QColor(0, 0, 0, 20))
            fx.setEnabled(False)
            b.setGraphicsEffect(fx)
            b.toggled.connect(self._sync_shadow)
            self.group.addButton(b, i)
            lay.addWidget(b, 1 if small else 0)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self.changed)

    def set_shadow(self, on: bool) -> None:
        self._shadow = on
        self._sync_shadow()

    def _sync_shadow(self) -> None:
        for b in self.group.buttons():
            b.graphicsEffect().setEnabled(self._shadow and b.isChecked())

    def index(self) -> int:
        return self.group.checkedId()

    def set_index(self, i: int) -> None:
        self.group.button(i).setChecked(True)


class FocusRing(QObject):
    """Giriş alanı odaktayken ya da kartın üstüne dosya sürüklenirken kartın kenarlığını vurgular (stylesheet [focused] özelliği)."""

    def __init__(self, field: QWidget, card: QWidget):
        super().__init__(card)
        self.card = card
        self._focus = self._drag = False
        field.installEventFilter(self)

    def set_drag(self, on: bool) -> None:
        self._drag = on
        self._apply()

    def _apply(self) -> None:
        self.card.setProperty("focused", self._focus or self._drag)
        self.card.style().unpolish(self.card)
        self.card.style().polish(self.card)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._focus = ev.type() == QEvent.FocusIn
            self._apply()
        return False


class ShineBar(QWidget):
    """10 px ince çubuk; Progress2'deki gibi dolu kısımda 1.6 s'lik dönen parlama (genişlik %40, -100% -> 250%, ease-in-out)."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(10)
        self._v = 0
        self._track, self._fill, self._alpha = QColor("#e2e5ea"), QColor("#0d9488"), 115
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self.update)

    def set_style(self, track: str, fill: str, alpha: int) -> None:
        self._track, self._fill, self._alpha = QColor(track), QColor(fill), alpha
        self.update()

    def value(self) -> int:
        return self._v

    def setValue(self, v: int) -> None:
        self._v = v
        self.update()

    def run(self, on: bool) -> None:
        if on and not self._timer.isActive():
            self._clock.start()
            self._timer.start()
        elif not on:
            self._timer.stop()
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(0, 0, w, h), 5, 5)
        fw = w * self._v / 100
        if fw <= 0:
            return
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, fw, h), 5, 5)
        p.setClipPath(clip)
        p.fillRect(QRectF(0, 0, fw, h), self._fill)
        if self._timer.isActive():
            t = (self._clock.elapsed() % 1600) / 1600
            e = t * t * (3 - 2 * t)  # smoothstep ~ cubic-bezier(.42,0,.58,1)
            sw = fw * 0.4
            x = -sw + e * 3.5 * sw  # translateX(-100% -> 250%) kendi genişliğine göre
            g = QLinearGradient(QPointF(x, 0), QPointF(x + sw, 0))
            g.setColorAt(0, QColor(255, 255, 255, 0))
            g.setColorAt(0.5, QColor(255, 255, 255, self._alpha))
            g.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(x, 0, sw, h), g)


class ProgressBlock(QWidget):
    """Progress2 tasarımı: ADIM n / 4, başlık, yüzde, ince çubuk, sol ayrıntı, sağ kalan süre."""

    link_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.step = QLabel(objectName="stepLbl")
        f = self.step.font()
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.72)  # .06em x 12 px
        self.step.setFont(f)
        self.title = QLabel(objectName="stepTitle", textFormat=Qt.PlainText)
        self.pct = QLabel(objectName="pct", textFormat=Qt.RichText)
        self.bar = ShineBar()
        self.detail = QLabel(objectName="detail", textFormat=Qt.PlainText)
        self.detail.setMinimumWidth(0)
        self.right = QLabel(objectName="detail", textFormat=Qt.RichText)
        self.right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.right.linkActivated.connect(lambda _: self.link_clicked.emit())
        self.muted, self.link = "#4b5563", "#0f766e"

        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(self.step)
        left.addWidget(self.title)
        top = QHBoxLayout()
        top.addLayout(left, 1)
        top.addWidget(self.pct, 0, Qt.AlignBottom)
        bottom = QHBoxLayout()
        bottom.addWidget(self.detail, 1)
        bottom.addWidget(self.right)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        lay.addLayout(top)
        lay.addWidget(self.bar)
        lay.addLayout(bottom)

    def set_colors(self, t: dict) -> None:
        self.muted, self.link = t["muted"], t["link"]
        self.bar.set_style(t["track"], t["bar"], t["shine"])
        self._set_pct(self.bar.value())
        if self.right.text().startswith("<a"):
            self.right.setText(self._open_link())

    def _open_link(self) -> str:
        return f'<a href="open" style="color:{self.link}"><span style="color:{self.link}">Klasörü aç</span></a>'

    def _set_pct(self, p: int) -> None:
        self.pct.setText(f'{p}<span style="font-size:16px; color:{self.muted}; font-family:Inter; font-weight:400">%</span>')

    def update_state(self, step: int, title: str, pct: int, detail: str, remaining: str) -> None:
        self.bar.run(True)
        self.step.setText(f"ADIM {step} / 4")
        self.title.setText(title)
        self.bar.setValue(pct)
        self._set_pct(pct)
        self.detail.setText(detail)
        self.right.setText(remaining)

    def show_done(self, detail: str, title: str = "Altyazı eklendi") -> None:
        self.bar.run(False)
        self.step.setText("TAMAMLANDI")
        self.title.setText(title)
        self.bar.setValue(100)
        self._set_pct(100)
        self.detail.setText(detail)
        self.right.setText(self._open_link())

    def stop(self) -> None:
        self.bar.run(False)


STATES = {"wait": "Bekliyor", "run": "İşleniyor", "done": "Bitti", "fail": "Başarısız"}


class ElidedLabel(QLabel):
    """Tek satır, düz metin; sığmayan metin "…" ile kısalır, tam metin tooltip'te. (Dış kaynaklı metin: RichText yok.)"""

    def __init__(self, name: str):
        super().__init__(objectName=name, textFormat=Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = ""

    def set_full(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def full(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, self.width()))


class QueueList(QScrollArea):
    """Sade kaydırılabilir iş listesi: başlık + durum; bekleyende "Kaldır", başarısızda "Yeniden dene"."""

    remove = Signal(object)
    retry = Signal(object)
    ROW_H, GAP, MAX_ROWS = 48, 6, 3

    def __init__(self):
        super().__init__(objectName="queue")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget(objectName="queueBody")
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(self.GAP)
        self.setWidget(body)
        self._pending = None  # (kaydırma konumu, işlenen satır indeksi): zamanlayıcı bunu uygular
        self._scrolled_to = None  # en son kendisine kaydırılan işlenen iş

    def set_jobs(self, jobs: list) -> None:
        """Satırları yeniden kurar; kaydırma konumu korunur, yeni işlenen satır görünür alana alınır."""
        v = self._pending[0] if self._pending else self.verticalScrollBar().value()  # bekleyen yenileme varsa konum onunkidir
        self._pending = (v, next((i for i, j in enumerate(jobs) if j.state == "run"), None))
        self._run_job = next((j for j in jobs if j.state == "run"), None)
        self._multi = len(jobs) > 1
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for j in jobs:
            self._lay.addWidget(self._row(j))
        self._lay.addStretch()
        n = min(len(jobs), self.MAX_ROWS)
        self.setFixedHeight(max(n, 1) * self.ROW_H + max(n - 1, 0) * self.GAP)
        QTimer.singleShot(0, self._restore)

    def _restore(self) -> None:
        """Satır konumları sabit olduğu için hesapla: (yerleşim henüz oturmadan da doğru çalışır)."""
        if not self._pending:
            return
        v, idx = self._pending
        self._pending = None
        step, h, sb = self.ROW_H + self.GAP, self.viewport().height(), self.verticalScrollBar()
        sb.setRange(0, max(0, (self._lay.count() - 1) * step - self.GAP - h))  # son öğe germe
        if idx is not None and self._run_job is not self._scrolled_to:
            self._scrolled_to = self._run_job
            y = idx * step
            v = y if y < v else y + self.ROW_H - h if y + self.ROW_H > v + h else v
        sb.setValue(v)

    def _row(self, job) -> QFrame:
        row = QFrame(objectName="queueRow")
        row.setFixedHeight(self.ROW_H)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(0)
        title = ElidedLabel("rowTitle")
        title.set_full(job.title)
        col.addWidget(title)
        if job.state == "fail" and self._multi:  # tek işte tam metin ana ekranda; satırda tekrar yok
            err = ElidedLabel("rowErr")
            err.set_full(job.error)
            col.addWidget(err)
        state = QLabel(STATES[job.state], objectName="rowState", textFormat=Qt.PlainText)
        state.setProperty("state", job.state)
        lay.addLayout(col, 1)
        lay.addWidget(state)
        acts = {"wait": [("Kaldır", self.remove)], "fail": [("Yeniden dene", self.retry), ("Kaldır", self.remove)]}
        for label, sig in acts.get(job.state, []):
            b = QPushButton(label, objectName="rowBtn")
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setAccessibleName(f"{label}: {job.title}")
            if job.state == "fail":
                b.setToolTip(job.error)
            b.clicked.connect(lambda _=False, sig=sig: sig.emit(job))
            lay.addWidget(b)
        return row
