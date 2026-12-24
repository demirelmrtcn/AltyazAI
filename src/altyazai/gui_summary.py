"""Özet ve Videolarım ekranları: zaman çizgisi, bölüm listesi, ayrıntı bölmesi, kayıt listesi (Taslak B).
Kayıtlar dış veridir (elle düzenlenmiş ya da eski sürümden olabilir): clean() eksik/bozuk alanı güvenli varsayılana çevirir; metinler düz metindir."""
import html
import math
import re
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QStyle, QStyledItemDelegate, QToolTip, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .gui_widgets import ElidedLabel, tip

MONTHS = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
SIDE = 264  # sol bölme en az genişliği (sayfanın ~%38'i, en çok 420)
STATUSES = ("ok", "failed", "skipped")
MEDIA_EXTS = frozenset(
    "mp4 mkv webm mov avi m4v ts m2ts mts flv wmv mpg mpeg 3gp ogv mp3 wav m4a aac flac ogg opus wma".split())
OFF_REASON = "Özet ayarı kapalı"  # pipeline._insights'ın ayar kapalıyken yazdığı neden
PENDING_REASON = "Özet henüz çıkarılmadı"  # live._write_record'un yeni canlı kayda yazdığı neden


# ---------------------------------------------------------------- veri
def _num(x, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _txt(x) -> str:
    return " ".join(x.split()) if isinstance(x, str) else ""


def _list(x) -> list:
    return x if isinstance(x, list) else []


def clean(r: dict) -> dict | None:
    """Kaydı ekranın beklediği tiplere çevirir; kimliği yoksa/geçersizse None (üzerinde işlem yapılamaz)."""
    rid = r.get("id") if isinstance(r, dict) else None
    if not isinstance(rid, str) or not re.fullmatch(r"[\w-]+", rid):
        return None
    chs = []
    for c in _list(r.get("chapters")):
        if not isinstance(c, dict) or _num(c.get("start"), -1) < 0:
            continue
        a = _num(c.get("start"))
        pts = [{"t": max(_num(p.get("t")), 0.0), "text": _txt(p.get("text"))} for p in _list(c.get("points"))
               if isinstance(p, dict) and _txt(p.get("text"))]
        chs.append({"start": a, "end": max(_num(c.get("end")), a), "title": _txt(c.get("title")) or f"Bölüm {len(chs) + 1}", "points": pts})
    chs.sort(key=lambda c: c["start"])
    summary = _txt(r.get("summary"))
    status = r.get("status") if r.get("status") in STATUSES else ("ok" if summary or chs else "skipped")
    if status == "ok" and not summary and not chs:
        status = "skipped"
    live = r.get("source") == "live" or r.get("live") is True  # canlı kayıt: video yok, yazı var (temizlenmiş kayıt yeniden temizlenebilir)
    if live and status == "failed" and _txt(r.get("reason")) == PENDING_REASON:
        status = "skipped"  # henüz denenmedi: hata gibi görünmesin
    return {"id": rid, "live": live, "segments": r.get("segments") if live else None, "title": _txt(r.get("title")) or "Adsız video", "path": r["path"] if isinstance(r.get("path"), str) else "",
            "created": r["created"] if isinstance(r.get("created"), str) else "", "status": status, "reason": _txt(r.get("reason")),
            "duration": max(_num(r.get("duration")), chs[-1]["end"] if chs else 0.0), "summary": summary, "chapters": chs}


def fmt(s) -> str:
    s = max(int(_num(s)), 0)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def dur_text(s) -> str:
    s = max(int(round(_num(s))), 0)
    if s < 60:
        return f"{s} sn"
    if s < 3600:
        m, sec = divmod(s, 60)
        return f"{m} dk {sec} sn" if s < 600 and sec else f"{m} dk"
    h, m = divmod(s // 60, 60)
    return f"{h} sa {m} dk" if m else f"{h} sa"


def date_text(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def retryable(r: dict) -> bool:
    """Özeti şimdi (yeniden) çıkarılabilir: başarısız, ayar kapalıyken atlanmış ya da henüz özetlenmemiş canlı kayıt. Kısa video ve şarkıda yok."""
    return r["status"] == "failed" or (r["status"] == "skipped" and (r["reason"] == OFF_REASON or r["live"]))


def video_exists(r: dict) -> bool:
    """Kayıttaki yol dış veri: yalnız var olan video/ses dosyası açılır (.exe, .bat, .lnk değil)."""
    try:
        p = Path(r["path"])
        return bool(r["path"]) and p.suffix[1:].lower() in MEDIA_EXTS and p.is_file()
    except OSError:
        return False


def slices(durs: list[float], width: float, gap: float, minw: float) -> list[tuple[float, float]]:
    """Dilim genişliği süreyle orantılı; çok kısa bölüm minw'e sabitlenir, kalanlar küçülür. -> [(x, w)]"""
    n = len(durs)
    if not n:
        return []
    durs = [max(d, 0.0) for d in durs]
    if sum(durs) <= 0:
        durs = [1.0] * n
    avail = max(width - gap * (n - 1), 1.0)
    minw = min(minw, avail / n)
    fixed: set[int] = set()
    scale = 0.0
    while True:
        free = [i for i in range(n) if i not in fixed]
        if not free:
            break
        scale = (avail - minw * len(fixed)) / sum(durs[i] for i in free)
        new = [i for i in free if durs[i] * scale < minw]
        if not new:
            break
        fixed |= set(new)
    out, x = [], 0.0
    for i in range(n):
        w = minw if i in fixed else durs[i] * scale
        out.append((x, w))
        x += w + gap
    return out


def alpha(c: str, a: float) -> QColor:
    q = QColor(c)
    q.setAlphaF(a)
    return q


def icon_btn(tip: str, size: int = 44) -> QPushButton:
    b = QPushButton(objectName="iconBtn")
    b.setFixedSize(size, size)
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def row_btn(text: str, title: str, name: str = "rowBtn") -> QPushButton:
    b = QPushButton(text, objectName=name)
    b.setFixedHeight(32)
    b.setCursor(Qt.PointingHandCursor)
    b.setAccessibleName(f"{text}: {title}")
    return b


def caption(text: str) -> QLabel:
    c = QLabel(text, objectName="stepLbl", textFormat=Qt.PlainText)
    f = c.font()
    f.setLetterSpacing(QFont.AbsoluteSpacing, 0.72)
    c.setFont(f)
    return c


# ---------------------------------------------------------------- zaman çizgisi
class Timeline(QWidget):
    """Üstte ince bölüm çizgisi: dilim genişliği = bölüm süresi. Oynatıcı değil: imleç, tutamaç ve sürükleme yok.
    Tıkla ya da Sol/Sağ/Home/End ile seç; seçili dilime tekrar tıklamak ya da Esc genel özete döner."""

    picked = Signal(object)  # int | None
    BAR, PAD, GAP, MINW = 22, 4, 3, 14

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.BAR + 2 * self.PAD)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Bölümler")
        self.setAccessibleDescription("Sol ve sağ okla bölüm seç, Esc genel özete döner")
        self.chs: list[dict] = []
        self.sel: int | None = None
        self.hover: int | None = None

    def load(self, chs: list[dict]) -> None:
        self.chs, self.sel, self.hover = chs, None, None
        self.update()

    def _rects(self) -> list[tuple[float, float]]:
        r = slices([c["end"] - c["start"] for c in self.chs], self.width() - 2 * self.PAD, self.GAP, self.MINW)
        return [(x + self.PAD, w) for x, w in r]

    def _at(self, x: float) -> int | None:
        for i, (x0, w) in enumerate(self._rects()):
            if x0 - 1 <= x <= x0 + w + 1:
                return i
        return None

    def paintEvent(self, _):
        t, p = theme.CUR["t"], QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for i, (x, w) in enumerate(self._rects()):
            a = 1.0 if i == self.sel else (0.6 if i == self.hover else (0.6 if self.sel is None else 0.32))
            p.setBrush(alpha(t["bar"], a))
            p.drawRoundedRect(QRectF(x, self.PAD, w, self.BAR), min(self.BAR, w) / 2, min(self.BAR, w) / 2)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(t["focus"]), 2))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), (self.height() - 2) / 2, (self.height() - 2) / 2)

    def mouseMoveEvent(self, e):
        i = self._at(e.position().x())
        if i != self.hover:
            self.hover = i
            self.setToolTip("" if i is None else tip(f"{fmt(self.chs[i]['start'])}  {self.chs[i]['title']}"))
            self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        i = self._at(e.position().x())
        if i is not None:
            self.setFocus(Qt.MouseFocusReason)
            self.picked.emit(None if i == self.sel else i)

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.update()

    def keyPressEvent(self, e):
        k, n, s = e.key(), len(self.chs), self.sel
        new = {Qt.Key_Right: 0 if s is None else min(s + 1, n - 1), Qt.Key_Left: n - 1 if s is None else max(s - 1, 0),
               Qt.Key_Home: 0, Qt.Key_End: n - 1}.get(k, -1)
        if k == Qt.Key_Escape and s is not None:
            new = None
        if not n or new == -1 or (k == Qt.Key_Escape and s is None):
            return super().keyPressEvent(e)  # Esc genel özetteyken sayfaya gider: geri
        self.picked.emit(new)


