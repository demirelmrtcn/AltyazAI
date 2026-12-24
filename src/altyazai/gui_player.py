"""Uygulama içi oynatıcı: video, altında altyazı, satır listesi ve Türkçe düzeltme.
Altyazıyı Qt çizmez, biz çizeriz. Kayıttaki satırlar dış veridir: rows() eksik/bozuk olanı atar, asıl sırasını saklar."""
import time
from bisect import bisect_right

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaFormat, QMediaMetaData, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSlider, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from . import gui_theme as theme
from . import library, subtitles
from .gui_summary import _num, _txt, alpha, caption, fmt, icon_btn
from .gui_widgets import ElidedLabel, Segmented

NARROW = 860  # bunun altında satır listesi gizlenir
SCROLL_HOLD = 5.0  # sn: kullanıcı listeyi kaydırınca kendiliğinden kaydırma bu kadar bekler
BLACK_MS = 2000  # bu kadar ilerleyip hiç kare gelmediyse görüntü çözülemiyor demektir
SPEEDS = (("0,75×", 0.75), ("1×", 1.0), ("1,25×", 1.25), ("1,5×", 1.5), ("2×", 2.0))
NO_PICTURE = ("Bu bilgisayar videonun görüntü biçimini{} uygulama içinde oynatamıyor. "
              "Ses ve altyazı çalışır; görüntü için sistem oynatıcısını kullan.")
BROKEN = "Video uygulama içinde oynatılamadı. Sistem oynatıcısında açmayı dene."
AUDIO_ONLY = "Bu dosyada görüntü yok, yalnız ses."
WRITING = "Düzeltmeler videoya yazılıyor…"


def rows(segments) -> list[tuple[int, list]]:
    """Kayıttaki [[başlangıç, bitiş, en, tr], ...] -> [(asıl sıra, satır)]; bozuk satır atlanır."""
    out = []
    for i, s in enumerate(segments if isinstance(segments, list) else []):
        if not isinstance(s, (list, tuple)) or len(s) < 4:
            continue
        a, b = _num(s[0], -1), _num(s[1], -1)
        en, tr = (x if isinstance(x, str) else "" for x in s[2:4])
        if 0 <= a < b and (en.strip() or tr.strip()):
            out.append((i, [a, b, en, tr]))
    return out


def cue_text(cues: list, starts: list[float], t: float) -> str:
    """t anında ekranda duracak altyazı; boşlukta "". cues başlangıca göre sıralı."""
    k = bisect_right(starts, t) - 1
    return cues[k][2] if k >= 0 and t < cues[k][1] else ""


