"""Arayüz testleri: sahte pipeline, offscreen Qt, gerçek ayar dosyasına/ağa dokunmaz."""
import os
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QMimeData, QPoint, QTimer, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton  # noqa: E402

import altyazai  # noqa: E402
from altyazai import config, gui, library, live, pipeline  # noqa: E402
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
    monkeypatch.setattr(library, "library_dir", lambda: tmp_path / "lib")  # ... ve gerçek kütüphanesine
    monkeypatch.setattr(library, "cache_dir", lambda: tmp_path / "cache")  # ... canlı günlüklerine
    monkeypatch.setattr(live, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(pipeline, "record_id", lambda s: "r" + "".join(c for c in s if c.isalnum()), raising=False)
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
    monkeypatch.setattr(gui, "open_folder", lambda path: None)  # testte gerçek program (VLC, Gezgin) açılmasın
    monkeypatch.setattr(gui, "open_url", lambda url: None)  # ... tarayıcı da
    ollama = types.ModuleType("altyazai.ollama")  # gerçek Ollama'ya sorulmasın, indirme başlamasın
    ollama.status = lambda cfg, model: "ok"
    ollama.pull = lambda cfg, model, on_progress, cancelled: None
    monkeypatch.setitem(sys.modules, "altyazai.ollama", ollama)
    monkeypatch.setattr(altyazai, "ollama", ollama, raising=False)
    store = {"text": ""}
    monkeypatch.setattr(config, "read_user_glossary", lambda: store["text"], raising=False)
    monkeypatch.setattr(config, "write_user_glossary", lambda text: store.update(text=text), raising=False)
    win = gui.MainWindow()
    win.show()
    yield SimpleNamespace(win=win, fake=fake, dialogs=dialogs, app=app, tmp=tmp_path, ollama=ollama, gloss=store)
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
    assert btn.toolTip() == "<p>boom bad</p>"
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


# ---------- özet ve Videolarım ----------
from PySide6.QtTest import QTest  # noqa: E402
from altyazai import gui_summary  # noqa: E402


def mkrec(rid="r1", status="ok", n=3, **kw):
    chs = [{"start": i * 100.0, "end": (i + 1) * 100.0, "title": f"Bölüm {i + 1}",
            "points": [{"t": i * 100.0 + 5, "text": f"nokta {i + 1}"}]} for i in range(n)] if status == "ok" else []
    r = {"version": 1, "id": rid, "title": "Ders", "source": "", "path": "", "created": "2026-12-19T14:20:00", "duration": n * 100.0,
         "model": "m", "segments": [[0, 1, "a", "b"]], "status": status, "reason": "", "summary": "Özet metni." if status == "ok" else "",
         "chapters": chs}
    return r | kw


def btns(widget, text):
    return [b for b in widget.findChildren(QPushButton) if b.text() == text and b.isVisible()]


def test_queue_done_row_has_summary_button_and_opens_page(env):
    w = env.win
    library.save(mkrec("ra", title="A kaydı"))
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(idle(w))
    settle()
    assert [j.summary_id for j in w.q.jobs] == ["ra", ""]  # b'nin kaydı yok: düğme yok
    assert len(btns(w.qlist, "Özet")) == 1
    btns(w.qlist, "Özet")[0].click()
    assert w.stack.currentIndex() == gui.PAGE_SUMMARY and w.sum_page.title.full() == "A kaydı"
    w.sum_page.back.emit()
    assert w.stack.currentIndex() == gui.PAGE_MAIN


def test_single_finished_job_has_summary_link_next_to_folder_link(env):
    w = env.win
    library.save(mkrec("ra"))
    w._enqueue([("a", "A")])
    wait_until(idle(w))
    t = w.prog.right.text()
    assert 'href="summary"' in t and 'href="open"' in t and t.index("summary") < t.index("open")
    w.prog.summary_clicked.emit()
    assert w.stack.currentIndex() == gui.PAGE_SUMMARY
    library.save(mkrec("rb", status="skipped"))
    w._show_page(0)
    w._enqueue([("b", "B")])
    wait_until(idle(w))
    assert 'href="summary"' not in w.prog.right.text()  # atlanan kayıtta özet bağlantısı yok


def test_failed_record_also_gets_summary_button(env):
    w = env.win
    library.save(mkrec("ra", status="failed", reason="Ollama yok"))
    w._enqueue([("a", "A"), ("b", "B")])
    wait_until(idle(w))
    settle()
    assert len(btns(w.qlist, "Özet")) == 1


def test_selection_sync_timeline_list_keyboard(env):
    w = env.win
    w._open_summary(mkrec(n=5), gui.PAGE_MAIN)
    p = w.sum_page
    p.tl.picked.emit(2)
    assert (p.sel, p.tl.sel, p.lst.currentRow()) == (2, 2, 3)
    assert p.detail.step_lbl.text() == "Bölüm 3 / 5"
    p.lst.setCurrentRow(5)  # liste: Aşağı oku/tıklama
    assert (p.sel, p.tl.sel) == (4, 4)
    p.tl.setFocus()
    QTest.keyClick(p.tl, Qt.Key_Left)
    assert (p.sel, p.tl.sel, p.lst.currentRow()) == (3, 3, 4)
    QTest.keyClick(p.tl, Qt.Key_Home)
    assert p.sel == 0
    QTest.keyClick(p.tl, Qt.Key_End)
    assert p.sel == 4
    QTest.keyClick(p.tl, Qt.Key_Escape)  # seçiliyken Esc genel özete
    assert p.sel is None and p.lst.currentRow() == 0 and w.stack.currentIndex() == gui.PAGE_SUMMARY
    QTest.keyClick(p.tl, Qt.Key_Escape)  # genel özetteyken Esc geri
    assert w.stack.currentIndex() == gui.PAGE_MAIN
    w._open_summary(mkrec(n=5), gui.PAGE_MAIN)
    p.tl.picked.emit(1)
    p.tl.picked.emit(None)  # seçili dilime tekrar tıklama
    assert p.sel is None
    p.detail.step.emit(1)
    p.detail.step.emit(1)
    assert p.sel == 1


def test_delete_removes_only_record_with_inline_confirm(env):
    w = env.win
    vid = env.tmp / "v.mkv"
    vid.write_bytes(b"0")
    library.save(mkrec("r1", path=str(vid)))
    library.save(mkrec("r2", created="2026-12-18T10:00:00"))
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    assert [r["id"] for r in w.lib_page.recs] == ["r1", "r2"] and w.lib_page.count.text() == "2 video"
    btns(w.lib_page, "Kaydı sil")[0].click()
    settle()
    assert btns(w.lib_page, "Vazgeç") and library.load("r1")  # onay bekler, silinmedi
    btns(w.lib_page, "Vazgeç")[0].click()
    settle()
    assert not btns(w.lib_page, "Vazgeç")
    btns(w.lib_page, "Kaydı sil")[0].click()
    settle()
    btns(w.lib_page, "Kaydı sil")[0].click()  # onay satırındaki "Kaydı sil"
    settle()
    assert library.load("r1") is None and library.load("r2") and vid.exists()
    assert [r["id"] for r in w.lib_page.recs] == ["r2"]
    btns(w.lib_page, "Kaydı sil")[0].click()
    settle()
    btns(w.lib_page, "Kaydı sil")[0].click()
    settle()
    assert w.lib_page.views.currentIndex() == 1  # boş ekran


class Retry:
    def __init__(self):
        self.gate, self.err, self.calls = threading.Event(), None, []

    def __call__(self, rec_id, cfg, progress=None):
        self.calls.append(rec_id)
        assert self.gate.wait(5)
        if self.err:
            raise RuntimeError(self.err)
        rec = library.load(rec_id) | {"status": "ok", "reason": "", "summary": "Yeni özet.",
                                      "chapters": [{"start": 0, "end": 100.0, "title": "Yeni", "points": []}]}
        library.save(rec)
        return rec


@pytest.fixture
def retry(monkeypatch):
    r = Retry()
    monkeypatch.setattr(pipeline, "retry_insights", r, raising=False)
    return r


def test_retry_success_updates_page(env, retry):
    w = env.win
    library.save(mkrec("r1", status="failed", reason="eski neden"))
    w._open_rec("r1", gui.PAGE_LIBRARY)
    p = w.sum_page
    assert p.views.currentIndex() == 1 and p.retry_btn.isEnabled()
    p.retry_btn.click()
    wait_until(lambda: retry.calls)
    assert not p.retry_btn.isEnabled() and p.retry_btn.text() == "Özet hazırlanıyor…"
    p.retry_btn.click()  # ikinci deneme başlamaz
    w._start_retry("r1")
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    assert retry.calls == ["r1"] and p.views.currentIndex() == 0 and p.rec["summary"] == "Yeni özet."


def test_retry_error_shows_reason_and_keeps_record(env, retry):
    w = env.win
    library.save(mkrec("r1", status="failed", reason="eski neden"))
    w._open_rec("r1", gui.PAGE_LIBRARY)
    retry.err = "<b>Ollama kapalı</b>"
    retry.gate.set()
    w.sum_page.retry_btn.click()
    wait_until(lambda: w.retrier is None and w._retry_err)
    p = w.sum_page
    assert p.msg_t.text() == "<b>Ollama kapalı</b>" and p.msg_t.textFormat() == Qt.PlainText
    assert p.retry_btn.isEnabled() and p.retry_btn.text() == "Yeniden dene"
    assert library.load("r1")["status"] == "failed"


def test_retry_blocked_while_queue_runs_and_queue_waits_for_retry(env, retry):
    w = env.win
    library.save(mkrec("r1", status="failed"))
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A")])
    wait_until(lambda: w.worker is not None)
    w._open_rec("r1", gui.PAGE_LIBRARY)
    p = w.sum_page
    assert not p.retry_btn.isEnabled() and "kuyruğu" in p.msg_x.text()
    w._start_retry("r1")
    assert w.retrier is None
    env.fake.gate.set()
    wait_until(idle(w))
    assert p.retry_btn.isEnabled() and not p.msg_x.isVisible()
    p.retry_btn.click()
    wait_until(lambda: retry.calls)
    w._enqueue([("b", "B")])  # deneme sürerken kuyruk başlamaz
    settle()
    assert w.worker is None and states(w)[-1] == "wait"
    retry.gate.set()
    wait_until(lambda: w.retrier is None and idle(w)())
    assert states(w)[-1] == "done"


def test_retrying_record_cannot_be_deleted(env, retry):
    w = env.win
    library.save(mkrec("r1", status="failed"))
    w._open_rec("r1", gui.PAGE_LIBRARY)
    w.sum_page.retry_btn.click()
    wait_until(lambda: retry.calls)
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    assert not btns(w.lib_page, "Kaydı sil")[0].isEnabled()
    w._delete_rec("r1")
    assert library.load("r1")
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    settle()
    assert library.load("r1")["status"] == "ok" and btns(w.lib_page, "Kaydı sil")[0].isEnabled()


def test_close_while_retrying_asks_and_stops(env, retry):
    w = env.win
    library.save(mkrec("r1", status="failed"))
    w._start_retry("r1")
    wait_until(lambda: retry.calls)
    env.dialogs.answer = QMessageBox.No
    assert not w.close() and "Özet hazırlanıyor" in env.dialogs.questions[-1] and w.retrier
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    assert w.close()


@pytest.mark.parametrize("raw", [
    {"id": "x1"}, {"id": "x1", "title": None, "duration": "abc", "chapters": "yok", "status": 5, "created": 7},
    {"id": "x1", "status": "ok", "chapters": [None, {"start": "a"}, {"start": 5, "end": 1, "title": 3, "points": [1, {"t": "x", "text": "n"}]}]},
    {"id": "x1", "status": "ok", "summary": "s", "duration": float("nan"), "chapters": [{"start": 0, "end": 0}, {"start": 0, "end": 0}]},
])
def test_broken_records_do_not_crash_pages(env, raw):
    w = env.win
    library.save(raw)
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    assert len(w.lib_page.recs) == 1
    w._open_summary(raw, gui.PAGE_LIBRARY)
    settle()
    w.resize(720, 617)
    settle()
    assert w.sum_page.rec["title"]
    for i in range(len(w.sum_page.rec["chapters"])):
        w.sum_page.tl.picked.emit(i)
    assert gui_summary.clean({"title": "id yok"}) is None and gui_summary.clean({"id": "../x"}) is None


def test_html_in_record_is_shown_literally(env):
    w = env.win
    evil = "<b>kalın</b> <img src=x> &amp;"
    rec = mkrec(title=evil, summary=evil, status="ok",
                chapters=[{"start": 0, "end": 100.0, "title": evil, "points": [{"t": 1, "text": evil}]}])
    library.save(rec)
    w._show_page(gui.PAGE_LIBRARY)
    w._open_summary(rec, gui.PAGE_LIBRARY)
    p = w.sum_page
    assert p.title.full() == " ".join(evil.split()) and p.title.textFormat() == Qt.PlainText
    ov = [l for l in p.detail.findChildren(gui.QLabel) if l.objectName() == "ptText"][0]
    assert ov.textFormat() == Qt.RichText and "&lt;b&gt;" in ov.text() and "<b>" not in ov.text()  # escape edilmiş
    p.pick(0)
    for l in p.detail.findChildren(gui.QLabel):
        if evil.split()[0] in l.text():
            assert l.textFormat() == Qt.PlainText
    assert p.lst.item(1).data(Qt.UserRole)[1] == evil
    for l in w.lib_page.findChildren(gui.QLabel):
        assert l.textFormat() != Qt.RichText


def test_summary_without_chapters_and_with_reason(env):
    w = env.win
    w._open_summary(mkrec(n=0, summary="Sadece özet.", reason="Bölümler videoya yazılamadı: kilitli"), gui.PAGE_MAIN)
    p = w.sum_page
    settle()
    assert p.views.currentIndex() == 0 and not p.chart.isVisible() and not p.lst.isVisible()
    texts = [l.text() for l in p.detail.findChildren(gui.QLabel)]
    assert any("Sadece özet." in t for t in texts) and "Bölümler videoya yazılamadı: kilitli" in texts
    assert not any("bölüm" in t for t in texts)


def test_edge_sizes_render(env):
    w = env.win
    long = "Çok uzun başlık " * 40
    for n, dur in ((1, 3600.0 * 3), (25, 3 * 3600.0), (12, 600.0)):
        rec = mkrec(n=n, title=long, duration=dur)
        rec["chapters"] = [dict(c, title=long) for c in rec["chapters"]]
        w._open_summary(rec, gui.PAGE_MAIN)
        w.sum_page.pick(n - 1)
        settle()
        assert w.sum_page.width() <= w.width() and w.width() >= 720  # özet 960'a kadar açılır (ekrana göre kısılır)
        assert gui_summary.fmt(dur) == ("3:00:00" if dur >= 3600 else "10:00")
    assert gui_summary.slices([1] * 300, 600, 2, 14)[-1][0] >= 0  # çok bölüm: taşma/çökme yok


def _row_h(lst, i):
    return lst.sizeHintForRow(i)


def test_chapter_rows_wrap_and_selection_does_not_jump(env):
    w = env.win
    rec = mkrec(n=3)
    rec["chapters"][1]["title"] = "Çok uzun bir bölüm başlığı " * 3
    rec["chapters"][2]["title"] = "Çok uzun bir bölüm başlığı " * 30
    w._open_summary(rec, gui.PAGE_MAIN)
    settle()
    lst = w.sum_page.lst
    assert _row_h(lst, 1) == 40 and _row_h(lst, 2) == 58 and _row_h(lst, 3) == 58  # kısa 1, uzun 2 satır
    before = [_row_h(lst, i) for i in range(4)]
    for i in range(3):
        w.sum_page.pick(i)
        settle()
        assert [_row_h(lst, k) for k in range(4)] == before  # seçim yüksekliği değiştirmez
    d = lst.itemDelegate()
    assert d._lines(rec["chapters"][2]["title"], 200)[1] and not d._lines("Kısa", 200)[1]  # yalnız sığmayan "…"


def test_chapter_list_grows_with_window_and_summary_fits_screen(env):
    w = env.win
    w._open_summary(mkrec(n=3), gui.PAGE_MAIN)
    settle()
    lst, scr = w.sum_page.lst, w.screen().availableGeometry()
    assert gui_summary.SIDE <= lst.width() <= 420 and w.width() <= scr.width() and w.height() <= max(scr.height(), 617)
    w.resize(1100, 800)
    settle()
    assert lst.width() == 1100 * 38 // 100
    w.resize(1600, 900)
    settle()
    assert lst.width() == 420
    w._show_page(gui.PAGE_MAIN)
    assert (w.width(), w.height()) == gui.MAIN_SIZE  # diğer sayfalar değişmez
    w._show_page(gui.PAGE_LIBRARY)
    assert (w.width(), w.height()) == gui.PAGE_SIZE


def test_missing_video_disables_open(env, monkeypatch):
    w = env.win
    opened = []
    monkeypatch.setattr(gui, "open_folder", opened.append)
    f = env.tmp / "var.mkv"
    f.write_bytes(b"0")
    library.save(mkrec("r1", path=str(f)))
    library.save(mkrec("r2", path=str(env.tmp / "yok.mkv"), created="2026-12-01T00:00:00"))
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    a, b = btns(w.lib_page, "İzle")
    assert a.isEnabled() and not b.isEnabled() and b.toolTip() == "Video bulunamadı"
    w._open_system(gui_summary.clean(library.load("r1")))
    assert opened == [str(f)]
    w._open_rec("r2", gui.PAGE_LIBRARY)
    assert not w.sum_page.open_btn.isEnabled()
    w._open_video(w.sum_page.rec)  # yine de tıklanırsa çökmez, uyarı verir
    assert env.dialogs.errors == ["Video bulunamadı."] and opened == [str(f)]


def test_settings_insights_toggle_saved(env):
    w = env.win
    assert w.cfg.insights
    w._show_page(gui.PAGE_SETTINGS)
    assert w.insights_seg.index() == 0
    w.insights_seg.set_index(1)
    w._save()
    assert w.cfg.insights is False and config.Config.load().insights is False
    w._show_page(gui.PAGE_SETTINGS)
    assert w.insights_seg.index() == 1
    page = w.stack.currentWidget()
    assert page.layout().minimumSize().height() <= w.height()  # taşmaz


def test_drop_on_summary_or_library_goes_to_main_and_enqueues(env, still):
    w = env.win
    (f,) = _files(env, "d.mp4")
    for page in (gui.PAGE_SUMMARY, gui.PAGE_LIBRARY):
        w._show_page(page)
        env.fake.gate = threading.Event()
        m, acc = _enter(w, f)
        assert acc and w.drop.isVisible()
        w.dropEvent(QDropEvent(QPoint(5, 5), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier))
        assert w.stack.currentIndex() == gui.PAGE_MAIN and [j.source for j in w.q.jobs] == [str(f)]
        env.fake.gate.set()
        wait_until(idle(w))
        w.q.jobs.clear()
    w._show_page(gui.PAGE_LIBRARY)
    w.dragLeaveEvent(None)
    assert w.stack.currentIndex() == gui.PAGE_LIBRARY  # bırakmadan çıkınca sayfa değişmez


def test_theme_reaches_new_pages(env):
    w = env.win
    w._open_summary(mkrec(), gui.PAGE_MAIN)
    w._toggle_theme()
    dark = w._is_dark()
    assert (gui.theme.CUR["t"] is gui.theme.DARK) == dark
    w._show_page(gui.PAGE_LIBRARY)
    assert not w.lib_page.back_btn.icon().isNull() and not w.sum_page.detail.next.icon().isNull()
    assert "chapters" in w.styleSheet() and "rowBtnDanger" in w.styleSheet()


def test_page_changes_keep_size_stable(env):
    w = env.win
    w._show_page(gui.PAGE_LIBRARY)
    s1 = w.size()
    w._open_summary(mkrec(), gui.PAGE_LIBRARY)
    assert w.width() >= s1.width() and w.height() >= s1.height()  # özet daha ferah açılır (SUMMARY_SIZE), küçülmez
    w.sum_page.back.emit()
    assert w.size() == s1 and w.stack.currentIndex() == gui.PAGE_LIBRARY


def test_close_waits_for_retry_instead_of_terminating(env, retry, monkeypatch):
    w = env.win
    library.save(mkrec("r1", status="failed"))
    w._start_retry("r1")
    wait_until(lambda: retry.calls)
    killed = []
    monkeypatch.setattr(gui.InsightsWorker, "terminate", lambda self: killed.append(1))
    QTimer.singleShot(300, retry.gate.set)  # deneme kapanış beklerken biter
    assert w.close() and not killed and w.retrier.isFinished()


def test_close_terminates_stuck_retry_after_limit(env, retry, monkeypatch):
    w = env.win
    library.save(mkrec("r1", status="failed"))
    w._start_retry("r1")
    wait_until(lambda: retry.calls)
    monkeypatch.setattr(gui, "RETRY_CLOSE_WAIT", 0.2)
    killed = []
    monkeypatch.setattr(gui.InsightsWorker, "terminate", lambda self: (killed.append(1), retry.gate.set()))
    assert w.close() and killed


def test_open_video_only_media_files(env, monkeypatch):
    w = env.win
    opened = []
    monkeypatch.setattr(gui, "open_folder", opened.append)
    bad = env.tmp / "kotu.exe"
    bad.write_bytes(b"0")
    good = env.tmp / "iyi.MKV"
    good.write_bytes(b"0")
    library.save(mkrec("r1", path=str(bad)))
    library.save(mkrec("r2", path=str(good), created="2026-12-01T00:00:00"))
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    a, b = btns(w.lib_page, "İzle")
    assert not a.isEnabled() and b.isEnabled()
    w._open_video(gui_summary.clean(library.load("r1")))
    assert opened == [] and env.dialogs.errors == ["Video bulunamadı."]
    w._open_system(gui_summary.clean(library.load("r2")))
    assert opened == [str(good)]


def test_open_folder_hides_our_qt_settings(monkeypatch):
    """Açılan program (ör. VLC) bizim Qt ayarlarımızı devralmaz; sonra ayarlar geri gelir."""
    monkeypatch.setenv("QT_PLUGIN_PATH", "bizim")
    seen = []
    note = lambda *a, **k: seen.append([k for k in os.environ if k.upper().startswith(("QT_", "QML"))])  # noqa: E731
    monkeypatch.setattr(gui.os, "startfile", note, raising=False)
    monkeypatch.setattr(gui.subprocess, "run", note)
    gui.open_folder("v.mkv")
    assert seen == [[]] and os.environ["QT_PLUGIN_PATH"] == "bizim" and os.environ["QT_QPA_PLATFORM"] == "offscreen"


def test_tooltips_escape_external_text(env):
    w = env.win
    evil = "<b>x</b> & y"
    lbl = ElidedLabel("rowTitle")
    lbl.set_full(evil)
    assert lbl.toolTip() == "<p>&lt;b&gt;x&lt;/b&gt; &amp; y</p>" and ElidedLabel("rowTitle").toolTip() == ""
    from PySide6.QtGui import QTextDocument
    d = QTextDocument()
    d.setHtml(lbl.toolTip())
    assert d.toPlainText() == evil  # düz metin doğru görünür, & iki kez kaçmaz
    w._open_summary(mkrec(chapters=[{"start": 0, "end": 100.0, "title": evil, "points": []}], n=1), gui.PAGE_MAIN)
    tl = w.sum_page.tl
    tl.resize(600, 30)
    tl.mouseMoveEvent(_move(tl, 100))
    d.setHtml(tl.toolTip())
    assert evil in d.toPlainText()


def _move(widget, x):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    return QMouseEvent(QEvent.MouseMove, QPointF(x, 10), QPointF(x, 10), Qt.NoButton, Qt.NoButton, Qt.NoModifier)


def test_skipped_with_setting_off_offers_summary_button(env, retry):
    w = env.win
    library.save(mkrec("r1", status="skipped", reason="Özet ayarı kapalı"))
    library.save(mkrec("r2", status="skipped", reason="Şarkı", created="2026-12-01T00:00:00"))
    library.save(mkrec("r3", status="skipped", reason="Video 3 dakikadan kısa", created="2026-11-01T00:00:00"))
    w._show_page(gui.PAGE_LIBRARY)
    settle()
    assert len(btns(w.lib_page, "Özet çıkar")) == 1
    btns(w.lib_page, "Özet çıkar")[0].click()
    p = w.sum_page
    assert p.rec["id"] == "r1" and w.retrier is not None and p.retry_btn.text() == "Özet hazırlanıyor…" and p.msg_h.text() == "Özet hazırlanıyor"  # tek tık: sayfa açılır, deneme başlar
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    assert p.views.currentIndex() == 0 and library.load("r1")["status"] == "ok"
    for rid in ("r2", "r3"):
        w._open_rec(rid, gui.PAGE_LIBRARY)
        assert not p.retry_btn.isVisibleTo(p)


# ---------------------------------------------------------------- soru kutusu (v0.3.1)
import sys  # noqa: E402
import types  # noqa: E402


class Ask:
    """ask.answer yerine: kapı açılana kadar bekler."""

    def __init__(self):
        self.gate, self.err, self.calls, self.res = threading.Event(), None, [], None

    def __call__(self, rec, question, cfg):
        self.calls.append((rec["id"], question))
        assert self.gate.wait(5)
        if self.err:
            raise RuntimeError(self.err)
        return self.res or {"found": True, "text": "Yanıt <b>metni</b>.", "sources": [
            {"t": 105.0, "text": "Birinci cümle."}, {"t": 999.0, "text": "Bölümsüz cümle."}]}


@pytest.fixture
def ask(monkeypatch):
    a = Ask()
    mod = types.ModuleType("altyazai.ask")
    mod.answer = a
    monkeypatch.setitem(sys.modules, "altyazai.ask", mod)
    yield a
    a.gate.set()


def _open(w, rec):
    library.save(rec)
    w._open_summary(rec, gui.PAGE_MAIN)


def _videorec(env, **kw):
    """Video dosyası duran kayıt: zaman damgaları bağlantı olur. Oynatıcı açılmaz, istenen an toplanır."""
    f = env.tmp / "var.mkv"
    f.write_bytes(b"0")
    seen = []
    env.win._open_video = lambda rec, at=None: seen.append((rec["id"], at))
    return mkrec(path=str(f), **kw), seen


def _ask(w, q="Ne anlatıyor?"):
    w.sum_page.edit.setText(q)
    w.sum_page.ask_btn.click()


def test_ask_box_only_in_summary_view_and_validates_input(env):
    w = env.win
    w._open_summary(mkrec(n=0), gui.PAGE_MAIN)  # bölümsüz ama özetli
    p = w.sum_page
    assert p.edit.isVisible() and p.edit.maxLength() == 500 and p.edit.placeholderText() == "Bu videoya soru sor"
    assert not p.ask_btn.isEnabled() and not p.ans_btn.isVisible()
    p.edit.setText("   ")
    assert not p.ask_btn.isEnabled()
    p.edit.setText("soru")
    assert p.ask_btn.isEnabled()
    w._open_summary(mkrec("r2", status="failed"), gui.PAGE_MAIN)
    assert p.views.currentIndex() == 1 and not p.edit.isVisible()


def test_ask_box_works_in_narrow_mode(env, ask, monkeypatch):
    w = env.win
    monkeypatch.setattr(gui_summary.SummaryPage, "NARROW", 5000)
    _open(w, mkrec(n=3))
    settle()
    p = w.sum_page
    assert not p.lst.isVisible() and p.detail.stepper.isVisible() and p.edit.isVisible()
    ask.gate.set()
    p.edit.setText("soru")
    QTest.keyClick(p.edit, Qt.Key_Return)  # Enter de sorar
    wait_until(lambda: w.asker is None and p.ans and p.ans["state"] == "ok")
    assert p.detail.step_lbl.text() == "Yanıt" and ask.calls == [("r1", "soru")]


def test_answer_waits_then_shows_text_escaped_with_sources(env, ask):
    w = env.win
    _open(w, _videorec(env, n=3)[0])
    p = w.sum_page
    _ask(w)
    wait_until(lambda: ask.calls)
    texts = lambda: [lb.text() for lb in p.detail.findChildren(gui_summary.QLabel)]  # noqa: E731
    assert any(t.startswith("Yanıt hazırlanıyor…") for t in texts()) and "SORULAR VE YANITLAR" in texts() and "Ne anlatıyor?" in texts()
    assert not p.ask_btn.isEnabled() and p.edit.text() == ""  # gönderilince kutu boşalır
    assert p.lst.currentRow() == -1 and not p.lst.selectedItems() and p.tl.sel is None  # bölüm ya da Genel özet seçili görünmez
    ask.gate.set()
    wait_until(lambda: w.asker is None)
    settle()
    body = p.detail.body
    ans = [lb for lb in body.findChildren(gui_summary.QLabel) if "Yanıt" in lb.text() and "metni" in lb.text()][0]
    assert ans.textFormat() == Qt.RichText and "&lt;b&gt;metni&lt;/b&gt;" in ans.text()  # HTML yorumlanmaz
    assert "Dayandığı yerler" in texts() and "Birinci cümle." in texts() and p.edit.text() == ""
    assert [b.text() for b in body.findChildren(QPushButton)] == ["1:45", "16:39"]


def test_source_click_opens_player_at_that_second(env, ask):
    w = env.win
    ask.gate.set()
    rec, seen = _videorec(env, n=3)
    _open(w, rec)
    p = w.sum_page
    _ask(w)
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    settle()
    p.detail.body.findChildren(QPushButton)[0].click()
    assert seen == [("r1", 105.0)] and p.showing


def test_source_button_is_keyboard_reachable(env, ask):
    w = env.win
    ask.gate.set()
    rec, seen = _videorec(env, n=3)
    _open(w, rec)
    _ask(w)
    p = w.sum_page
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    settle()
    b = p.detail.body.findChildren(QPushButton)[0]
    assert b.focusPolicy() & Qt.TabFocus and "Birinci cümle." in b.accessibleName()
    QTest.keyClick(b, Qt.Key_Space)
    assert seen == [("r1", 105.0)]


def test_sources_are_plain_text_without_video(env, ask):
    w = env.win
    ask.gate.set()
    _open(w, mkrec(n=3))
    _ask(w)
    p = w.sum_page
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    settle()
    assert not p.detail.body.findChildren(QPushButton)
    assert "1:45" in [lb.text() for lb in p.detail.body.findChildren(gui_summary.QLabel)]


def test_list_click_always_opens_even_when_row_is_current(env, ask):
    w = env.win
    ask.gate.set()
    _open(w, mkrec(n=3))
    p = w.sum_page
    settle()
    _ask(w)
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    lst = p.lst

    def click(row):
        QTest.mouseClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, lst.visualItemRect(lst.item(row)).center())
    click(0)  # Genel özet
    assert not p.showing and p.sel is None and p.lst.currentRow() == 0 and "GENEL ÖZET" in [lb.text() for lb in p.detail.findChildren(gui_summary.QLabel)]
    p.ans_btn.click()
    click(2)
    assert p.sel == 1 and not p.showing
    p.pick(1)
    p.detail.show_overview(p.rec)  # içerik başka: aynı satıra tıklamak yine açmalı
    click(2)
    assert p.detail.step_lbl.text() == "Bölüm 2 / 3"