class MiniTimeline(QWidget):
    """Videolarım satırında 8 px'lik küçük çizgi. Özeti olmayan kayıtta tek, boş bir iz."""

    def __init__(self, chs: list[dict] | None, w: int | None = None, ghost: bool = False):
        super().__init__()
        self.setFixedHeight(8)
        if w:
            self.setFixedWidth(w)
        else:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.chs, self.ghost = chs, ghost

    def paintEvent(self, _):
        t, p = theme.CUR["t"], QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        W = self.width()
        if self.chs:
            gap, col = (3, QColor(t["border"])) if self.ghost else (1, alpha(t["bar"], 0.75))
            p.setBrush(col)
            for x, w in slices([c["end"] - c["start"] for c in self.chs], W, gap, 5):
                p.drawRoundedRect(QRectF(x, 0, w, 8), min(4, w / 2), min(4, w / 2))
        else:
            p.setBrush(QColor(t["border"]))
            p.drawRoundedRect(QRectF(0, 0, W, 8), 4, 4)


# ---------------------------------------------------------------- sol bölme listesi
class ChapterDelegate(QStyledItemDelegate):
    def __init__(self, view, tw: int):
        super().__init__(view)
        self.view, self.tw = view, tw
        self.font = QFont("Inter")
        self.font.setPixelSize(13)
        self.font.setWeight(QFont.Medium)

    def _lines(self, title: str, w: int) -> tuple[list[str], bool]:
        """Başlığı en çok iki satıra sarar; sığmazsa ikinci satır "…" ile biter. Seçimde yazı Medium olduğundan hep Medium ile ölçülür: seçince satır zıplamaz."""
        lay, opt = QTextLayout(title, self.font), QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        lay.setTextOption(opt)
        spans = []
        lay.beginLayout()
        while (ln := lay.createLine()).isValid():
            ln.setLineWidth(w)
            spans.append((ln.textStart(), ln.textLength()))
        lay.endLayout()
        out = [title[a:a + n].strip() for a, n in spans[:2]]
        if len(spans) > 2:
            out[1] = QFontMetrics(self.font).elidedText(title[spans[1][0]:].strip(), Qt.ElideRight, w)
        return out or [""], len(spans) > 2

    def _text_w(self, width: int, time: str) -> int:
        return width - 2 - 12 - 8 - 3 - (self.tw + 6 if time else 0)  # kenar 1+1, sol boşluk 12, sağ 8, ölçü payı 3, zaman sütunu

    def sizeHint(self, o, i):
        time, title = i.data(Qt.UserRole)
        w = self.view.viewport().width() or o.rect.width()
        return QSize(w, 40 if len(self._lines(title, self._text_w(w, time))[0]) < 2 else 58)

    def helpEvent(self, e, view, o, idx):
        """Başlık "…" ile kesildiyse tam başlık tooltip'te."""
        time, title = idx.data(Qt.UserRole)
        if e.type() == QEvent.ToolTip and self._lines(title, self._text_w(o.rect.width(), time))[1]:
            QToolTip.showText(e.globalPos(), tip(title), view)
            return True
        return super().helpEvent(e, view, o, idx)

    def paint(self, p, o, idx):
        t = theme.CUR["t"]
        time, title = idx.data(Qt.UserRole)
        sel, hov = bool(o.state & QStyle.State_Selected), bool(o.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(o.rect).adjusted(1, 1, -1, -1)
        if sel:
            lw = 2 if self.view.hasFocus() else 1
            p.setBrush(QColor(t["surface"]))
            p.setPen(QPen(QColor(t["focus"]), lw))
            p.drawRoundedRect(r.adjusted(lw / 2, lw / 2, -lw / 2, -lw / 2), 9, 9)
        elif hov:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["hover"]))
            p.drawRoundedRect(r, 9, 9)
        x = r.x() + 12
        lh = 18  # satır yüksekliği: zaman ve ilk satır aynı hizada
        if time:
            mf = QFont("JetBrains Mono")
            mf.setPixelSize(12)
            p.setFont(mf)
            p.setPen(QColor(t["muted"]))
            p.drawText(QRectF(x, r.y() + 10, self.tw, lh), Qt.AlignVCenter | Qt.AlignLeft, time)
            x += self.tw + 6
        f = QFont(self.font)
        f.setWeight(QFont.Medium if (sel or not time) else QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(t["text"]))
        lines = self._lines(title, self._text_w(o.rect.width(), time))[0]
        for k, ln in enumerate(lines):
            p.drawText(QRectF(x, r.y() + 10 + k * lh, r.right() - 8 - x, lh), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextDontClip, ln)
        p.restore()


