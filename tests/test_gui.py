"""Arayüz testleri: sahte pipeline, offscreen Qt, gerçek ayar dosyasına/ağa dokunmaz."""
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QMimeData, QPoint, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton  # noqa: E402

from altyazai import config, gui, pipeline  # noqa: E402
from altyazai import gui_widgets  # noqa: E402
from altyazai.gui_widgets import ElidedLabel  # noqa: E402


ORIG_ERROR = gui.MainWindow._error


def wait_until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("zaman aşımı")


def settle():
    for _ in range(5):
        QApplication.processEvents()


class Fake:
    def __init__(self):
        self.calls, self.fail, self.gate = [], set(), None
        self.expand_map: dict = {}
        self.run_msg = None

    def run(self, source, cfg, progress):
        self.calls.append(source)
        progress("adım", 0.5)
        if self.gate:
            assert self.gate.wait(5)
        if source in self.fail:
            raise RuntimeError(self.run_msg or "boom " + source)
        return Path(source + ".mkv")

    def expand(self, source, cfg):
        r = self.expand_map.get(source, [SimpleNamespace(source=source, title=source)])
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def env(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path / "cfg")  # gerçek kullanıcı ayarına dokunma
    fake = Fake()
    monkeypatch.setattr(pipeline, "run", fake.run, raising=False)
    monkeypatch.setattr(pipeline, "expand", fake.expand, raising=False)
    monkeypatch.setattr(pipeline, "is_local", lambda s: not s.startswith("http"), raising=False)
    dialogs = SimpleNamespace(answer=QMessageBox.Yes, errors=[], questions=[])

    def question(*a, **k):
        dialogs.questions.append(a[2])
        return dialogs.answer

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    monkeypatch.setattr(gui.MainWindow, "_error", lambda self, msg: dialogs.errors.append(msg))
    win = gui.MainWindow()
    win.show()
    yield SimpleNamespace(win=win, fake=fake, dialogs=dialogs, app=app, tmp=tmp_path)
    if fake.gate:
        fake.gate.set()
    dialogs.answer = QMessageBox.Yes
    win.close()


def idle(w):
    return lambda: not w.worker and not w.q.next_waiting()


def states(w):
    return [j.state for j in w.q.jobs]


def test_queue_runs_in_order_and_continues_after_failure(env):
    w = env.win
    env.fake.fail = {"bad"}
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("bad", "Bad"), ("c", "C")])
    wait_until(lambda: env.fake.calls == ["a"])
    assert states(w) == ["run", "wait", "wait"]
    env.fake.gate.set()
    wait_until(idle(w))
    assert env.fake.calls == ["a", "bad", "c"]
    assert states(w) == ["done", "fail", "done"]
    assert w.prog.title.text() == "2 video hazır, 1 başarısız"
    assert w.qlist.isVisible()


def test_retry_failed_job(env):
    w = env.win
    env.fake.fail = {"bad"}
    w._enqueue([("bad", "Bad")])
    wait_until(idle(w))
    assert states(w) == ["fail"] and w.q.jobs[0].error == "boom bad"
    assert "boom bad" in w.meta.text() and w.qlist.isVisible()
    env.fake.fail = set()
    settle()
    btn = next(b for b in w.qlist.findChildren(QPushButton) if b.text() == "Yeniden dene" and b.isVisible())
    assert btn.toolTip() == "boom bad"
    btn.click()
    wait_until(lambda: states(w) == ["done"] and not w.worker)
    assert w.prog.title.text() == "Altyazı eklendi"


def test_duplicate_not_added_while_pending(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A")])
    w._enqueue([("a", "A"), ("b", "B")])
    w._enqueue([("b", "B")])
    assert [j.source for j in w.q.jobs] == ["a", "b"]
    env.fake.gate.set()
    wait_until(idle(w))


def test_remove_waiting_job(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("b", "B")])
    settle()
    btn = next(b for b in w.qlist.findChildren(QPushButton) if b.text() == "Kaldır" and b.isVisible())
    btn.click()
    assert [j.source for j in w.q.jobs] == ["a"]
    env.fake.gate.set()
    wait_until(idle(w))
    assert env.fake.calls == ["a"]


def test_new_job_clears_finished_but_keeps_failed(env):
    w = env.win
    env.fake.fail = {"bad"}
    w._enqueue([("a", "A"), ("bad", "Bad")])
    wait_until(idle(w))
    w._enqueue([("c", "C")])
    wait_until(idle(w))
    assert [(j.source, j.state) for j in w.q.jobs] == [("bad", "fail"), ("c", "done")]