def test_esc_leaves_box_first_then_overview_then_back(env, ask):
    w = env.win
    ask.gate.set()
    _open(w, mkrec(n=3))
    p = w.sum_page
    p.edit.setFocus()
    QTest.keyClick(p.edit, Qt.Key_Escape)  # kutudayken sayfadan atmaz
    assert w.stack.currentIndex() == gui.PAGE_SUMMARY and not p.edit.hasFocus()
    _ask(w)
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    p.tl.setFocus()
    QTest.keyClick(p.tl, Qt.Key_Escape)  # yanıt görünümü -> genel özet
    assert not p.showing and p.sel is None and w.stack.currentIndex() == gui.PAGE_SUMMARY
    QTest.keyClick(p.tl, Qt.Key_Escape)
    assert w.stack.currentIndex() == gui.PAGE_MAIN


def test_navigation_while_waiting_then_back_to_answer(env, ask):
    w = env.win
    _open(w, mkrec(n=3))
    p = w.sum_page
    _ask(w)
    wait_until(lambda: ask.calls)
    p.pick(2)  # beklerken gezinti
    assert p.ans_btn.isVisible()
    ask.gate.set()
    wait_until(lambda: w.asker is None)
    assert p.ans["state"] == "ok" and p.sel == 2 and not p.showing  # ekrandaki bölümün üstüne yanıt basılmaz
    p.ans_btn.click()
    assert p.showing and p.detail.step_lbl.text() == "Yanıt"


