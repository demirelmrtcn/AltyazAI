"""Özet ve Videolarım ekranları: zaman çizgisi, bölüm listesi, ayrıntı bölmesi, kayıt listesi (Taslak B).
Kayıtlar dış veridir (elle düzenlenmiş ya da eski sürümden olabilir): clean() eksik/bozuk alanı güvenli varsayılana çevirir; metinler düz metindir."""
import html
import math
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from .gui_widgets import ElidedLabel, tip

MONTHS = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
SIDE = 264  # sol bölme genişliği
STATUSES = ("ok", "failed", "skipped")
MEDIA_EXTS = frozenset(
    "mp4 mkv webm mov avi m4v ts m2ts mts flv wmv mpg mpeg 3gp ogv mp3 wav m4a aac flac ogg opus wma".split())
OFF_REASON = "Özet ayarı kapalı"  # pipeline._insights'ın ayar kapalıyken yazdığı neden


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
    return {"id": rid, "title": _txt(r.get("title")) or "Adsız video", "path": r["path"] if isinstance(r.get("path"), str) else "",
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
    """Özeti şimdi (yeniden) çıkarılabilir: başarısız, ya da ayar kapalıyken atlanmış. Kısa video ve şarkıda yok."""
    return r["status"] == "failed" or (r["status"] == "skipped" and r["reason"] == OFF_REASON)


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
    BAR, PAD, GAP, MINW = 22, 4, 2, 14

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

    def sizeHint(self, o, i):
        return QSize(o.rect.width(), 32)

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
        if time:
            mf = QFont("JetBrains Mono")
            mf.setPixelSize(12)
            p.setFont(mf)
            p.setPen(QColor(t["muted"]))
            p.drawText(QRectF(x, r.y(), self.tw, r.height()), Qt.AlignVCenter | Qt.AlignLeft, time)
            x += self.tw + 6
        f = QFont("Inter")
        f.setPixelSize(13)
        f.setWeight(QFont.Medium if (sel or not time) else QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(t["text"]))
        w = r.right() - 8 - x
        p.drawText(QRectF(x, r.y(), w, r.height()), Qt.AlignVCenter | Qt.AlignLeft, QFontMetrics(f).elidedText(title, Qt.ElideRight, int(w)))
        p.restore()


class ChapterList(QListWidget):
    """Genel özet + bölümler. Seçim tek; Yukarı/Aşağı gezer, Esc genel özete döner."""

    picked = Signal(object)

    def __init__(self):
        super().__init__(objectName="chapters")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setFixedWidth(SIDE)
        self.setMouseTracking(True)
        self.setAccessibleName("Bölüm listesi")
        self.currentRowChanged.connect(lambda r: r >= 0 and self.picked.emit(None if r == 0 else r - 1))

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
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 8, 16)
        lay.setSpacing(8)
        lay.addWidget(self.stepper)
        lay.addWidget(self.scroll, 1)

    def _clear(self) -> None:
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

    def show_chapter(self, r: dict, i: int) -> None:
        self._clear()
        c, n = r["chapters"][i], len(r["chapters"])
        self.v.addWidget(caption(f"BÖLÜM {i + 1} / {n}"))
        self.v.addWidget(self._text(c["title"], "stepTitle"))
        self.v.addWidget(QLabel(f'{fmt(c["start"])} – {fmt(c["end"])} · {dur_text(c["end"] - c["start"])}', objectName="mono", textFormat=Qt.PlainText))
        self.v.addSpacing(2)
        tw = 40 if r["duration"] < 3600 else 54
        for p in c["points"]:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(10)
            tl = QLabel(fmt(p["t"]), objectName="mono", textFormat=Qt.PlainText)
            tl.setFixedWidth(tw)
            tl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            tl.setContentsMargins(0, 3, 0, 0)
            h.addWidget(tl)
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
    retry = Signal()
    NARROW = 600  # bunun altında sol liste gizlenir, sağ bölmede adımlayıcı çıkar

    def __init__(self):
        super().__init__()
        self.rec: dict | None = None
        self.sel: int | None = None
        self.back_btn = icon_btn("Geri")
        self.back_btn.clicked.connect(self.back)
        self.title = ElidedLabel("h1s")
        self.open_btn = QPushButton("Videoyu aç", objectName="ghost")
        self.open_btn.setFixedHeight(40)
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_video)
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 24, 8)
        head.setSpacing(8)
        head.addWidget(self.back_btn)
        head.addWidget(self.title, 1)
        head.addWidget(self.open_btn)

        # görünüm 0: özet
        self.tl, self.lst, self.detail = Timeline(), ChapterList(), DetailPane()
        self.tl.picked.connect(self.pick)
        self.lst.picked.connect(self.pick)
        self.detail.step.connect(lambda d: self.pick(self._step(d)))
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
        panes.setContentsMargins(32, 14, 32, 24)
        panes.setSpacing(16)
        panes.addWidget(self.lst)
        panes.addWidget(self.detail, 1)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.chart)
        cl.addLayout(panes, 1)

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
        ml = QVBoxLayout(msg)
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

    def load(self, r: dict, sel: int | None = None, err: str = "") -> None:
        """r: clean() çıktısı. err: son yeniden denemenin hatası (kayıttaki nedenin yerine gösterilir)."""
        self.rec = r
        self.title.set_full(r["title"])
        ok = video_exists(r)
        self.open_btn.setEnabled(ok)
        self.open_btn.setToolTip("Videoyu sistem oynatıcısında açar" if ok else "Video bulunamadı")
        if r["status"] == "ok":
            self.views.setCurrentIndex(0)
            chs = r["chapters"]
            self.tl.load(chs)
            self.lst.load(chs, r["duration"] >= 3600)
            self.cap.setText(f"{len(chs)} BÖLÜM")
            self.end_lbl.setText(fmt(r["duration"]))
            self._mode()
            self.pick(sel if sel is not None and sel < len(chs) else None)
        else:
            self.views.setCurrentIndex(1)
            failed = r["status"] == "failed"
            self.msg_h.setText("Özet çıkarılamadı" if failed else "Bu videonun özeti yok")
            self.msg_t.setText(err or r["reason"] or ("Ayrıntı kaydedilmemiş." if failed else "Bu video için özet çıkarılmadı."))
            self.msg_n.setText("Altyazı videoya yine de eklendi.")
            self.retry_btn.setVisible(retryable(r))
            self.set_retry("")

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

    def pick(self, i: int | None) -> None:
        self.sel = i
        self.tl.sel = i
        self.tl.update()
        self.lst.set_sel(i)
        if i is None:
            self.detail.show_overview(self.rec)
        else:
            self.detail.show_chapter(self.rec, i)

    def _mode(self) -> None:
        """Bölüm yoksa çizgi ve liste yok; dar pencerede liste yerine adımlayıcı."""
        has = bool(self.rec and self.rec["chapters"])
        narrow = self.width() < self.NARROW
        self.chart.setVisible(has)
        self.lst.setVisible(has and not narrow)
        self.detail.stepper.setVisible(has and narrow)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._mode()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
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
    ROW_H = 86

    def __init__(self):
        super().__init__()
        self.recs: list[dict] = []
        self.confirm: str | None = None
        self.busy_id = ""  # özeti şimdi hazırlanan kayıt: silinemez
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

        self.views = QStackedWidget()
        self.views.addWidget(self.scroll)
        self.views.addWidget(empty)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.views, 1)

    def load(self, recs: list[dict], confirm: str | None = None) -> None:
        """recs: clean() çıktıları. confirm: satır içi silme onayı açık olan kayıt."""
        self.recs, self.confirm = recs, confirm if any(r["id"] == confirm for r in recs) else None
        self.count.setText(f"{len(recs)} video" if recs else "")
        self.views.setCurrentIndex(0 if recs else 1)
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

    def _ask(self, rid: str | None) -> None:
        self.load(self.recs, rid)

    def _row(self, r: dict) -> QFrame:
        row = QFrame(objectName="queueRow")
        row.setFixedHeight(self.ROW_H)
        ok, asking, busy = r["status"] == "ok", r["id"] == self.confirm, r["id"] == self.busy_id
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
            op = row_btn("Videoyu aç", r["title"])
            found = video_exists(r)
            op.setEnabled(found)
            op.setToolTip("Videoyu sistem oynatıcısında açar" if found else "Video bulunamadı")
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
            meta.addWidget(QLabel("Yalnız özet ve altyazı kaydı silinir. Videoya dokunulmaz.", objectName="libMeta", textFormat=Qt.PlainText))
        else:
            n = len(r["chapters"])
            bits = [date_text(r["created"]), dur_text(r["duration"])] + ([f"{n} bölüm"] if ok and n else [])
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
