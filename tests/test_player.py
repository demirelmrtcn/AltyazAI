"""Oynatıcı testleri: sahte medya oynatıcısı ve sahte edits, offscreen Qt."""
import sys
import threading
import types

import pytest
from PySide6.QtCore import QObject, QUrl, Qt, Signal
from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData, QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton

import altyazai
from altyazai import gui, gui_player, library
from test_gui import btns, env, mkrec, settle, wait_until  # noqa: F401

SEGS = [[1.0, 4.0, "Hello there.", "Merhaba."], [10.0, 14.0, "Second line.", "İkinci satır."], [70.0, 75.0, "Third.", "Üçüncü."]]


class FakePlayer(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playbackStateChanged = Signal(object)
    mediaStatusChanged = Signal(object)
    errorOccurred = Signal(object, str)
    tracksChanged = Signal()
    log: list = []

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pos, self.url, self.state, self.video, self.codec = 0, QUrl(), QMediaPlayer.StoppedState, True, None

    def setAudioOutput(self, a): pass
    def setVideoOutput(self, v): pass
    def setActiveSubtitleTrack(self, i): pass
    def setPlaybackRate(self, r): pass
    def hasVideo(self): return self.video
    def duration(self): return 0
    def position(self): return self.pos
    def playbackState(self): return self.state

    def metaData(self):
        m = QMediaMetaData()
        if self.codec is not None:
            m.insert(QMediaMetaData.Key.VideoCodec, self.codec)
        return m

    def setSource(self, url):
        self.url = url
        FakePlayer.log.append("open" if url.isValid() else "release")

    def stop(self): self.state = QMediaPlayer.StoppedState

    def play(self):
        self.state = QMediaPlayer.PlayingState
        self.playbackStateChanged.emit(self.state)

    def pause(self):
        self.state = QMediaPlayer.PausedState
        self.playbackStateChanged.emit(self.state)

    def setPosition(self, ms):
        self.pos = ms
        self.positionChanged.emit(ms)

    def load_done(self):
        self.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)


class Edits:
    def __init__(self):
        self.calls, self.err, self.apply_err, self.gate = [], None, None, threading.Event()

    def edit_segment(self, rid, index, text):
        if self.err:
            raise RuntimeError(self.err)
        self.calls.append((rid, index, text))
        rec = library.load(rid)
        rec["segments"][index][3] = text
        rec["edits_pending"] = True
        library.save(rec)
        return rec

    def apply_edits(self, rid):
        FakePlayer.log.append("write")
        assert self.gate.wait(5)
        if self.apply_err:
            raise RuntimeError(self.apply_err)
        rec = library.load(rid) | {"edits_pending": False}
        library.save(rec)
        return rec


@pytest.fixture
def play(env, monkeypatch):  # noqa: F811
    FakePlayer.log = []
    monkeypatch.setattr(gui_player, "QMediaPlayer", FakePlayer)
    for name in ("PlayingState", "PausedState", "StoppedState", "LoadedMedia", "BufferedMedia", "InvalidMedia"):
        monkeypatch.setattr(FakePlayer, name, getattr(QMediaPlayer, name), raising=False)
    e = Edits()
    mod = types.ModuleType("altyazai.edits")
    mod.edit_segment, mod.apply_edits = e.edit_segment, e.apply_edits
    monkeypatch.setitem(sys.modules, "altyazai.edits", mod)
    monkeypatch.setattr(altyazai, "edits", mod, raising=False)
    video = env.tmp / "v.mkv"
    video.write_bytes(b"0")

    def start(at=None, segments=SEGS, frm=gui.PAGE_LIBRARY, **kw):
        library.save(mkrec(path=str(video), segments=segments, **kw))
        env.win._show_page(frm)
        env.win._open_video(gui.clean(library.load("r1")), at)
        p = env.win.player_page
        p.player.load_done()
        settle()
        return p

    env.start, env.edits, env.video = start, e, video
    yield env
    e.gate.set()


def row_click(p, row):
    r = p.lst.visualItemRect(p.lst.item(row))
    QTest.mouseClick(p.lst.viewport(), Qt.LeftButton, pos=r.center())