def test_error_is_readable_and_question_returns_to_box(env, ask):
    w = env.win
    _open(w, mkrec(n=3))
    p = w.sum_page
    ask.err = "Ollama kapalı"
    ask.gate.set()
    _ask(w, "tekrar?")
    wait_until(lambda: w.asker is None)
    assert p.ans["state"] == "err" and p.edit.text() == "tekrar?" and p.ask_btn.isEnabled()
    assert any("Ollama kapalı" in lb.text() for lb in p.detail.findChildren(gui_summary.QLabel))
    ask.err = None
    p.ask_btn.click()
    wait_until(lambda: w.asker is None and p.ans["state"] == "ok")


def test_not_found_is_normal_text(env, ask):
    w = env.win
    ask.res = {"found": False, "text": "Bu bilgi videoda geçmiyor.", "sources": []}
    ask.gate.set()
    _open(w, mkrec(n=3))
    _ask(w)
    p = w.sum_page
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    labels = [lb for lb in p.detail.findChildren(gui_summary.QLabel) if "geçmiyor" in lb.text()]
    assert labels and labels[0].objectName() == "ptText" and not [b for b in p.detail.findChildren(QPushButton) if b.objectName() == "rowBtn"]
    assert "Dayandığı yerler" not in [lb.text() for lb in p.detail.findChildren(gui_summary.QLabel)]