def test_settings_read_when_job_starts(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(lambda: w.worker is not None)
    first = w.worker.cfg
    w.cfg = gui.replace(w.cfg, whisper_model="tiny")
    env.fake.gate.set()
    wait_until(idle(w))
    assert first.whisper_model != "tiny"


def _mime(*paths):
    m = QMimeData()
    m.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return m


def test_drop_files_on_input_box_enqueues_files_not_folders(env):
    w = env.win
    f1, f2, d = env.tmp / "x.mp4", env.tmp / "y.mkv", env.tmp / "klasor"
    f1.write_bytes(b"0")
    f2.write_bytes(b"0")
    d.mkdir()
    assert not w.url.acceptDrops()
    env.fake.gate = threading.Event()
    m = _mime(f1, f2, d)
    QApplication.sendEvent(w.url, QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier))
    assert w.drop.isVisible() and w.drop.names == ["x.mp4", "y.mkv"]  # klasör sayılmaz
    QApplication.sendEvent(w.url, QDropEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier))
    assert not w.drop.isVisible()
    assert w.url.text() == ""
    assert [j.source for j in w.q.jobs] == [str(f1), str(f2)]
    env.fake.gate.set()
    wait_until(idle(w))


def test_pick_files_button(env, monkeypatch):
    w = env.win
    f = str(env.tmp / "p.mp4")
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([f], "")))
    assert w.pick_btn.toolTip() == "Dosya seç" and w.pick_btn.accessibleName() == "Dosya seç"
    w.pick_btn.click()
    wait_until(idle(w))
    assert env.fake.calls == [str(Path(f))]


def test_local_path_with_quotes_and_button_text(env):
    w = env.win
    w.url.setText("https://youtu.be/x")
    assert w.dl_btn.text() == "İndir"
    w.url.setText('  "C:\\videolar\\a.mp4" ')
    assert w.dl_btn.text() == "Altyazı ekle"
    env.fake.gate = threading.Event()
    w.dl_btn.click()
    wait_until(lambda: w.worker is not None)
    assert env.fake.calls == [os.path.abspath("C:\\videolar\\a.mp4")]
    assert w.url.text() == "" and w.url.isEnabled() and w.dl_btn.isEnabled()
    assert w.prog.title.text() == "Video hazırlanıyor"
    env.fake.gate.set()
    wait_until(idle(w))


def test_single_video_looks_like_before(env):
    w = env.win
    w.url.setText("https://youtu.be/x")
    w.dl_btn.click()
    wait_until(lambda: states(w) == ["done"] and not w.worker)
    assert w.prog.title.text() == "Altyazı eklendi" and not w.qlist.isVisible()


def test_playlist_confirm_and_decline(env):
    w = env.win
    env.fake.expand_map["https://pl"] = [SimpleNamespace(source=f"https://v{i}", title=f"V{i}") for i in range(3)]
    env.dialogs.answer = QMessageBox.No
    w.url.setText("https://pl")
    w.dl_btn.click()
    wait_until(lambda: not w.expander and not w._expand_q)
    assert "3 video" in env.dialogs.questions[0] and w.q.jobs == []
    env.dialogs.answer = QMessageBox.Yes
    w.url.setText("https://pl")
    w.dl_btn.click()
    wait_until(lambda: states(w) == ["done"] * 3 and not w.worker)
    assert env.fake.calls == ["https://v0", "https://v1", "https://v2"]
    assert w.prog.title.text() == "3 video hazır"


def test_expand_error_restores_text_and_overlapping_expands_are_ordered(env):
    w = env.win
    env.fake.expand_map["https://err"] = RuntimeError("Bağlantı açılamadı")
    w.url.setText("https://err")
    w.dl_btn.click()
    w.url.setText("https://ok1")
    w.dl_btn.click()
    w.url.setText("https://ok2")
    w.dl_btn.click()
    assert w.busy_lbl.isVisible()
    wait_until(lambda: len(env.fake.calls) == 2 and not w.worker and not w._expand_q)
    assert env.dialogs.errors == ["Bağlantı açılamadı"]
    assert env.fake.calls == ["https://ok1", "https://ok2"]


def test_expand_error_puts_link_back(env):
    w = env.win
    env.fake.expand_map["https://err"] = RuntimeError("yok")
    w.url.setText("https://err")
    w.dl_btn.click()
    wait_until(lambda: not w.expander)
    assert w.url.text() == "https://err"