def test_cue_at_time_including_gaps():
    cues = [(1.0, 4.0, "a", 0), (10.0, 14.0, "b", 1)]
    starts = [c[0] for c in cues]
    got = [gui_player.cue_text(cues, starts, t) for t in (0.5, 1.0, 3.9, 4.0, 9.9, 10.0, 99)]
    assert got == ["", "a", "a", "", "", "b", ""]


def test_opens_plays_and_shows_subtitles(play):
    p = play.start()
    assert play.win.stack.currentIndex() == gui.PAGE_PLAYER and p.player.state == QMediaPlayer.PlayingState
    assert p.lst.count() == 3 and p.sub_tr.text() == ""
    p.player.setPosition(11000)
    assert p.sub_tr.text() == "İkinci satır." and p.sub_en.text() == "" and p.lst.currentRow() == 1
    p.set_mode(1)
    assert p.sub_en.text() == "Second line."
    p.set_mode(2)
    assert p.sub_tr.text() == "" and p.sub_en.text() == ""
    p.player.setPosition(20000)
    p.set_mode(0)
    assert p.sub_tr.text() == "" and p.lst.currentRow() == 1  # boşlukta altyazı yok, satır vurgusu durur
    p.back.emit()
    assert play.win.stack.currentIndex() == gui.PAGE_LIBRARY and not p.player.url.isValid()


def test_row_click_seeks(play):
    p = play.start()
    row_click(p, 2)
    assert p.player.pos == 70000 and p.lst.currentRow() == 2 and p.sub_tr.text() == "Üçüncü."


def test_timestamp_opens_at_that_second(play):
    w = play.win
    library.save(mkrec(path=str(play.video), segments=SEGS))
    w._open_rec("r1", gui.PAGE_MAIN)
    w.sum_page.pick(1)
    settle()
    next(b for b in w.sum_page.detail.body.findChildren(QPushButton) if b.text() == "1:45").click()
    p = w.player_page
    assert w.stack.currentIndex() == gui.PAGE_PLAYER
    p.player.load_done()
    assert p.player.pos == 105000
    p.back.emit()
    assert w.stack.currentIndex() == gui.PAGE_SUMMARY and w.sum_page.sel == 1
    btns(w.sum_page, "Bu bölümü izle")[0].click()
    p.player.load_done()
    assert p.player.pos == 100000


def test_edit_flow_and_pending_bar(play):
    p = play.start()
    assert not p.bar_box.isVisible()
    p.player.setPosition(11000)
    QTest.keyClick(p, Qt.Key_E)
    assert p.side_views.currentIndex() == 1 and p.player.state == QMediaPlayer.PausedState
    assert p.ed_en.toPlainText() == "Second line." and p.ed_tr.toPlainText() == "İkinci satır."
    p.ed_tr.setPlainText("Yeni\nçeviri.")
    p.save_btn.click()
    assert play.edits.calls == [("r1", 1, "Yeni çeviri.")] and p.side_views.currentIndex() == 0
    assert p.sub_tr.text() == "Yeni çeviri." and "Yeni çeviri." in p.lst.item(1).data(Qt.UserRole)
    assert p.bar_box.isVisible() and "henüz yazılmadı" in p.bar_lbl.text()
    p.back.emit()
    settle()
    play.win._open_video(gui.clean(library.load("r1")))
    assert p.bar_box.isVisible()  # bir sonraki açılışta çubuk geri gelir


def test_edit_error_keeps_text(play):
    p = play.start()
    play.edits.err = "Kayıt yazılamadı."
    p.start_edit()
    p.ed_tr.setPlainText("x")
    p.save_edit()
    assert p.side_views.currentIndex() == 1 and p.ed_tr.toPlainText() == "x" and p.ed_err.text() == "Kayıt yazılamadı."


def _pending(play):
    p = play.start()
    p.player.setPosition(11000)
    p.start_edit()
    p.ed_tr.setPlainText("Yeni.")
    p.save_edit()
    FakePlayer.log = []
    return p


def test_releases_file_before_write_and_restores_position(play):
    w, p = play.win, _pending(play)
    p.write_btn.click()
    wait_until(lambda: "write" in FakePlayer.log)
    assert FakePlayer.log == ["release", "write"] and not p.write_btn.isEnabled() and not p.edit_btn.isEnabled()
    w._enqueue([("a", "A")])
    w._start_retry("r1")
    assert w.worker is None and w.retrier is None  # yazarken kuyruk ve özet denemesi bekler
    w._open_system(p.rec)
    play.edits.gate.set()
    wait_until(lambda: w.writer is None)
    p.player.load_done()
    assert p.player.url.isValid() and p.player.pos == 11000 and p.player.state == QMediaPlayer.PausedState
    assert not p.bar_box.isVisible()
    wait_until(lambda: not w.worker and not w.q.next_waiting())