def test_answer_for_other_record_goes_to_its_own_history(env, ask):
    w = env.win
    library.save(mkrec("r1"))
    library.save(mkrec("r2", title="Öteki"))
    w._open_rec("r1", gui.PAGE_MAIN)
    p = w.sum_page
    _ask(w)
    wait_until(lambda: ask.calls)
    w._open_rec("r2", gui.PAGE_MAIN)  # soru sürerken başka kayıt
    assert p.ans is None and p.edit.text() == "" and not p.ask_btn.isEnabled() and "Başka bir soru" in p.ask_note.text()
    ask.gate.set()
    wait_until(lambda: w.asker is None)
    assert p.ans is None and p.rec["id"] == "r2" and not p.ask_note.isVisible() and not p.ans_btn.isVisible()
    w._open_rec("r1", gui.PAGE_MAIN)  # geri dönünce yanıt kendi videosunda
    assert p.ans["state"] == "ok" and not p.showing and p.ans_btn.text() == "Sorular (1)" and p.ans_btn.isVisible()


def test_history_lists_all_questions_until_record_is_deleted(env, ask):
    w = env.win
    _open(w, mkrec(n=3))
    p = w.sum_page
    ask.gate.set()
    shown = lambda: [x.text() for i in range(p.detail.v.count()) if (x := p.detail.v.itemAt(i).widget()) and x.objectName() == "askQ"]  # noqa: E731
    for k in range(6):
        ask.err = "kopuk" if k == 2 else None  # 3. soru hata verir; sonraki soru onun yerine geçer
        _ask(w, f"Soru {k}")
        wait_until(lambda: w.asker is None)
    settle()
    assert [a["q"] for a in p.hist["r1"]] == ["Soru 0", "Soru 1", "Soru 3", "Soru 4", "Soru 5"]
    assert shown() == ["Soru 0", "Soru 1", "Soru 3", "Soru 4", "Soru 5"]
    bar = p.detail.scroll.verticalScrollBar()
    wait_until(lambda: not p.detail._pin)
    assert bar.maximum() > 0 and bar.value() == min(p.detail._last.y(), bar.maximum())  # en yeni soru görünür
    bar.setValue(0)
    settle()
    assert bar.value() == 0  # kullanıcı yukarı kaydırınca geri çekilmez
    p.pick(1)
    assert p.ans_btn.text() == "Sorular (5)"
    w._delete_rec("r1")
    assert "r1" not in p.hist