class ChapterList(QListWidget):
    """Genel özet + bölümler. Seçim tek; Yukarı/Aşağı gezer, Esc genel özete döner."""

    picked = Signal(object)

    def __init__(self):
        super().__init__(objectName="chapters")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setFixedWidth(SIDE)
        self.setViewportMargins(0, 0, 8, 0)  # satırlarla kaydırma çubuğu arası
        self.setMouseTracking(True)
        self.setAccessibleName("Bölüm listesi")
        self._last = None  # son currentRowChanged satırı: aynı tıklama iki kez bildirilmesin
        self.currentRowChanged.connect(self._changed)
        self.clicked.connect(lambda ix: self._clicked(ix.row()))

    def _changed(self, r: int) -> None:
        self._last = r
        if r >= 0:
            self.picked.emit(None if r == 0 else r - 1)

    def _clicked(self, r: int) -> None:
        """Zaten geçerli olan satıra tıklamak currentRowChanged vermez: yine de içeriği açsın."""
        if self._last == r:
            self._last = None
        else:
            self.picked.emit(None if r == 0 else r - 1)

    def mousePressEvent(self, e):
        self._last = None
        super().mousePressEvent(e)

    def clear_sel(self) -> None:
        """Yanıt gösterilirken hiçbir satır seçili görünmesin."""
        self.blockSignals(True)
        self.setCurrentRow(-1)
        self.clearSelection()
        self.blockSignals(False)
        self._last = None
        self.viewport().update()

    def load(self, chs: list[dict], long: bool) -> None:
        """long: saat gösterimi (h:mm:ss) gerekiyor, zaman sütunu geniş."""
        self.blockSignals(True)
        self.clear()
        self.setItemDelegate(ChapterDelegate(self, 56 if long else 44))
        for time, title in [("", "Genel özet")] + [(fmt(c["start"]), c["title"]) for c in chs]:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, (time, title))
            it.setData(Qt.AccessibleTextRole, f"{time} {title}".strip())
            self.addItem(it)
        self.setCurrentRow(0)
        self.blockSignals(False)

    def set_sel(self, sel: int | None) -> None:
        self.blockSignals(True)
        self.setCurrentRow(0 if sel is None else sel + 1)
        self.blockSignals(False)
        self.viewport().update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.scheduleDelayedItemsLayout()  # genişlik değişince satır yükseklikleri yeniden hesaplanır

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.currentRow() > 0:
            self.setCurrentRow(0)
        else:
            super().keyPressEvent(e)

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.viewport().update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.viewport().update()


# ---------------------------------------------------------------- sağ bölme
class DetailPane(QFrame):
    """Sağ bölme: seçili bölümün ana noktaları; seçim yoksa genel özet. Dar pencerede üstünde ‹ 6 / 12 › adımlayıcı."""

    step = Signal(int)
    watch = Signal(float)  # zaman damgasına tıklandı: videoyu bu andan izle

    def __init__(self):
        super().__init__(objectName="card")
        self.prev, self.next = icon_btn("Önceki bölüm", 36), icon_btn("Sonraki bölüm", 36)
        self.step_lbl = QLabel(objectName="detail", alignment=Qt.AlignCenter, textFormat=Qt.PlainText)
        self.prev.clicked.connect(lambda: self.step.emit(-1))
        self.next.clicked.connect(lambda: self.step.emit(1))
        self.stepper = QWidget()
        sl = QHBoxLayout(self.stepper)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.prev)
        sl.addWidget(self.step_lbl, 1)
        sl.addWidget(self.next)
        self.stepper.hide()
        self.body = QWidget(objectName="paneBody")
        self.v = QVBoxLayout(self.body)
        self.v.setContentsMargins(0, 0, 10, 0)
        self.v.setSpacing(12)
        self.scroll = QScrollArea(objectName="pane")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        self._last, self._pin = None, False  # en yeni sorunun etiketi
        self._pin_timer = QTimer(self, singleShot=True, interval=100)
        self._pin_timer.timeout.connect(self._unpin)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._to_last)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 8, 16)
        lay.setSpacing(8)
        lay.addWidget(self.stepper)
        lay.addWidget(self.scroll, 1)

    def _clear(self) -> None:
        self._last = None
        while self.v.count():
            w = self.v.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()

    @staticmethod
    def _text(text: str, name: str = "ptText", rich: bool = False) -> QLabel:
        """rich yalnız satır aralığı içindir: metin her zaman html.escape'ten geçer, kayıttaki HTML yorumlanmaz."""
        lb = QLabel(objectName=name, wordWrap=True, textFormat=Qt.RichText if rich else Qt.PlainText)
        text = re.sub(r"(\S{24})(?=\S)", "\\1\u200b", text)  # boşluksuz uzun dizi satıra sığmazsa kırpılmasın, bölünsün
        lb.setText(f'<p style="line-height:150%">{html.escape(text)}</p>' if rich else text)
        lb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        return lb

    def show_overview(self, r: dict) -> None:
        self._clear()
        n = len(r["chapters"])
        self.v.addWidget(caption("GENEL ÖZET"))
        if r["summary"]:
            self.v.addWidget(self._text(r["summary"], rich=True))
        bits = [fmt(r["duration"])] + ([f"{n} bölüm"] if n else []) + [date_text(r["created"])]
        self.v.addWidget(QLabel(" · ".join(b for b in bits if b), objectName="mono", textFormat=Qt.PlainText))
        if r["reason"]:  # status ok iken dolu neden: örn. bölümler videoya yazılamadı
            self.v.addWidget(self._text(r["reason"], "hint"))
        if n:
            self.v.addWidget(self._text("Bir bölüm seç: çizgiden ya da listeden.", "hint"))
        self.v.addStretch()
        self.step_lbl.setText("Genel özet")
        self.prev.setEnabled(False)
        self.next.setEnabled(n > 0)
        self.scroll.verticalScrollBar().setValue(0)

    def show_answers(self, r: dict, items: list[dict]) -> None:
        """Bu videoya sorulanlar eskiden yeniye; en yeni soru görünür yere kaydırılır."""
        self._clear()
        self.v.addWidget(caption("SORULAR VE YANITLAR"))
        for n, a in enumerate(items):
            if n:
                line = QFrame(objectName="qaLine")
                line.setFixedHeight(1)
                self.v.addSpacing(6)
                self.v.addWidget(line)
                self.v.addSpacing(6)
            self._add_answer(r, a)
        self.v.addStretch()
        self.step_lbl.setText("Yanıt")
        self.prev.setEnabled(False)
        self.next.setEnabled(bool(r["chapters"]))
        self.scroll.verticalScrollBar().setValue(0)
        self._pin = len(items) > 1  # yerleşim oturana kadar en yeni soruda tutulur
        self._pin_timer.start()

    def _unpin(self) -> None:
        self._to_last()
        self._pin = False

    def _to_last(self, *_) -> None:
        if self._pin and self._last:
            self.scroll.verticalScrollBar().setValue(self._last.y())

    def _add_answer(self, r: dict, a: dict) -> None:
        """a: {"q", "state": "wait"|"ok"|"err", "res"}; res ok iken {"text", "sources": [{"t", "text"}]}, err iken metin."""
        st, res = a["state"], a["res"]
        self._last = self._text(a["q"], "askQ")
        self.v.addWidget(self._last)
        if st == "wait":
            self.v.addWidget(self._text("Yanıt hazırlanıyor… İlk soruda model yüklendiği için bir dakika sürebilir.", "hint"))
        elif st == "err":
            self.v.addWidget(self._text(res, rich=True))
            self.v.addWidget(self._text("Yeniden sorabilirsin.", "hint"))
        else:
            self.v.addWidget(self._text(res["text"], rich=True))
            if res["sources"]:
                self.v.addSpacing(4)
                self.v.addWidget(QLabel("Dayandığı yerler", objectName="stepLbl", textFormat=Qt.PlainText))
            elif res["found"]:
                self.v.addWidget(self._text("Bu yanıt için videoda dayanak gösterilemedi; videodan kontrol et.", "hint"))
            tw = (40 if r["duration"] < 3600 else 54) + 16
            for s in res["sources"]:
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(6)
                tl = self._stamp(r, s["t"], f"Kaynak {fmt(s['t'])}: {s['text']}")
                if isinstance(tl, QLabel):
                    tl.setContentsMargins(0, 5, 0, 0)
                    tl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
                tl.setFixedSize(tw, 28)
                h.addWidget(tl, 0, Qt.AlignTop)
                lb = self._text(s["text"])
                lb.setContentsMargins(0, 4, 0, 0)
                h.addWidget(lb, 1)
                self.v.addWidget(row)

    def _stamp(self, r: dict, t: float, label: str) -> QWidget:
        """Zaman damgası: video duruyorsa oradan izleten bağlantı düğmesi, yoksa düz metin."""
        if not video_exists(r):
            return QLabel(fmt(t), objectName="mono", textFormat=Qt.PlainText)
        b = QPushButton(fmt(t), objectName="stamp")
        b.setCursor(Qt.PointingHandCursor)
        b.setAccessibleName(label)
        b.setToolTip(f"{fmt(t)} anından izle")
        b.clicked.connect(lambda _=False: self.watch.emit(t))
        return b

    def show_chapter(self, r: dict, i: int) -> None:
        self._clear()
        c, n = r["chapters"][i], len(r["chapters"])
        self.v.addWidget(caption(f"BÖLÜM {i + 1} / {n}"))
        self.v.addWidget(self._text(c["title"], "stepTitle"))
        self.v.addWidget(QLabel(f'{fmt(c["start"])} – {fmt(c["end"])} · {dur_text(c["end"] - c["start"])}', objectName="mono", textFormat=Qt.PlainText))
        if video_exists(r):
            see = row_btn("Bu bölümü izle", c["title"])
            see.clicked.connect(lambda _=False: self.watch.emit(c["start"]))
            self.v.addWidget(see, 0, Qt.AlignLeft)
        self.v.addSpacing(2)
        tw = 48 if r["duration"] < 3600 else 64
        for p in c["points"]:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(10)
            tl = self._stamp(r, p["t"], f"{fmt(p['t'])} anından izle: {p['text']}")
            tl.setFixedWidth(tw)
            if isinstance(tl, QLabel):
                tl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
                tl.setContentsMargins(0, 3, 0, 0)
            else:
                tl.setFixedHeight(24)
            h.addWidget(tl, 0, Qt.AlignTop)
            h.addWidget(self._text(p["text"]), 1)
            self.v.addWidget(row)
        self.v.addStretch()
        self.step_lbl.setText(f"Bölüm {i + 1} / {n}")
        self.prev.setEnabled(True)
        self.next.setEnabled(i < n - 1)
        self.scroll.verticalScrollBar().setValue(0)