class SeekSlider(QSlider):
    """Tıklanan yere atlar (Qt'nin sayfa adımı yerine)."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(20)

    def _go(self, x: float) -> None:
        v = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), round(x) - 7, max(self.width() - 14, 1))
        self.setValue(v)
        self.sliderMoved.emit(v)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self._go(e.position().x())

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self._go(e.position().x())

    def mouseReleaseEvent(self, e):
        self.setSliderDown(False)


class LineDelegate(QStyledItemDelegate):
    """Zaman + Türkçe metin (iki dilde altında İngilizce). UserRole: (zaman, tr, en)."""

    def __init__(self, view):
        super().__init__(view)
        self.view, self.dual, self.tw = view, False, 44
        self.mono, self.tr, self.en = QFont("JetBrains Mono"), QFont("Inter"), QFont("Inter")
        self.mono.setPixelSize(12)
        self.tr.setPixelSize(14)
        self.en.setPixelSize(13)

    def _heights(self, idx, width: int) -> tuple[int, int, int]:
        _, tr, en = idx.data(Qt.UserRole)
        w = max(width - 2 - 10 - self.tw - 8 - 8, 40)

        def h(font, text):
            return QFontMetrics(font).boundingRect(QRect(0, 0, w, 100000), Qt.TextWordWrap, text).height()

        return w, h(self.tr, tr), h(self.en, en) if self.dual and en else 0

    def sizeHint(self, o, idx):
        width = self.view.viewport().width()
        _, a, b = self._heights(idx, width)
        return QSize(width, a + (b + 3 if b else 0) + 18)

    def paint(self, p, o, idx):
        t = theme.CUR["t"]
        stamp, tr, en = idx.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = o.rect.adjusted(1, 1, -1, -1)
        if o.state & QStyle.State_Selected:
            p.setBrush(alpha(t["bar"], 0.14))
            p.setPen(QPen(QColor(t["focus"]), 1))
            p.drawRoundedRect(r, 9, 9)
        elif o.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["hover"]))
            p.drawRoundedRect(r, 9, 9)
        w, a, b = self._heights(idx, o.rect.width())
        p.setFont(self.mono)
        p.setPen(QColor(t["muted"]))
        p.drawText(QRect(r.x() + 10, r.y() + 8, self.tw, 18), Qt.AlignVCenter | Qt.AlignLeft, stamp)
        x = r.x() + 10 + self.tw + 8
        p.setFont(self.tr)
        p.setPen(QColor(t["text"]))
        p.drawText(QRect(x, r.y() + 8, w, a), Qt.TextWordWrap, tr)
        if b:
            p.setFont(self.en)
            p.setPen(QColor(t["muted"]))
            p.drawText(QRect(x, r.y() + 11 + a, w, b), Qt.TextWordWrap, en)
        p.restore()


class LineList(QListWidget):
    """Satır listesi: satır başına widget yok. Kullanıcı kaydırınca kendiliğinden kaydırma bir süre durur."""

    def __init__(self):
        super().__init__(objectName="chapters")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setAccessibleName("Altyazı satırları")
        self.line = LineDelegate(self)
        self.setItemDelegate(self.line)
        self.hold = 0.0
        self.verticalScrollBar().actionTriggered.connect(lambda _: self.touched())

    def touched(self) -> None:
        self.hold = time.monotonic() + SCROLL_HOLD

    def wheelEvent(self, e):
        self.touched()
        super().wheelEvent(e)

    def follow(self, row: int) -> None:
        """Oynayan satırı vurgular; kullanıcı az önce kaydırmadıysa ortaya getirir."""
        v = self.verticalScrollBar().value()
        self.setCurrentRow(row)  # Qt burada kendisi de kaydırır: bekleme sürüyorsa geri al
        if time.monotonic() < self.hold:
            self.verticalScrollBar().setValue(v)
        elif row >= 0:
            self.scrollToItem(self.item(row), QListWidget.PositionAtCenter)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.scheduleDelayedItemsLayout()


class PlayerPage(QWidget):
    back = Signal()
    open_system = Signal()
    write = Signal()

    def __init__(self):
        super().__init__()
        self.rec: dict | None = None  # clean() çıktısı
        self.rows: list[tuple[int, list]] = []  # başlangıca göre sıralı
        self.starts: list[float] = []
        self.cues = {"tr": ([], []), "en": ([], [])}
        self.mode = 0  # 0 Türkçe, 1 İki dil, 2 Kapalı
        self.pending = False
        self.writing_id = ""
        self._edit_row: int | None = None
        self._write_note = self._edit_note = self._error = ""
        self._pos = 0.0
        self._seek: int | None = None  # medya yüklenince gidilecek yer (ms)
        self._play = True
        self._base: int | None = None  # görüntüsüz ilerlemenin ölçüldüğü başlangıç
        self._frame = False
        self._full = False
        self._was_max = False
        self.setFocusPolicy(Qt.ClickFocus)

        self.back_btn = icon_btn("Geri")
        self.back_btn.clicked.connect(self.back)
        self.title = ElidedLabel("h1s")
        self.sys_btn = QPushButton("Sistem oynatıcısında aç", objectName="ghost")
        self.sys_btn.clicked.connect(self._system)
        self.head = QWidget()
        h = QHBoxLayout(self.head)
        h.setContentsMargins(24, 18, 24, 8)
        h.setSpacing(8)
        h.addWidget(self.back_btn)
        h.addWidget(self.title, 1)
        h.addWidget(self.sys_btn)

        self.bar_lbl = QLabel(objectName="detail", wordWrap=True, textFormat=Qt.PlainText)
        self.write_btn = QPushButton("Videoya yaz", objectName="primary")
        self.write_btn.clicked.connect(self.write)
        self.bar = QFrame(objectName="card")
        b = QHBoxLayout(self.bar)
        b.setContentsMargins(18, 6, 6, 6)
        b.addWidget(self.bar_lbl, 1)
        b.addWidget(self.write_btn)
        self.bar_box = QWidget()
        bb = QVBoxLayout(self.bar_box)
        bb.setContentsMargins(24, 0, 24, 8)
        bb.addWidget(self.bar)

        # ---- sol: görüntü, altyazı, denetimler
        self.video = QVideoWidget()
        self.video.setMinimumHeight(180)
        self.notice = QLabel(objectName="notice", alignment=Qt.AlignCenter, wordWrap=True, textFormat=Qt.PlainText)
        self.notice.setMinimumHeight(180)
        self.screen_box = QStackedWidget()
        self.screen_box.addWidget(self.video)
        self.screen_box.addWidget(self.notice)
        self.sub_tr = QLabel(objectName="subTr", alignment=Qt.AlignCenter, wordWrap=True, textFormat=Qt.PlainText)
        self.sub_en = QLabel(objectName="subEn", alignment=Qt.AlignCenter, wordWrap=True, textFormat=Qt.PlainText)
        self.sub_box = QFrame(objectName="subPanel")
        sv = QVBoxLayout(self.sub_box)
        sv.setContentsMargins(12, 6, 12, 6)
        sv.setSpacing(2)
        sv.addStretch()
        sv.addWidget(self.sub_tr)
        sv.addWidget(self.sub_en)
        sv.addStretch()
        self.sub_box.setFixedHeight(112)

        self.seek = SeekSlider()
        self.seek.setAccessibleName("Videoda konum")
        self.seek.sliderMoved.connect(self.seek_ms)
        self.play_btn = icon_btn("Oynat / duraklat (Boşluk)")
        self.play_btn.setObjectName("playBtn")
        self.back10 = icon_btn("10 saniye geri", 40)
        self.fwd10 = icon_btn("10 saniye ileri", 40)
        self.full_btn = icon_btn("Tam ekran (F)", 40)
        self.play_btn.clicked.connect(self.toggle_play)
        self.back10.clicked.connect(lambda: self.skip(-10))
        self.fwd10.clicked.connect(lambda: self.skip(10))
        self.full_btn.clicked.connect(self.toggle_full)
        self.time_lbl = QLabel(objectName="mono", textFormat=Qt.PlainText)
        self.vol_icon = QLabel()
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(100)
        self.vol.setFixedSize(88, 20)
        self.vol.setAccessibleName("Ses düzeyi")
        self.vol.setToolTip("Ses düzeyi (Yukarı / Aşağı)")
        self.seg = Segmented(["Türkçe", "İki dil", "Kapalı"], small=True)
        self.seg.setFixedWidth(204)
        self.seg.setAccessibleName("Altyazı")
        self.seg.changed.connect(self.set_mode)
        self.speed = QComboBox()
        for text, v in SPEEDS:
            self.speed.addItem(text, v)
        self.speed.setCurrentIndex(1)
        self.speed.setFixedSize(76, 40)
        self.speed.setAccessibleName("Oynatma hızı")
        self.speed.setToolTip("Oynatma hızı")
        self.edit_btn = QPushButton("Düzelt", objectName="ghost")
        self.edit_btn.clicked.connect(self.start_edit)
        for w in (self.play_btn, self.back10, self.fwd10, self.full_btn, self.vol, self.speed, self.edit_btn, *self.seg.group.buttons()):
            w.setFocusPolicy(Qt.TabFocus)  # fareyle tıklama kısayolları çalmasın
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        for w in (self.play_btn, self.back10, self.fwd10):
            row1.addWidget(w)
        row1.addSpacing(8)
        row1.addWidget(self.time_lbl)
        row1.addStretch()
        for w in (self.vol_icon, self.vol, self.full_btn):
            row1.addWidget(w)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(self.seg)
        row2.addWidget(self.speed)
        row2.addStretch()
        row2.addWidget(self.edit_btn)
        self.controls = QWidget()
        cv = QVBoxLayout(self.controls)
        cv.setContentsMargins(0, 8, 0, 0)
        cv.setSpacing(6)
        cv.addWidget(self.seek)
        cv.addLayout(row1)
        cv.addLayout(row2)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(self.screen_box, 1)
        left.addWidget(self.sub_box)
        left.addWidget(self.controls)

        # ---- sağ: satırlar / düzeltme
        self.lst = LineList()
        self.lst.itemClicked.connect(self._chosen)
        self.lst.itemActivated.connect(self._chosen)
        self.empty = QLabel("Bu videonun altyazı satırları kayıtta yok.", objectName="hint",
                            alignment=Qt.AlignCenter, wordWrap=True)
        self.lines = QStackedWidget()
        self.lines.addWidget(self.lst)
        self.lines.addWidget(self.empty)

        self.ed_time = QLabel(objectName="mono", textFormat=Qt.PlainText)
        self.ed_en = QPlainTextEdit(objectName="edSource", readOnly=True)
        self.ed_en.setAccessibleName("İngilizce kaynak metin")
        self.ed_tr = QPlainTextEdit(objectName="edText", tabChangesFocus=True)
        self.ed_tr.setAccessibleName("Türkçe metin")
        self.ed_err = QLabel(objectName="libErr", wordWrap=True, textFormat=Qt.PlainText)
        self.cancel_btn = QPushButton("Vazgeç", objectName="ghost")
        self.save_btn = QPushButton("Kaydet", objectName="primary")
        self.cancel_btn.clicked.connect(self.close_edit)
        self.save_btn.clicked.connect(self.save_edit)
        self.ed_tr.textChanged.connect(lambda: self.save_btn.setEnabled(bool(self.ed_tr.toPlainText().strip())))
        editor = QWidget()
        ev = QVBoxLayout(editor)
        ev.setContentsMargins(6, 6, 6, 6)
        ev.setSpacing(8)
        ev.addWidget(caption("SATIRI DÜZELT"))
        ev.addWidget(self.ed_time)
        ev.addWidget(QLabel("İngilizce", objectName="field"))
        ev.addWidget(self.ed_en, 2)
        ev.addWidget(QLabel("Türkçe", objectName="field"))
        ev.addWidget(self.ed_tr, 3)
        ev.addWidget(self.ed_err)
        foot = QHBoxLayout()
        foot.addStretch()
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.save_btn)
        ev.addLayout(foot)
        ev.addStretch(1)

        self.side = QFrame(objectName="card")
        self.side_views = QStackedWidget()
        self.side_views.addWidget(self.lines)
        self.side_views.addWidget(editor)
        sl = QVBoxLayout(self.side)
        sl.setContentsMargins(8, 8, 6, 8)
        sl.addWidget(self.side_views)

        for w in (self.sys_btn, self.write_btn, self.save_btn, self.cancel_btn, self.edit_btn):
            w.setFixedHeight(40)
            w.setCursor(Qt.PointingHandCursor)

        self.body = QHBoxLayout()
        self.body.setSpacing(16)
        self.body.addLayout(left, 1)
        self.body.addWidget(self.side)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.head)
        lay.addWidget(self.bar_box)
        lay.addLayout(self.body, 1)

        self.audio = QAudioOutput(self)
        self.vol.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.speed.currentIndexChanged.connect(lambda _: self.player.setPlaybackRate(self.speed.currentData()))
        self.player.positionChanged.connect(self._tick)
        self.player.durationChanged.connect(lambda _: self._times())
        self.player.playbackStateChanged.connect(lambda _: self._play_icon())
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(lambda *_: self._fail())
        self.player.tracksChanged.connect(lambda: self.player.setActiveSubtitleTrack(-1))
        self.video.videoSink().videoFrameChanged.connect(self._got_frame)
        self._layout()

    # ---------- kayıt ve medya ----------
    def load(self, r: dict, at: float | None = None) -> None:
        """r: clean() çıktısı, at: başlanacak saniye. Video yolu çağıran tarafından denetlenmiş olmalı."""
        self.release()
        self.close_edit()
        self.rec = r
        self.title.set_full(r["title"])
        raw = library.load(r["id"]) or {}
        self.pending = bool(raw.get("edits_pending"))
        self._error = ""
        self.lst.hold = 0.0
        self.lst.line.tw = 56 if r["duration"] >= 3600 else 44
        self._set_rows(raw.get("segments"))
        self._open_source(int((at or 0) * 1000), play=True)
        self._sync_bar()

    def _open_source(self, ms: int, play: bool) -> None:
        self._frame, self._base = False, None
        self._seek, self._play = ms, play
        self._show_picture()
        self._tick(ms)
        if self.rec["id"] == self.writing_id:  # dosya değiştiriliyor: açılırsa Windows yazdırmaz
            return self._show_picture(WRITING)
        self.player.setSource(QUrl.fromLocalFile(self.rec["path"]))
        self.player.setPlaybackRate(self.speed.currentData())

    def release(self) -> None:
        """Dosyayı bırakır (Windows açık dosyanın üstüne yazdırmaz)."""
        self._seek = None
        self.player.stop()
        self.player.setSource(QUrl())

    def _status(self, status) -> None:
        if status == QMediaPlayer.InvalidMedia:
            return self._fail()
        if status not in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) or self._seek is None:
            return
        ms, self._seek = self._seek, None
        self.player.setActiveSubtitleTrack(-1)
        if not self.player.hasVideo():
            self._show_picture(AUDIO_ONLY)
        self.player.setPosition(ms)
        self.player.play() if self._play else self.player.pause()

    def _fail(self) -> None:
        self._show_picture(BROKEN)

    def _show_picture(self, note: str = "") -> None:
        self.notice.setText(note)
        self.screen_box.setCurrentIndex(1 if note else 0)

    def _got_frame(self, frame) -> None:
        if not self._frame and frame.isValid():
            self._frame = True
            if self.screen_box.currentIndex():  # geç gelen ilk kare: uyarıyı kaldır
                self._show_picture()

    def _check_black(self, ms: int) -> None:
        if (self._frame or self.screen_box.currentIndex() or self.player.playbackState() != QMediaPlayer.PlayingState
                or not self.player.hasVideo()):
            return
        if self._base is None or ms < self._base:
            self._base = ms
        elif ms - self._base >= BLACK_MS:
            codec = self.player.metaData().value(QMediaMetaData.Key.VideoCodec)
            self._show_picture(NO_PICTURE.format(" (AV1)" if codec == QMediaFormat.VideoCodec.AV1 else ""))

    # ---------- satırlar ----------
    def _set_rows(self, segments) -> None:
        good = rows(segments)
        for lang in ("tr", "en"):
            cs = sorted(subtitles.cues([s for _, s in good], lang), key=lambda c: c[0]) if good else []
            self.cues[lang] = (cs, [c[0] for c in cs])
        self.rows = sorted(good, key=lambda x: x[1][0])
        self.starts = [s[0] for _, s in self.rows]
        v = self.lst.verticalScrollBar().value()
        self.lst.clear()
        for _, (a, _, en, tr) in self.rows:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, (fmt(a), _txt(tr) or _txt(en), _txt(en) if _txt(tr) else ""))
            it.setData(Qt.AccessibleTextRole, f"{fmt(a)} {_txt(tr) or _txt(en)}")
            self.lst.addItem(it)
        self.lst.verticalScrollBar().setValue(v)
        self.lines.setCurrentIndex(0 if self.rows else 1)
        self.edit_btn.setEnabled(bool(self.rows) and not self._edit_note)

    def _row_at(self, t: float) -> int:
        return bisect_right(self.starts, t + 0.05) - 1

    def set_mode(self, mode: int) -> None:
        self.mode = mode
        self.seg.set_index(mode)
        self.lst.line.dual = mode == 1
        self.lst.scheduleDelayedItemsLayout()
        self.lst.viewport().update()
        self._subs()

    def _subs(self) -> None:
        t = self._pos + 0.02
        self.sub_tr.setText(cue_text(*self.cues["tr"], t) if self.mode != 2 else "")
        self.sub_en.setText(cue_text(*self.cues["en"], t) if self.mode == 1 else "")
        self.sub_tr.setVisible(bool(self.sub_tr.text()))
        self.sub_en.setVisible(bool(self.sub_en.text()))

    # ---------- oynatma ----------
    def _duration(self) -> int:
        return self.player.duration() or int((self.rec["duration"] if self.rec else 0) * 1000)

    def _tick(self, ms: int) -> None:
        if self._seek is not None and ms != self._seek:  # yüklenirken gelen 0 konumu hedefi ezmesin
            return
        self._pos = ms / 1000
        self._subs()
        row = self._row_at(self._pos)
        if row != self.lst.currentRow() and self._edit_row is None:
            self.lst.follow(row)
        self._times()
        self._check_black(ms)

    def _times(self) -> None:
        d = self._duration()
        self.seek.setRange(0, d)
        if not self.seek.isSliderDown():
            self.seek.setValue(int(self._pos * 1000))
        self.time_lbl.setText(f"{fmt(self._pos)} / {fmt(d / 1000)}")

    def seek_ms(self, ms: int) -> None:
        ms = max(0, min(ms, self._duration() or ms))
        self._base = None
        if self._seek is not None:  # henüz yükleniyor
            self._seek = ms
        self.player.setPosition(ms)
        self._tick(ms)

    def skip(self, sec: float) -> None:
        self.seek_ms(int((self._pos + sec) * 1000))

    def toggle_play(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _play_icon(self) -> None:
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        self.play_btn.setIcon(theme.icon("pause" if playing else "play", theme.CUR["t"]["primary_text"]))

    def _system(self) -> None:
        self.player.pause()
        self.open_system.emit()

    def _chosen(self, it: QListWidgetItem) -> None:
        row = self.lst.row(it)
        if self._edit_row is not None and row != self._edit_row:
            if not self.confirm_discard():
                return self.lst.setCurrentRow(self._edit_row)
            self._edit(row)
        self.lst.hold = 0.0
        self.seek_ms(round(self.starts[row] * 1000))
        self.lst.setCurrentRow(row)

    # ---------- düzeltme ----------
    def start_edit(self) -> None:
        if self._edit_row is not None or not self.rows or not self.edit_btn.isEnabled():
            return
        if self._full:
            self.toggle_full()
        self.player.pause()
        self._edit(max(self._row_at(self._pos), 0))
        self.ed_tr.setFocus()

    def _edit(self, row: int) -> None:
        a, b, en, tr = self.rows[row][1]
        self._edit_row = row
        self.lst.setCurrentRow(row)
        self.ed_time.setText(f"{fmt(a)} – {fmt(b)}")
        self.ed_en.setPlainText(en)
        self.ed_tr.setPlainText(tr)
        self.ed_err.setText("")
        self.ed_err.hide()
        self.side_views.setCurrentIndex(1)
        self._layout()

    def dirty(self) -> bool:
        return self._edit_row is not None and self.ed_tr.toPlainText() != self.rows[self._edit_row][1][3]

    def confirm_discard(self) -> bool:
        """Kaydedilmemiş yazı varsa sorar; True: devam edilebilir (düzeltici kapanır)."""
        if self.dirty() and QMessageBox.question(
                self, "AltyazAI", "Düzeltme kaydedilmedi. Yazdıkların silinsin mi?") != QMessageBox.Yes:
            return False
        self.close_edit()
        return True

    def close_edit(self) -> None:
        if self._edit_row is None:
            return
        self._edit_row = None
        self.side_views.setCurrentIndex(0)
        self.setFocus()
        self._layout()

    def save_edit(self) -> None:
        if self._edit_row is None or not self.save_btn.isEnabled():
            return
        index, seg = self.rows[self._edit_row]
        text = " ".join(self.ed_tr.toPlainText().split())
        if text != " ".join(seg[3].split()):
            try:
                from . import edits

                rec = edits.edit_segment(self.rec["id"], index, text)
            except Exception as e:  # yazı kutuda kalır
                self.ed_err.setText(str(e) or type(e).__name__)
                return self.ed_err.show()
            self.pending = bool(rec.get("edits_pending"))
            self._error = ""
            self.close_edit()
            self._set_rows(rec.get("segments"))
            self.lst.follow(self._row_at(self._pos))
            self._subs()
            self._sync_bar()
        else:
            self.close_edit()

    # ---------- videoya yazma ----------
    def set_block(self, write_note: str, edit_note: str) -> None:
        """Ana pencere: şimdi videoya yazılamıyorsa / düzeltilemiyorsa nedeni ("" serbest)."""
        self._write_note, self._edit_note = write_note, edit_note
        self.edit_btn.setEnabled(bool(self.rows) and not edit_note)
        self.edit_btn.setToolTip(edit_note or "Bu satırın Türkçesini düzelt (E)")
        self._sync_bar()

    def _sync_bar(self) -> None:
        busy = bool(self.rec) and self.rec["id"] == self.writing_id
        self.bar_box.setVisible((self.pending or busy) and not self._full)
        note = "" if busy else self._error or self._write_note
        text = WRITING if busy else "Düzeltmeler videoya henüz yazılmadı"
        self.bar_lbl.setText(f"{text}\n{note}" if note else text)
        self.write_btn.setEnabled(not busy and not self._write_note)
        self.write_btn.setToolTip(self._write_note)
        self.sys_btn.setEnabled(not busy)

    def begin_write(self) -> None:
        """Dosyayı bırakır; konum (_pos) write_done'da geri yüklenir."""
        ms = int(self._pos * 1000)
        self.close_edit()
        self.writing_id, self._error = self.rec["id"], ""
        self.release()
        self._tick(ms)  # bırakırken oynatıcı 0 bildirir
        self._show_picture(WRITING)
        self._sync_bar()

    def write_done(self, rec_id: str, error: str, visible: bool) -> None:
        ms, self.writing_id = int(self._pos * 1000), ""
        if not self.rec or self.rec["id"] != rec_id:
            return self._sync_bar()
        raw = library.load(rec_id) or {}
        self.pending = bool(error) or bool(raw.get("edits_pending"))
        self._error = error
        self._set_rows(raw.get("segments"))
        if visible:
            self._open_source(ms, play=False)
        self._sync_bar()

    # ---------- görünüm, tam ekran, tuşlar ----------
    def apply_theme(self, t: dict) -> None:
        for b, name in ((self.back_btn, "chevron-left"), (self.back10, "back10"), (self.fwd10, "fwd10")):
            b.setIcon(theme.icon(name, t["muted"], 24 if "10" in name else 20))
            b.setIconSize(QSize(24, 24) if "10" in name else QSize(20, 20))
        self.full_btn.setIcon(theme.icon("shrink" if self._full else "expand", t["muted"]))
        self.vol_icon.setPixmap(theme.icon("volume", t["muted"], 18).pixmap(18, 18))
        self._play_icon()
        self.lst.viewport().update()

    def toggle_full(self) -> None:
        w = self.window()
        self._full = not self._full
        if self._full:
            if not self.dirty():
                self.close_edit()
            self._was_max = w.isMaximized()
        self.head.setVisible(not self._full)
        self._layout()
        self._sync_bar()
        self.apply_theme(theme.CUR["t"])
        if self._full:
            w.showFullScreen()
        else:
            w.showMaximized() if self._was_max else w.showNormal()

    def leave(self) -> bool:
        """Sayfadan çıkış: onay, tam ekrandan dönüş, dosyayı bırakma."""
        if not self.confirm_discard():
            return False
        if self._full:
            self.toggle_full()
        self.release()
        return True

    def _layout(self) -> None:
        editing = self._edit_row is not None
        full = self._full
        self.side.setVisible(not full and (editing or self.width() >= NARROW))
        tight = editing and self.width() < NARROW  # dar pencerede düzeltirken ses çubuğu sığmaz
        self.vol.setVisible(not tight)
        self.vol_icon.setVisible(not tight)
        self.side.setFixedWidth(max(280, min(420, self.width() * 34 // 100)))
        m = 0 if full else 24
        self.body.setContentsMargins(m, 0, m, 0 if full else 18)
        self.controls.layout().setContentsMargins(12 if full else 0, 8, 12 if full else 0, 8 if full else 0)
        self.sub_box.setFixedHeight(168 if full else 112)
        for lb in (self.sub_tr, self.sub_en):
            if lb.property("full") != full:
                lb.setProperty("full", full)
                lb.style().unpolish(lb)
                lb.style().polish(lb)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout()

    def showEvent(self, e):
        super().showEvent(e)
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, e):
        super().hideEvent(e)
        QApplication.instance().removeEventFilter(self)

    def eventFilter(self, obj, e):
        """Kısayollar odak hangi parçada olursa olsun çalışır; yazı kutusunda çalışmaz."""
        if e.type() != QEvent.KeyPress or not isinstance(obj, QWidget) or not (obj is self.window() or obj.window() is self.window()):
            return False
        if e.modifiers() & ~Qt.KeypadModifier:
            return False
        k, focus = e.key(), QApplication.focusWidget()
        if focus in (self.ed_tr, self.ed_en):
            if k != Qt.Key_Escape:
                return False
            self.confirm_discard()
            return True
        if k == Qt.Key_Space:
            if isinstance(focus, QAbstractButton):  # klavyeyle odaklanan düğme kendi işini yapsın
                return False
            self.toggle_play()
        elif k in (Qt.Key_Left, Qt.Key_Right):
            self.skip(-5 if k == Qt.Key_Left else 5)
        elif k in (Qt.Key_Up, Qt.Key_Down):
            self.vol.setValue(self.vol.value() + (5 if k == Qt.Key_Up else -5))
        elif k == Qt.Key_F:
            self.toggle_full()
        elif k == Qt.Key_E:
            self.start_edit()
        elif k == Qt.Key_Escape:
            if self._full:
                self.toggle_full()
            else:
                self.back.emit()
        else:
            return False
        return True