def test_same_record_reload_keeps_answer_and_box(env, ask):
    w = env.win
    ask.gate.set()
    _open(w, mkrec(n=3))
    p = w.sum_page
    _ask(w, "kalsın")
    wait_until(lambda: p.ans and p.ans["state"] == "ok")
    p.edit.setText("yeni taslak")
    w._load_summary(gui_summary.clean(mkrec(n=3)))
    assert p.ans and p.showing and p.edit.text() == "yeni taslak"
    w._load_summary(gui_summary.clean(mkrec("r9", n=3)))
    assert p.ans is None and not p.showing and p.edit.text() == ""


def test_ask_blocked_while_queue_or_retry_or_live_and_reopens(env, ask, retry):
    w = env.win
    library.save(mkrec("r1"))
    env.fake.gate = threading.Event()
    w._enqueue([("a", "A")])
    wait_until(lambda: w.worker is not None)
    w._open_rec("r1", gui.PAGE_MAIN)
    p = w.sum_page
    p.edit.setText("soru")
    assert not p.ask_btn.isEnabled() and "Altyazı kuyruğu çalışırken soru sorulamaz." == p.ask_note.text()
    w._start_ask("soru")
    assert w.asker is None
    env.fake.gate.set()
    wait_until(idle(w))
    assert p.ask_btn.isEnabled() and not p.ask_note.isVisible()  # iş bitince kendiliğinden açılır
    w.session = object()  # canlı mod
    w._sync_ask()
    assert not p.ask_btn.isEnabled() and "Canlı" in p.ask_note.text()
    w.session = None
    w._sync_ask()
    library.save(mkrec("r2", status="failed"))
    w._start_retry("r2")
    wait_until(lambda: retry.calls)
    w._sync_ask()
    assert not p.ask_btn.isEnabled() and "Özet hazırlanırken" in p.ask_note.text()
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    assert p.ask_btn.isEnabled()