# ---------------------------------------------------------------- Özet ekranı
class SummaryPage(QWidget):
    back = Signal()
    open_video = Signal()
    watch = Signal(float)
    retry = Signal()
    ask = Signal(str)
    model_action = Signal()
    NARROW = 600  # bunun altında sol liste gizlenir, sağ bölmede adımlayıcı çıkar

    def __init__(self):
        super().__init__()
        self.rec: dict | None = None
        self.sel: int | None = None
        self.hist: dict[str, list[dict]] = {}  # kayıt kimliği -> sorular [{"q", "state", "res"}]; program kapanana kadar, diske yazılmaz
        self.showing = False  # sağ bölmede yanıt görünüyor
        self._ask_state = ""
        self.reading = False  # özetli canlı kayıtta yazı görünümü açık
        self.lines = None  # canlı kaydın yazısı (oynatıcının satır listesi); ilk gerektiğinde kurulur
        self._starts: list[float] = []
        self.setFocusPolicy(Qt.ClickFocus)  # Esc ile kutudan çıkınca odak sayfada kalır
        self.back_btn = icon_btn("Geri")
        self.back_btn.clicked.connect(self.back)
        self.title = ElidedLabel("h1s")
        self.open_btn = QPushButton("İzle", objectName="ghost")
        self.open_btn.setFixedHeight(40)
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_video)
        self.text_btn = QPushButton("Yazıyı oku", objectName="ghost")  # yalnız özetli canlı kayıtta
        self.text_btn.setFixedHeight(40)
        self.text_btn.setCursor(Qt.PointingHandCursor)
        self.text_btn.clicked.connect(self._toggle_text)
        self.text_btn.hide()
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 8)
        head.setSpacing(8)
        head.addWidget(self.back_btn)
        head.addWidget(self.title, 1)
        head.addWidget(self.open_btn)
        head.addWidget(self.text_btn)

        # görünüm 0: özet
        self.tl, self.lst, self.detail = Timeline(), ChapterList(), DetailPane()
        self.tl.picked.connect(self.pick)
        self.lst.picked.connect(self.pick)
        self.detail.step.connect(lambda d: self.pick(self._step(d)))
        self.detail.watch.connect(self.watch)
        self.cap = caption("")
        self.end_lbl = QLabel(objectName="mono", textFormat=Qt.PlainText)
        cap_row = QHBoxLayout()
        cap_row.setContentsMargins(32, 6, 32, 2)
        cap_row.addWidget(self.cap)
        tl_row = QHBoxLayout()
        tl_row.setContentsMargins(28, 0, 28, 0)
        tl_row.addWidget(self.tl)
        axis = QHBoxLayout()
        axis.setContentsMargins(32, 0, 32, 0)
        axis.addWidget(QLabel("0:00", objectName="mono"))
        axis.addStretch()
        axis.addWidget(self.end_lbl)
        self.chart = QWidget()  # bölümü olmayan (yalnız özetli) kayıtta gizlenir
        chl = QVBoxLayout(self.chart)
        chl.setContentsMargins(0, 0, 0, 0)
        chl.setSpacing(0)
        for lay in (cap_row, tl_row, axis):
            chl.addLayout(lay)
        panes = QHBoxLayout()
        panes.setContentsMargins(32, 22, 32, 14)
        panes.setSpacing(16)
        panes.addWidget(self.lst)
        panes.addWidget(self.detail, 1)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.chart)
        cl.addLayout(panes, 1)

        self.edit = QLineEdit(maxLength=500, placeholderText="Bu videoya soru sor")
        self.edit.setFixedHeight(40)
        self.edit.setAccessibleName("Bu videoya soru sor")
        self.ask_btn = QPushButton("Sor", objectName="primary")
        self.ans_btn = QPushButton(objectName="ghost")  # "Sorular (3)"
        for b in (self.ask_btn, self.ans_btn):
            b.setFixedHeight(40)
            b.setCursor(Qt.PointingHandCursor)
        self.ask_btn.setProperty("wide", True)
        self.ask_btn.setEnabled(False)
        self.ans_btn.hide()
        self.ask_note = QLabel(objectName="hint", wordWrap=True, textFormat=Qt.PlainText)
        self.ask_note.hide()
        self.edit.textChanged.connect(self._sync_ask)
        self.edit.returnPressed.connect(self._submit)
        self.edit.installEventFilter(self)
        self.ask_btn.clicked.connect(self._submit)
        self.ans_btn.clicked.connect(self._show_ans)
        ask_row = QHBoxLayout()
        ask_row.setSpacing(8)
        ask_row.addWidget(self.edit, 1)
        ask_row.addWidget(self.ask_btn)
        ask_row.addWidget(self.ans_btn)
        ask_box = QVBoxLayout()
        ask_box.setContentsMargins(32, 0, 32, 18)
        ask_box.setSpacing(6)
        ask_box.addLayout(ask_row)
        self.model_btn = QPushButton(objectName="pick")  # soru modeli eksikse indir / durdur
        self.model_btn.setFixedHeight(32)
        self.model_btn.setCursor(Qt.PointingHandCursor)
        self.model_btn.clicked.connect(self.model_action)
        self.model_btn.hide()
        note_row = QHBoxLayout()
        note_row.setSpacing(8)
        note_row.addWidget(self.ask_note, 1)
        note_row.addWidget(self.model_btn, 0, Qt.AlignRight)
        ask_box.addLayout(note_row)
        cl.addLayout(ask_box)

        # görünüm 1: özet yok (başarısız / atlandı)
        self.msg_h = QLabel(objectName="h1s", alignment=Qt.AlignCenter, textFormat=Qt.PlainText)
        self.msg_t = QLabel(objectName="meta", alignment=Qt.AlignCenter, wordWrap=True, textFormat=Qt.PlainText)
        self.msg_t.setFixedWidth(400)
        self.msg_n = QLabel(objectName="hint", alignment=Qt.AlignCenter, textFormat=Qt.PlainText)
        self.msg_x = QLabel(objectName="hint", alignment=Qt.AlignCenter, wordWrap=True, textFormat=Qt.PlainText)
        self.msg_x.setFixedWidth(400)
        self.retry_btn = QPushButton("Yeniden dene", objectName="primary")
        self.retry_btn.setFixedHeight(44)
        self.retry_btn.setProperty("wide", True)
        self.retry_btn.setCursor(Qt.PointingHandCursor)
        self.retry_btn.clicked.connect(self.retry)
        msg = QWidget()
        self.msg_lay = ml = QVBoxLayout(msg)
        ml.setContentsMargins(56, 0, 56, 60)
        ml.setSpacing(12)
        ml.addStretch(1)
        for w in (self.msg_h, self.msg_t, self.msg_n):
            ml.addWidget(w, 0, Qt.AlignHCenter)
        ml.addSpacing(10)
        ml.addWidget(self.retry_btn, 0, Qt.AlignHCenter)
        ml.addWidget(self.msg_x, 0, Qt.AlignHCenter)
        ml.addStretch(1)

        self.views = QStackedWidget()
        self.views.addWidget(content)
        self.views.addWidget(msg)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.views, 1)
        self.setTabOrder(self.open_btn, self.tl)
        self.setTabOrder(self.tl, self.lst)
        self.setTabOrder(self.lst, self.edit)
        self.setTabOrder(self.edit, self.ask_btn)
        self.setTabOrder(self.ask_btn, self.ans_btn)

    def load(self, r: dict, sel: int | None = None, err: str = "") -> None:
        """r: clean() çıktısı. err: son yeniden denemenin hatası (kayıttaki nedenin yerine gösterilir)."""
        same = bool(self.rec) and self.rec["id"] == r["id"]
        if not same:  # yeni kayıt: özetle açılır; soruları hist'te durur
            self.showing = self.reading = False
            self.edit.clear()
        self.rec = r
        self.title.set_full(r["title"])
        ok, live = video_exists(r), r["live"]
        self.open_btn.setVisible(not live)
        self.text_btn.setVisible(live and r["status"] == "ok")
        self.edit.setPlaceholderText("Bu kayda soru sor" if live else "Bu videoya soru sor")
        self.edit.setAccessibleName(self.edit.placeholderText())
        self.open_btn.setEnabled(ok)
        self.open_btn.setToolTip("Videoyu altyazısıyla izle" if ok else "Video bulunamadı")
        if r["status"] == "ok":
            self.views.setCurrentIndex(0)
            chs = r["chapters"]
            self.tl.load(chs)
            self.lst.load(chs, r["duration"] >= 3600)
            self.cap.setText(f"{len(chs)} BÖLÜM")
            self.end_lbl.setText(fmt(r["duration"]))
            self._mode()
            if same and self.showing and self.ans:  # aynı kaydın yeniden yüklenmesi yanıtı silmez
                self._show_ans()
            else:
                self.pick(sel if sel is not None and sel < len(chs) else None)
            if live and self.reading:
                self.show_text()
            else:
                self.reading = False
                self.text_btn.setText("Yazıyı oku")
        else:
            self.reading = False
            self.views.setCurrentIndex(1)
            failed = r["status"] == "failed"
            self.msg_h.setText("Özet çıkarılamadı" if failed or (live and err) else "Bu kaydın özeti yok" if live else "Bu videonun özeti yok")
            why = "" if live and r["reason"] == PENDING_REASON else r["reason"]  # başlık zaten "özeti yok" diyor
            self.msg_t.setText(err or why or ("Ayrıntı kaydedilmemiş." if failed else "" if live else "Bu video için özet çıkarılmadı."))
            self.msg_n.setText("Söylenenlerin yazısı aşağıda." if live else "Altyazı videoya yine de eklendi.")
            self._msg_mode(message=True, text=live)
            self.retry_btn.setVisible(retryable(r))
            self.set_retry("")

    def _msg_mode(self, message: bool, text: bool) -> None:
        """Görünüm 1: ortada özet-yok iletisi ve/veya (canlı kayıtta) altında yazının tamamı."""
        for w in (self.msg_h, self.msg_t, self.msg_n):
            w.setVisible(message and bool(w.text()))
        if not message:
            self.retry_btn.hide()
            self.msg_x.hide()
        ml = self.msg_lay
        if text:
            self._fill_lines()
        if self.lines is not None:
            self.lines.setVisible(text)
        ml.setStretch(0, 0 if text else 1)
        ml.setStretch(ml.count() - 1, 0 if text else 1)
        ml.setContentsMargins(*((32, 6, 32, 18) if text else (56, 0, 56, 60)))

    def _fill_lines(self) -> None:
        from .gui_player import LineList, rows  # tembel: QtMultimedia açılışı yavaşlatmasın

        if self.lines is None:
            self.lines = LineList()
            self.lines.setAccessibleName("Kaydın yazısı")
            self.msg_lay.insertWidget(self.msg_lay.count() - 1, self.lines, 1)
        segs = sorted((s for _, s in rows(self.rec["segments"])), key=lambda s: s[0])
        self._starts = [s[0] for s in segs]
        self.lines.clear()
        self.lines.line.tw = 56 if self.rec["duration"] >= 3600 else 44
        for a, _, en, tr in segs:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, (fmt(a), _txt(tr) or _txt(en), ""))
            it.setData(Qt.AccessibleTextRole, f"{fmt(a)} {_txt(tr) or _txt(en)}")
            self.lines.addItem(it)

    def show_text(self, at: float | None = None) -> None:
        """Canlı kayıt: yazıyı gösterir; at verilirse o andaki satır seçilip ortaya getirilir."""
        if not (self.rec and self.rec["live"]):
            return
        if self.rec["status"] == "ok":
            self.reading = True
            self.text_btn.setText("Özete dön")
            self._msg_mode(message=False, text=True)
            self.views.setCurrentIndex(1)
        if at is not None and (k := bisect_right(self._starts, at + 0.05) - 1) >= 0:
            self.lines.setCurrentRow(k)
            QTimer.singleShot(50, self.lines, lambda: self.lines.currentItem() and self.lines.scrollToItem(
                self.lines.currentItem(), QListWidget.PositionAtCenter))  # yerleşim otursun

    def _toggle_text(self) -> None:
        if not self.reading:
            return self.show_text()
        self.reading = False
        self.text_btn.setText("Yazıyı oku")
        self.views.setCurrentIndex(0)

    def set_retry(self, state: str, note: str = "") -> None:
        """state: "" kullanılabilir | "run" özet hazırlanıyor | "block" şimdi başlatılamaz (note nedenini söyler)."""
        self.retry_btn.setEnabled(state == "")
        skipped = bool(self.rec) and self.rec["status"] == "skipped"
        self.retry_btn.setText("Özet hazırlanıyor…" if state == "run" else "Özet çıkar" if skipped else "Yeniden dene")
        if state == "run":  # bitince load() son duruma göre yeniden yazar
            self.msg_h.setText("Özet hazırlanıyor")
            self.msg_t.setText("Bu birkaç dakika sürebilir.")
        self.msg_x.setText(note)
        self.msg_x.setVisible(bool(note))

    def _step(self, d: int) -> int | None:
        i = (-1 if self.sel is None else self.sel) + d
        return None if i < 0 else min(i, len(self.rec["chapters"]) - 1)

    def _sync_ask(self) -> None:
        self.ask_btn.setEnabled(self._ask_state == "" and bool(self.edit.text().strip()))

    def set_ask(self, state: str, note: str = "", action: str = "") -> None:
        """state: "" sorulabilir | "run" yanıt hazırlanıyor | "block" şimdi sorulamaz (note nedenini söyler)."""
        self._ask_state = state
        self.ask_note.setText(note)
        self.ask_note.setVisible(bool(note))
        self.model_btn.setText(action)
        self.model_btn.setVisible(bool(action))
        self._sync_ask()

    def _submit(self) -> None:
        if self.ask_btn.isEnabled():
            self.ask.emit(self.edit.text().strip())

    @property
    def ans(self) -> dict | None:
        """Açık kaydın son sorusu."""
        h = self.hist.get(self.rec["id"]) if self.rec else None
        return h[-1] if h else None

    def begin_ask(self, q: str) -> None:
        h = self.hist.setdefault(self.rec["id"], [])
        if h and h[-1]["state"] == "err":  # yeniden deneme: başarısız olanın yerine geçer
            h.pop()
        h.append({"q": q, "state": "wait", "res": None})
        self.edit.clear()  # soru sağ bölmede görünüyor
        self._show_ans()

    def answered(self, rid: str, kind: str, val) -> None:
        """Yanıt/hata kendi kaydının geçmişine yazılır (kayıt silindiyse atılır); yalnız o kaydın yanıt görünümündeyse kendiliğinden gösterilir."""
        a, here = (self.hist.get(rid) or [None])[-1], bool(self.rec) and self.rec["id"] == rid
        if not a or a["state"] != "wait":
            return
        if kind == "ok" and isinstance(val, dict):
            srcs = [{"t": max(_num(x.get("t")), 0.0), "text": str(x.get("text") or "").strip()}
                    for x in _list(val.get("sources")) if isinstance(x, dict)]
            a.update(state="ok", res={"text": str(val.get("text") or "").strip(), "sources": srcs, "found": bool(val.get("found"))})
        else:
            a.update(state="err", res=str(val) if kind == "err" and val else "Yanıt alınamadı.")
            if here and not self.edit.text().strip():  # yeniden yazdırma; bu arada yazılan yeni soruya dokunma
                self.edit.setText(a["q"])
        if here and self.showing:
            self._show_ans()
        self._sync_back()

    def _show_ans(self) -> None:
        if not (self.ans and self.rec):
            return
        self.showing = True
        self.sel = self.tl.sel = None
        self.tl.update()
        self.lst.clear_sel()
        self.detail.show_answers(self.rec, self.hist[self.rec["id"]])
        self._sync_back()

    def _sync_back(self) -> None:
        self.ans_btn.setText(f"Sorular ({len(self.hist.get(self.rec['id'], [])) if self.rec else 0})")
        self.ans_btn.setVisible(bool(self.ans) and not self.showing)

    def pick(self, i: int | None) -> None:
        self.showing = False
        self.sel = i
        self.tl.sel = i
        self.tl.update()
        self.lst.set_sel(i)
        if i is None:
            self.detail.show_overview(self.rec)
        else:
            self.detail.show_chapter(self.rec, i)
        self._sync_back()

    def _mode(self) -> None:
        """Bölüm yoksa çizgi ve liste yok; dar pencerede liste yerine adımlayıcı."""
        has = bool(self.rec and self.rec["chapters"])
        narrow = self.width() < self.NARROW
        self.chart.setVisible(has)
        self.lst.setVisible(has and not narrow)
        self.detail.stepper.setVisible(has and narrow)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.lst.setFixedWidth(max(SIDE, min(420, self.width() * 38 // 100)))
        self._mode()

    def eventFilter(self, obj, e):
        """Kutudayken Esc kullanıcıyı sayfadan atmaz: yalnız odak kutudan çıkar."""
        if obj is self.edit and e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
            self.edit.clearFocus()
            self.setFocus()
            return True
        return super().eventFilter(obj, e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.reading:
                self._toggle_text()
            elif self.showing:
                self.pick(None)
            else:
                self.back.emit()
        else:
            super().keyPressEvent(e)


# ---------------------------------------------------------------- Videolarım ekranı
class LibraryPage(QWidget):
    back = Signal()
    open_summary = Signal(object)
    open_video = Signal(object)
    delete = Signal(str)
    add_video = Signal()
    open_text = Signal(object)  # canlı kaydın yazısı (özet denemesi başlatmadan)
    ask_all = Signal(str)
    open_hit = Signal(str, object)  # kayıt kimliği, saniye ya da None
    model_action = Signal()
    ROW_H = 86

    def __init__(self):
        super().__init__()
        self.recs: list[dict] = []
        self.confirm: str | None = None
        self.busy_id = ""  # özeti şimdi hazırlanan kayıt: silinemez
        self.hits: list[dict] = []
        self.qa: dict | None = None  # son "bütün videolara" sorusu {"q", "state": "wait"|"ok"|"err", "res"}
        self._ask_state = self._note = self._search_err = ""
        self.back_btn = icon_btn("Geri")
        self.back_btn.clicked.connect(self.back)
        self.count = QLabel(objectName="meta", textFormat=Qt.PlainText)
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 8)
        head.setSpacing(8)
        head.addWidget(self.back_btn)
        head.addWidget(QLabel("Videolarım", objectName="h1s"))
        head.addStretch()
        head.addWidget(self.count)

        self.scroll = QScrollArea(objectName="queue")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget(objectName="queueBody")
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(24, 4, 18, 24)
        self.col.setSpacing(6)
        self.scroll.setWidget(self.body)

        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setContentsMargins(56, 0, 56, 80)
        el.setSpacing(12)
        el.addStretch(1)
        el.addWidget(MiniTimeline([{"start": 0, "end": d} for d in (3, 5, 2, 6, 4)], 160, ghost=True), 0, Qt.AlignHCenter)
        el.addSpacing(8)
        el.addWidget(QLabel("Henüz kayıt yok", objectName="h1s", alignment=Qt.AlignCenter), 0, Qt.AlignHCenter)
        el.addWidget(QLabel("Altyazı eklediğin videoların özeti burada durur.", objectName="meta", alignment=Qt.AlignCenter), 0, Qt.AlignHCenter)
        el.addSpacing(10)
        add = QPushButton("Video ekle", objectName="primary")
        add.setFixedHeight(44)
        add.setProperty("wide", True)
        add.setCursor(Qt.PointingHandCursor)
        add.clicked.connect(self.add_video)
        el.addWidget(add, 0, Qt.AlignHCenter)
        el.addStretch(1)

        # arama ve bütün videolara soru
        self.query = QLineEdit(maxLength=500, placeholderText="Videolarında ara ya da soru sor")
        self.query.setFixedHeight(40)
        self.query.setAccessibleName("Videolarında ara ya da soru sor")
        self.query.installEventFilter(self)
        self.ask_btn = QPushButton("Sor", objectName="primary")
        self.ask_btn.setProperty("wide", True)
        self.ask_btn.setFixedHeight(40)
        self.ask_btn.setCursor(Qt.PointingHandCursor)
        self.ask_btn.setToolTip("Sorunu bütün videolarına sor")
        self.ask_note = QLabel(objectName="hint", wordWrap=True, textFormat=Qt.PlainText)
        self.model_btn = QPushButton(objectName="pick")
        self.model_btn.setFixedHeight(32)
        self.model_btn.setCursor(Qt.PointingHandCursor)
        self.model_btn.clicked.connect(self.model_action)
        self.search_box = QWidget()
        sb = QVBoxLayout(self.search_box)
        sb.setContentsMargins(24, 0, 24, 10)
        sb.setSpacing(6)
        for items in ((self.query, self.ask_btn), (self.ask_note, self.model_btn)):
            line = QHBoxLayout()
            line.setSpacing(8)
            line.addWidget(items[0], 1)
            line.addWidget(items[1])
            sb.addLayout(line)
        self._timer = QTimer(self, singleShot=True, interval=200)  # yazarken her tuşta aranmasın
        self._timer.timeout.connect(self._search)
        self.query.textChanged.connect(self._typed)
        self.query.returnPressed.connect(self._enter)
        self.ask_btn.clicked.connect(self._submit)

        self.found = QScrollArea(objectName="queue")
        self.found.setWidgetResizable(True)
        self.found.setFrameShape(QFrame.NoFrame)
        self.found.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        fb = QWidget(objectName="queueBody")
        self.found_col = QVBoxLayout(fb)
        self.found_col.setContentsMargins(24, 0, 18, 24)
        self.found_col.setSpacing(6)
        self.found.setWidget(fb)

        self.views = QStackedWidget()
        self.views.addWidget(self.scroll)
        self.views.addWidget(empty)
        self.views.addWidget(self.found)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.search_box)
        lay.addWidget(self.views, 1)
        self.set_ask("")

    def load(self, recs: list[dict], confirm: str | None = None) -> None:
        """recs: clean() çıktıları. confirm: satır içi silme onayı açık olan kayıt."""
        self.recs, self.confirm = recs, confirm if any(r["id"] == confirm for r in recs) else None
        self.count.setText(f"{len(recs)} {'kayıt' if any(r['live'] for r in recs) else 'video'}" if recs else "")
        self.search_box.setVisible(bool(recs))
        v = self.scroll.verticalScrollBar().value()
        while self.col.count():
            w = self.col.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for r in recs:
            self.col.addWidget(self._row(r))
        self.col.addStretch()
        self.scroll.verticalScrollBar().setValue(v)
        self._search()

    # ---------- arama ve soru ----------
    def _q(self) -> str:
        return self.query.text().strip()

    def _typed(self) -> None:
        self._sync_ask()
        if self._q():
            self._timer.start()
        else:
            self._search()  # boş kutu: liste hemen döner

    def _search(self) -> None:
        self._timer.stop()
        q = self._q()
        self.hits, self._search_err = [], ""
        if q and self.recs:
            try:
                from . import search

                known = {r["id"] for r in self.recs}
                self.hits = [h for h in search.find(q) if isinstance(h, dict) and h.get("id") in known]
            except Exception as e:
                self._search_err = f"Arama yapılamadı: {e}"[:300]
        self._render()

    def _enter(self) -> None:
        """Enter aramayı hemen yapar; yalnız "?" ile biten yazı soru sayılır (model çağrısı yavaş: yanlışlıkla başlamasın)."""
        if self._q().endswith("?"):
            self._submit()
        else:
            self._search()

    def _submit(self) -> None:
        if self.ask_btn.isEnabled():
            self._search()
            self.ask_all.emit(self._q())

    def set_ask(self, state: str, note: str = "", action: str = "") -> None:
        """state: "" sorulabilir | "run" yanıt hazırlanıyor | "block" şimdi sorulamaz (note nedenini söyler)."""
        self._ask_state, self._note = state, note
        self.model_btn.setText(action)
        self._sync_ask()

    def _sync_ask(self) -> None:
        q = self._q()
        other = self._ask_state == "run" and (not self.qa or self.qa["q"] != q)
        note = "Önceki soru yanıtlanıyor." if other else self._note
        self.ask_btn.setEnabled(self._ask_state == "" and bool(q))
        self.ask_note.setText(note)
        self.ask_note.setVisible(bool(q and note))
        self.model_btn.setVisible(bool(q and self.model_btn.text()))

    def begin_ask(self, q: str) -> None:
        self.qa = {"q": q, "state": "wait", "res": None}
        self._render()

    def answered(self, kind: str, val) -> None:
        if not self.qa or self.qa["state"] != "wait":
            return
        if kind == "ok" and isinstance(val, dict):
            srcs = [{"id": x.get("id"), "title": _txt(x.get("title")), "t": None if x.get("t") is None else max(_num(x["t"]), 0.0)}
                    for x in _list(val.get("sources")) if isinstance(x, dict)]
            self.qa.update(state="ok", res={"text": str(val.get("answer") or "").strip(), "sources": srcs, "found": bool(val.get("found"))})
        else:
            self.qa.update(state="err", res=str(val) if kind == "err" and val else "Yanıt alınamadı.")
        self._render()

    def _render(self) -> None:
        q = self._q()
        self._sync_ask()
        while self.found_col.count():
            w = self.found_col.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        if not (q and self.recs):
            return self.views.setCurrentIndex(0 if self.recs else 1)
        text = DetailPane._text
        answered = bool(self.qa) and self.qa["q"] == q  # yazı değişince eski yanıt görünmez
        if answered:
            self.found_col.addWidget(self._answer_card())
        groups: dict[str, list[dict]] = {}
        for h in self.hits:
            groups.setdefault(h["id"], []).append(h)
        if groups:
            n = len(self.hits)
            self.found_col.addWidget(text(f"{'İlk ' if n >= 50 else ''}{n} sonuç, {len(groups)} kayıtta", "hint"))
        elif self._search_err or not answered:  # tam soru cümlesi aramada çıkmayabilir: yanıtın altında "eşleşme yok" denmez
            self.found_col.addWidget(text(self._search_err or "Aramada eşleşme yok. Bunu soru olarak sormak için “Sor”a bas.", "hint"))
        titles = {r["id"]: r["title"] for r in self.recs}
        for rid, hits in groups.items():
            card, col = self._card()
            title = ElidedLabel("libTitle")
            title.set_full(titles[rid])
            op = row_btn("Aç", titles[rid])
            op.clicked.connect(lambda _=False, rid=rid: self.open_hit.emit(rid, None))
            head = QHBoxLayout()
            head.addWidget(title, 1)
            head.addWidget(op)
            col.addLayout(head)
            for h in hits:
                kind, t = h.get("kind"), h.get("t")
                if kind == "title":
                    continue  # başlık zaten kartın başında
                snippet = _txt(h.get("text"))
                col.addWidget(self._hit(rid, t, "Özet" if kind == "summary" else "" if t is None else fmt(t),
                                        f"Bölüm: {snippet}" if kind == "chapter" else snippet))
            self.found_col.addWidget(card)
        self.found_col.addStretch()
        self.views.setCurrentIndex(2)

    @staticmethod
    def _card() -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(objectName="queueRow")
        col = QVBoxLayout(card)
        col.setContentsMargins(14, 8, 8, 8)
        col.setSpacing(2)
        return card, col

    def _hit(self, rid: str, t, stamp: str, text: str) -> QPushButton:
        """Tıklanır tek satır: dakika + metin; tamamı ipucunda."""
        b = QPushButton(objectName="rowBtnMute")
        b.setFixedHeight(30)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(tip(text))
        b.setAccessibleName(f"{stamp} {text}".strip())
        b.clicked.connect(lambda _=False: self.open_hit.emit(rid, t))
        h = QHBoxLayout(b)
        h.setContentsMargins(0, 0, 6, 0)
        h.setSpacing(8)
        when = QLabel(stamp, objectName="mono", textFormat=Qt.PlainText)
        when.setFixedWidth(56)
        body = ElidedLabel("rowTitle")
        body.set_full(text)
        for w in (when, body):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        h.addWidget(when)
        h.addWidget(body, 1)
        return b

    def _answer_card(self) -> QFrame:
        card, col = self._card()
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(8)
        st, res, text = self.qa["state"], self.qa["res"], DetailPane._text
        col.addWidget(text(self.qa["q"], "askQ"))
        if st == "wait":
            col.addWidget(text("Yanıt hazırlanıyor… Bütün videolara bakıldığı için biraz sürebilir.", "hint"))
        elif st == "err":
            col.addWidget(text(res, rich=True))
            col.addWidget(text("Yeniden sorabilirsin.", "hint"))
        else:
            col.addWidget(text(res["text"], rich=True))
            titles = {r["id"]: r["title"] for r in self.recs}
            srcs = [s for s in res["sources"] if s["id"] in titles]  # silinen kayda bağlantı kalmasın
            if srcs:
                col.addWidget(QLabel("Dayandığı yerler", objectName="stepLbl", textFormat=Qt.PlainText))
            elif res["found"]:
                col.addWidget(text("Bu yanıt için dayanak gösterilemedi; videolardan kontrol et.", "hint"))
            for s in srcs:
                col.addWidget(self._hit(s["id"], s["t"], "" if s["t"] is None else fmt(s["t"]), titles[s["id"]]))
        return card

    def eventFilter(self, obj, e):
        """Arama kutusunda Esc yazıyı siler, sonra odağı bırakır."""
        if obj is self.query and e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
            if self.query.text():
                self.query.clear()
            else:
                self.setFocus()
            return True
        return super().eventFilter(obj, e)

    def _ask(self, rid: str | None) -> None:
        self.load(self.recs, rid)

    def _row(self, r: dict) -> QFrame:
        row = QFrame(objectName="queueRow")
        row.setFixedHeight(self.ROW_H)
        ok, asking, busy, live = r["status"] == "ok", r["id"] == self.confirm, r["id"] == self.busy_id, r["live"]
        title = ElidedLabel("libTitle")
        title.set_full(r["title"])
        head = QHBoxLayout()
        head.setSpacing(2)
        head.addWidget(title, 1)
        if asking:
            cancel = row_btn("Vazgeç", r["title"], "rowBtnMute")
            cancel.clicked.connect(lambda: self._ask(None))
            kill = row_btn("Kaydı sil", r["title"], "rowBtnDanger")
            kill.clicked.connect(lambda: self.delete.emit(r["id"]))
            head.addWidget(cancel)
            head.addWidget(kill)
        else:
            if r["status"] != "skipped" or retryable(r):
                first = row_btn("Özet" if ok else "Özet çıkar" if r["status"] == "skipped" else "Yeniden dene", r["title"])
                first.clicked.connect(lambda: self.open_summary.emit(r))
                head.addWidget(first)
            if live:  # video yok: İzle yerine yazı
                op = row_btn("Yazı", r["title"])
                op.clicked.connect(lambda: self.open_text.emit(r))
            else:
                op = row_btn("İzle", r["title"])
                found = video_exists(r)
                op.setEnabled(found)
                op.setToolTip("Videoyu altyazısıyla izle" if found else "Video bulunamadı")
                op.clicked.connect(lambda: self.open_video.emit(r))
            head.addWidget(op)
            rm = row_btn("Kaydı sil", r["title"], "rowBtnMute")
            rm.setEnabled(not busy)
            if busy:
                rm.setToolTip("Özet hazırlanırken silinemez")
            rm.clicked.connect(lambda: self._ask(r["id"]))
            head.addWidget(rm)
        meta = QHBoxLayout()
        meta.setSpacing(6)
        if asking:
            meta.addWidget(QLabel("Kaydın yazısı ve özeti silinir, geri alınamaz." if live else
                                  "Yalnız özet ve altyazı kaydı silinir. Videoya dokunulmaz.", objectName="libMeta", textFormat=Qt.PlainText))
        else:
            n = len(r["chapters"])
            bits = ["Canlı kayıt" if live else date_text(r["created"]), dur_text(r["duration"])] + ([f"{n} bölüm"] if ok and n else [])
            if r["status"] == "skipped":
                bits.append("Özet yok")
            meta.addWidget(QLabel(" · ".join(b for b in bits if b), objectName="libMeta", textFormat=Qt.PlainText))
            if busy or r["status"] == "failed":
                meta.addWidget(QLabel("·", objectName="libMeta"))
                meta.addWidget(QLabel("Özet hazırlanıyor…" if busy else "Özet çıkarılamadı", objectName="libMeta" if busy else "libErr", textFormat=Qt.PlainText))
        meta.addStretch()
        lay = QVBoxLayout(row)
        lay.setContentsMargins(14, 8, 8, 10)
        lay.setSpacing(4)
        lay.addLayout(head)
        mw = QHBoxLayout()
        mw.setContentsMargins(0, 0, 6, 0)
        mw.addWidget(MiniTimeline(r["chapters"] if ok else None))
        lay.addLayout(mw)
        lay.addSpacing(2)
        lay.addLayout(meta)
        return row