def test_write_failure_shows_message_and_keeps_bar(play):
    p = _pending(play)
    play.edits.apply_err = "Video başka bir programda açık."
    play.edits.gate.set()
    p.write_btn.click()
    wait_until(lambda: play.win.writer is None)
    assert p.bar_box.isVisible() and "başka bir programda" in p.bar_lbl.text() and p.write_btn.isEnabled()
    assert p.player.url.isValid()


def test_write_disabled_while_queue_runs(play):
    w, p = play.win, _pending(play)
    play.fake.gate = threading.Event()
    w._enqueue([("a", "A")])
    assert not p.write_btn.isEnabled() and "kuyruğu" in p.bar_lbl.text()
    w._start_write()
    assert w.writer is None
    play.fake.gate.set()
    wait_until(lambda: not w.worker)
    assert p.write_btn.isEnabled()


def test_leaving_during_write_and_reopening_waits(play):
    w, p = play.win, _pending(play)
    p.write_btn.click()
    wait_until(lambda: "write" in FakePlayer.log)
    p.back.emit()
    w._open_video(gui.clean(library.load("r1")))
    assert not p.player.url.isValid() and p.notice.text() == gui_player.WRITING
    play.edits.gate.set()
    wait_until(lambda: w.writer is None)
    assert p.player.url.isValid()


def test_close_waits_for_write(play):
    w, p = play.win, _pending(play)
    p.write_btn.click()
    wait_until(lambda: "write" in FakePlayer.log)
    play.dialogs.answer = QMessageBox.No
    w.close()
    assert w.isVisible() and "videoya yazılıyor" in play.dialogs.questions[-1]
    play.dialogs.answer = QMessageBox.Yes
    writer = w.writer
    threading.Timer(0.2, play.edits.gate.set).start()
    w.close()
    assert writer.isFinished() and not library.load("r1")["edits_pending"]


def test_unsaved_text_asks_before_leaving(play):
    w, p = play.win, play.start()
    p.start_edit()
    p.ed_tr.setPlainText("yarım")
    play.dialogs.answer = QMessageBox.No
    p.back.emit()
    w._show_page(gui.PAGE_MAIN)
    w.close()
    row_click(p, 2)
    assert w.isVisible() and w.stack.currentIndex() == gui.PAGE_PLAYER and p.ed_tr.toPlainText() == "yarım"
    assert len(play.dialogs.questions) == 4 and p.lst.currentRow() == 0
    play.dialogs.answer = QMessageBox.Yes
    row_click(p, 2)
    assert p.ed_tr.toPlainText() == "Üçüncü." and p.player.pos == 70000
    p.ed_tr.setPlainText("yine yarım")
    p.back.emit()
    assert w.stack.currentIndex() == gui.PAGE_LIBRARY and p.side_views.currentIndex() == 0


def test_keys(play):
    w, p = play.win, play.start()
    p.player.setPosition(20000)
    QTest.keyClick(p, Qt.Key_Right)
    assert p.player.pos == 25000
    QTest.keyClick(p.lst, Qt.Key_Left)
    assert p.player.pos == 20000
    QTest.keyClick(p, Qt.Key_Down)
    assert p.vol.value() == 95
    QTest.keyClick(p, Qt.Key_Space)
    assert p.player.state == QMediaPlayer.PausedState
    QTest.keyClick(p, Qt.Key_F)
    assert w.isFullScreen() and not p.head.isVisible() and not p.side.isVisible()
    QTest.keyClick(p, Qt.Key_Escape)
    assert not w.isFullScreen() and p.head.isVisible() and w.stack.currentIndex() == gui.PAGE_PLAYER
    w.showMaximized()
    p.toggle_full()
    p.toggle_full()
    assert w.isMaximized()
    QTest.keyClick(p, Qt.Key_Escape)
    assert w.stack.currentIndex() == gui.PAGE_LIBRARY