def test_queue_and_retry_wait_while_asking_and_live_refuses(env, ask, retry):
    w = env.win
    library.save(mkrec("r1", status="ok"))
    w._open_rec("r1", gui.PAGE_MAIN)
    _ask(w)
    wait_until(lambda: ask.calls)
    w._enqueue([("a", "A")])
    w._start_retry("r1")
    w._toggle_live()
    settle()
    assert w.worker is None and w.retrier is None and w.session is None and states(w)[-1] == "wait"
    assert "Soru yanıtlanırken" in w.live_status.text()
    ask.gate.set()
    wait_until(lambda: w.asker is None and idle(w)())
    assert states(w)[-1] == "done"


def test_close_while_only_asking_does_not_prompt(env, ask, monkeypatch):
    w = env.win
    _open(w, mkrec(n=3))
    _ask(w)
    wait_until(lambda: ask.calls)
    monkeypatch.setattr(gui.AskWorker, "terminate", lambda self: ask.gate.set())
    assert w.close() and not env.dialogs.questions and w.asker.isFinished()


def test_ask_finishing_under_close_question_does_not_stick(env, ask, monkeypatch):
    w = env.win
    _open(w, mkrec(n=3))
    _ask(w)
    wait_until(lambda: ask.calls)
    w._enqueue([("b", "B")])  # kuyruk soru bitene kadar bekler: kapatınca soru çıkar
    settle()
    assert states(w) == ["wait"]

    def question(*a, **k):  # soru açıkken soru biter, olaylar işlenir
        ask.gate.set()
        wait_until(lambda: w.asker.isFinished())
        settle()
        return QMessageBox.No

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    assert not w.close()  # "Hayır": biten soru işlendi, durum takılı kalmadı, kuyruk sürdü
    wait_until(idle(w))
    assert w.asker is None and w.sum_page.ans["state"] == "ok" and states(w) == ["done"]


def test_segmented_follows_screen_reader(env):
    """Ekran okuyucunun seçimi (tıklama olmadan toggle) sayfayı ve ayarı değiştirir; koddan seçim sinyal yaymaz."""
    from PySide6.QtGui import QAccessible, QAccessibleActionInterface

    w = env.win
    b = w.seg.group.button(1)
    QAccessible.queryAccessibleInterface(b).actionInterface().doAction(QAccessibleActionInterface.toggleAction())
    assert w.card_live.isVisible() and not w.card_dl.isVisible()
    w.save_seg.group.button(1).toggle()
    assert w.cfg.live_save is False
    got = []
    w.seg.changed.connect(got.append)
    w.seg.set_index(0)
    assert got == [] and w.seg.index() == 0
    w.seg.group.button(1).click()
    assert got == [1]