def test_close_asks_when_work_pending(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(lambda: w.worker is not None)
    env.dialogs.answer = QMessageBox.No
    assert not w.close()
    assert "kaldığı yerden" in env.dialogs.questions[-1] and w.worker is not None
    env.fake.gate.set()
    wait_until(idle(w))


def test_titles_and_errors_are_plain_text(env):
    w = env.win
    env.fake.fail = {"x"}
    w._enqueue([("x", "<b>kalın</b>"), ("y", "Y")])
    wait_until(idle(w))
    settle()
    for lbl in w.qlist.findChildren(gui.QLabel):
        assert lbl.textFormat() == Qt.PlainText
    assert "<b>kalın</b>" in [l.full() for l in w.qlist.findChildren(ElidedLabel) if l.isVisible()]


def test_helpers():
    assert gui.clean_input(' "C:\\a b\\c.mp4" ') == "C:\\a b\\c.mp4"
    assert gui.clean_input("'x'") == "x" and gui.clean_input("https://a") == "https://a"
    assert gui.fmt_remaining(10, 3) == "" and gui.fmt_remaining(30, 25) == "Kalan ~1 dk 30 sn"
    assert gui.fmt_remaining(0.5, 52, 50) == ""  # devam eden iş: ilk kesirden ölçülür
    assert gui.fmt_remaining(10, 60, 50) == "Kalan ~40 sn"
    q = gui.JobQueue()
    assert q.add([("a", "A"), ("a", "A")]) == 1



def test_close_yes_path_stops_threads(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(lambda: w.worker is not None)
    t = w.worker
    env.fake.gate.set()
    assert w.close()
    assert not t.isRunning() and env.fake.calls == ["a"]


def _close_with_job_finishing(env, answer, monkeypatch):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(lambda: w.worker is not None)

    def question(*a, **k):  # soru açıkken ilk iş biter
        env.fake.gate.set()
        wait_until(lambda: w.worker is None)
        settle()
        return answer

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return w, w.close()


def test_close_question_job_finishes_then_yes(env, monkeypatch):
    w, closed = _close_with_job_finishing(env, QMessageBox.Yes, monkeypatch)
    assert closed and env.fake.calls == ["a"] and states(w) == ["done", "wait"]


def test_close_question_job_finishes_then_no_resumes_queue(env, monkeypatch):
    w, closed = _close_with_job_finishing(env, QMessageBox.No, monkeypatch)
    assert not closed
    wait_until(idle(w))
    assert env.fake.calls == ["a", "b"] and states(w) == ["done", "done"]


def test_error_text_is_not_html(env):
    w = env.win
    env.fake.fail = {"x"}
    env.fake.run_msg = "<urlopen error [Errno 11001]>\nikinci satır"
    w._enqueue([("x", "X")])
    wait_until(idle(w))
    assert "&lt;urlopen error" in w.meta.text() and "<br>" in w.meta.text()
    assert w.meta.textFormat() == Qt.RichText and w.prog.detail.textFormat() == Qt.PlainText
    assert w.prog.title.textFormat() == Qt.PlainText


def test_error_dialog_is_plain_text(env, monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: seen.append((self.textFormat(), self.text())))
    ORIG_ERROR(env.win, "<b>x</b>")
    assert seen == [(Qt.PlainText, "<b>x</b>")]


def test_last_error_shown_in_full_also_with_summary_and_not_repeated_in_single_row(env):
    w = env.win
    env.fake.fail = {"bad"}
    env.fake.run_msg = "uzun hata " * 50 + "ÇÖZÜM İPUCU"
    w._enqueue([("bad", "Bad")])
    wait_until(idle(w))
    settle()
    assert "ÇÖZÜM İPUCU" in w.meta.text() and w.meta.isVisible()
    assert not [l for l in w.qlist.findChildren(ElidedLabel) if l.objectName() == "rowErr" and l.isVisible()]
    w._enqueue([("a", "A")])
    wait_until(idle(w))
    settle()
    assert w.prog.title.text() == "1 video hazır, 1 başarısız"
    assert "ÇÖZÜM İPUCU" in w.meta.text() and w.meta.isVisible() and "Bad" in w.meta.text()


def test_failed_row_has_remove_and_emptying_list_resets_view(env):
    w = env.win
    env.fake.fail = {"bad"}
    w._enqueue([("bad", "Bad")])
    wait_until(idle(w))
    settle()
    labels = [b.text() for b in w.qlist.findChildren(QPushButton) if b.isVisible()]
    assert labels == ["Yeniden dene", "Kaldır"]
    next(b for b in w.qlist.findChildren(QPushButton) if b.text() == "Kaldır" and b.isVisible()).click()
    settle()
    assert w.q.jobs == [] and not w.qlist.isVisible() and not w.prog.isVisible()
    assert w.meta.isVisible() and w.meta.text().startswith("Kayıt yeri")


def test_removing_failed_job_updates_summary(env):
    w = env.win
    env.fake.fail = {"bad"}
    w._enqueue([("a", "A"), ("bad", "Bad")])
    wait_until(idle(w))
    assert w.prog.title.text() == "1 video hazır, 1 başarısız"
    w._remove_job(w.q.jobs[1])
    assert w.prog.title.text() == "Altyazı eklendi" and not w._fail_msg


def test_scroll_follows_running_job_and_keeps_position(env):
    w = env.win
    env.fake.gate = threading.Event()
    w._enqueue([(f"j{i}", f"İş {i}") for i in range(10)])
    wait_until(lambda: w.worker is not None)
    sb = w.qlist.verticalScrollBar()
    settle()
    sb.setValue(sb.maximum())
    w.qlist.set_jobs(w.q.jobs)  # yenileme: konum sıfırlanmaz
    settle()
    assert sb.value() == sb.maximum() > 0
    for i in range(6):  # işleri tek tek bitir: 7. iş (j6) işleniyor
        g, env.fake.gate = env.fake.gate, threading.Event()
        g.set()
        wait_until(lambda: len(env.fake.calls) == i + 2)
    settle()
    row = w.qlist._lay.itemAt(states(w).index("run")).widget()
    assert w.qlist.viewport().rect().intersects(row.geometry().translated(0, -sb.value()))
    env.fake.gate.set()
    wait_until(idle(w))


def test_summary_and_open_link_use_actual_output_folder(env, monkeypatch):
    w = env.win
    opened = []
    monkeypatch.setattr(gui, "open_folder", opened.append)
    w._enqueue([(str(env.tmp / "a"), "A"), (str(env.tmp / "b"), "B")])
    wait_until(idle(w))
    folder = str(env.tmp)
    assert w.prog.detail.text() == gui.short_path(folder)
    w.prog.link_clicked.emit()
    assert opened == [folder] and folder != w.cfg.out_dir


def test_worker_ending_silently_marks_job_failed(env, monkeypatch):
    monkeypatch.setattr(gui.DownloadWorker, "run", lambda self: None)
    w = env.win
    w._enqueue([("a", "A")])
    wait_until(lambda: not w.worker)
    assert states(w) == ["fail"] and w.q.jobs[0].error


def test_same_local_file_with_different_slashes_is_one_job(env):
    w = env.win
    f = env.tmp / "dup.mp4"
    env.fake.gate = threading.Event()
    for text in (str(f), str(f).replace("\\", "/")):
        w.url.setText(text)
        w.dl_btn.click()
    assert len(w.q.jobs) == 1
    env.fake.gate.set()
    wait_until(idle(w))


def test_drag_move_uses_enter_result(env):
    w = env.win
    f = env.tmp / "m.mp4"
    f.write_bytes(b"0")
    m = _mime(f)
    ev = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
    w.dragEnterEvent(ev)
    f.unlink()  # sonradan dosya denetimi yapılmaz
    mv = QDragEnterEvent(QPoint(6, 6), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
    mv.setAccepted(False)
    w.dragMoveEvent(mv)
    assert mv.isAccepted()
    w.dragLeaveEvent(None)
    assert not w._drop_ok


# ---------- sürükleme örtüsü ----------
def _enter(w, *urls, text=None):
    m = QMimeData()
    if urls:
        m.setUrls([QUrl.fromLocalFile(str(u)) for u in urls])
    if text:
        m.setText(text)
    ev = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
    ev.setAccepted(False)
    w.dragEnterEvent(ev)
    mv = QDragEnterEvent(QPoint(6, 6), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
    mv.setAccepted(False)
    w.dragMoveEvent(mv)
    return m, mv.isAccepted()


@pytest.fixture
def still(monkeypatch):
    monkeypatch.setattr(gui_widgets, "motion_enabled", lambda: False)


def _files(env, *names):
    out = []
    for n in names:
        f = env.tmp / n
        f.write_bytes(b"0")
        out.append(f)
    return out


def test_overlay_valid_mixed_and_invalid(env, still):
    w = env.win
    ok, up, pdf = _files(env, "a.MP4", "b.FLAC", "c.pdf")
    d = env.tmp / "klasor"
    d.mkdir()
    _, acc = _enter(w, ok)  # büyük harfli uzantı
    assert acc and w.drop.isVisible() and not w.drop.invalid and w.drop.p == 1.0 and w.drop.names == ["a.MP4"]
    w.dragLeaveEvent(None)
    assert not w.drop.isVisible()
    _, acc = _enter(w, ok, up, pdf, d)  # karışık: yalnız geçerliler
    assert acc and w.drop.names == ["a.MP4", "b.FLAC"]
    w.dragLeaveEvent(None)
    for bad in ([pdf], [d], [pdf, d]):
        _, acc = _enter(w, *bad)
        assert not acc and w.drop.isVisible() and w.drop.invalid
        w.dragLeaveEvent(None)
    _, acc = _enter(w, text="seçili metin")  # URL yok
    assert not acc and w.drop.invalid
    w.dragLeaveEvent(None)
    assert not w.drop.isVisible()


def test_overlay_busy_flag_and_plain_text_names(env, still):
    w = env.win
    (f,) = _files(env, "a&amp;b.mp3")
    _enter(w, f)
    assert w.drop.busy is False and w.drop.names == ["a&amp;b.mp3"]  # düz metin: HTML yorumlanmaz
    w.dragLeaveEvent(None)
    env.fake.gate = threading.Event()
    w._enqueue([("u", "u")])
    wait_until(lambda: w.worker is not None)
    _enter(w, f)
    assert w.drop.busy is True
    w.dragLeaveEvent(None)
    env.fake.gate.set()
    wait_until(idle(w))


def test_overlay_closes_on_drop_and_drop_enqueues(env, still):
    w = env.win
    (f,) = _files(env, "z.wav")
    env.fake.gate = threading.Event()
    m, acc = _enter(w, f)
    assert acc
    w.dropEvent(QDropEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier))
    assert not w.drop.isVisible() and [j.source for j in w.q.jobs] == [str(f)]
    env.fake.gate.set()
    wait_until(idle(w))


def test_overlay_invalid_drop_adds_nothing(env, still):
    w = env.win
    (pdf,) = _files(env, "c.pdf")
    m, acc = _enter(w, pdf)
    assert not acc
    ev = QDropEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
    ev.setAccepted(False)
    w.dropEvent(ev)
    assert not ev.isAccepted() and not w.q.jobs and not w.drop.isVisible()


def test_overlay_not_on_settings_or_live_tab(env, still):
    w = env.win
    (f,) = _files(env, "a.mp4")
    w.seg.set_index(1)
    w._sync_segment()
    assert not _enter(w, f)[1] and not w.drop.isVisible()
    w.seg.set_index(0)
    w._show_page(1)
    assert not _enter(w, f)[1] and not w.drop.isVisible()


def test_overlay_animates_and_stays_while_mouse_is_still(env, monkeypatch):
    """Fare kıpırdamazsa dragMove gelmez; örtü yine de bırakana/çıkana kadar açık kalır."""
    w = env.win
    monkeypatch.setattr(gui_widgets, "motion_enabled", lambda: True)
    (f,) = _files(env, "a.mp4")
    _enter(w, f)
    assert w.drop.isVisible() and w.drop.p < 1.0
    wait_until(lambda: w.drop.p == 1.0)
    t = time.monotonic()
    while time.monotonic() - t < 1.0:
        QApplication.processEvents()
    assert w.drop.isVisible() and w.drop.p == 1.0
    w.dragLeaveEvent(None)
    wait_until(lambda: not w.drop.isVisible())


def test_overlay_theme_and_geometry_follow_window(env, still):
    w = env.win
    w._toggle_theme()
    assert w.drop.t is gui.theme.tokens(w.cfg.theme)
    w.resize(720, 650)
    settle()
    assert w.drop.geometry() == w.centralWidget().rect()
    assert w.head.geometry().bottom() + 1 == 80


def test_media_filter_from_same_constant():
    assert all(f"*.{e}" in gui.MEDIA_FILTER for e in gui.MEDIA_EXTS) and gui.MEDIA_FILTER.endswith("Tüm dosyalar (*)")