def test_keys_ignored_while_typing(play):
    p = play.start()
    p.player.setPosition(11000)
    p.start_edit()
    p.ed_tr.setFocus()
    assert p.ed_tr.hasFocus()
    before = (p.player.pos, p.vol.value(), p.player.state)
    for k in (Qt.Key_Space, Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_F, Qt.Key_E):
        QTest.keyClick(p.ed_tr, k)
    assert (p.player.pos, p.vol.value(), p.player.state) == before and not play.win.isFullScreen()


def test_black_picture_notice(play):
    p = play.start()
    p.player.codec = QMediaFormat.VideoCodec.AV1
    for ms in (0, 1000, 1900):
        p.player.setPosition(ms)
    assert p.screen_box.currentIndex() == 0
    p.player.setPosition(2100)
    assert p.screen_box.currentIndex() == 1 and "(AV1)" in p.notice.text()
    p.back.emit()
    p = play.start()
    p.player.codec = None
    p._frame = True  # kare geldi
    p.player.setPosition(0)
    p.player.setPosition(5000)
    assert p.screen_box.currentIndex() == 0
    p.player.errorOccurred.emit(None, "x")
    assert p.notice.text() == gui_player.BROKEN


def test_seek_does_not_count_as_advance(play):
    p = play.start()
    p.player.setPosition(0)
    p.seek_ms(60000)
    assert p.screen_box.currentIndex() == 0


def test_audio_only_has_placeholder(play):
    w = play.win
    p = play.start()
    p.back.emit()
    w._open_video(gui.clean(library.load("r1")))
    p.player.video = False
    p.player.load_done()
    p.player.setPosition(0)
    p.player.setPosition(9000)
    assert p.notice.text() == gui_player.AUDIO_ONLY


@pytest.mark.parametrize("segments", [None, "yok", [], [None, 5, [1], ["a", "b", 1, 2], [5, 1, "x", "y"], [float("nan"), 3, "x", "y"]]])
def test_malformed_records(play, segments):
    p = play.start(segments=segments, status="failed")
    assert p.lst.count() == 0 and p.lines.currentWidget() is p.empty and not p.edit_btn.isEnabled() and p.player.url.isValid()
    p.player.setPosition(3000)
    p.start_edit()
    assert p.side_views.currentIndex() == 0


def test_bad_rows_keep_original_index_for_edits(play):
    p = play.start(segments=[None, [10, 14, "B", "b"], [1, 4, "A", None]])
    assert [p.lst.item(i).data(Qt.UserRole)[1] for i in range(2)] == ["A", "b"]
    p.player.setPosition(11000)
    p.start_edit()
    assert p.ed_tr.toPlainText() == "b"
    assert p.rows[p._edit_row][0] == 1
    p.close_edit()


def test_narrow_hides_list_but_editor_stays_usable(play):
    w, p = play.win, play.start()
    w.resize(*gui.PAGE_SIZE)
    settle()
    assert not p.side.isVisible()
    p.start_edit()
    settle()
    assert p.side.isVisible() and p.save_btn.isVisible()
    assert all(b.accessibleName() for b in (p.play_btn, p.back10, p.fwd10, p.full_btn))
    assert not [lb for lb in p.findChildren(QLabel) if lb.textFormat() == Qt.RichText]


def test_video_being_remade_is_not_opened(play):
    """Özeti hazırlanan ya da yeniden işlenen videonun dosyası açık tutulmaz (Windows üstüne yazdırmaz)."""
    w = play.win
    play.start()
    w._show_page(gui.PAGE_LIBRARY)
    rec = gui.clean(library.load("r1"))
    w.retrier, w._retry_id = object(), "r1"
    w._open_video(rec)
    assert w.stack.currentIndex() == gui.PAGE_LIBRARY and "işleniyor" in play.dialogs.errors[-1]
    w.retrier, w.worker, w.cur = None, object(), types.SimpleNamespace(source="1")  # sahte record_id: "r" + kaynak
    w._open_video(rec)
    assert w.stack.currentIndex() == gui.PAGE_LIBRARY and len(play.dialogs.errors) == 2
    w.cur = types.SimpleNamespace(source="2")  # başka video işleniyor: izlenebilir
    w._open_video(rec)
    assert w.stack.currentIndex() == gui.PAGE_PLAYER and len(play.dialogs.errors) == 2
    w.worker = w.cur = None
