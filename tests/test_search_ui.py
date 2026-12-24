"""Videolarım'da arama/soru ve canlı kayıt ekranları: sahte arama ve sahte canlı oturum, offscreen Qt."""
import sys
import threading
import types

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

import altyazai
from altyazai import gui, gui_summary, library, live
from test_gui import Retry, btns, env, mkrec, retry, settle, wait_until  # noqa: F401


def live_rec(rid="live-1", status="failed", **kw):
    base = dict(source="live", title="Canlı kayıt, 24 Aralık 2026 15:40", status=status, reason="Özet henüz çıkarılmadı",
                segments=[[0.0, 4.0, "Hello.", "Merhaba."], [10.0, 14.0, "Bye.", "Güle güle."], [40.0, 44.0, "End.", ""]],
                duration=44.0, summary="", chapters=[])
    return mkrec(rid, **(base | kw))


class Search:
    def __init__(self):
        self.gate, self.err, self.asked, self.queries, self.hits = threading.Event(), None, [], [], []
        self.answer = {"answer": "<b>Yanıt</b>", "found": True, "sources": [{"id": "r1", "title": "Ders", "t": 65.0}]}

    def find(self, query, limit=50):
        self.queries.append(query)
        return [h for h in self.hits if query.lower() in h["text"].lower()]

    def answer_all(self, question, cfg):
        self.asked.append(question)
        assert self.gate.wait(5)
        if self.err:
            raise RuntimeError(self.err)
        return self.answer


@pytest.fixture
def search(monkeypatch):
    s = Search()
    mod = types.ModuleType("altyazai.search")
    mod.find, mod.answer_all = s.find, s.answer_all
    monkeypatch.setitem(sys.modules, "altyazai.search", mod)
    monkeypatch.setattr(altyazai, "search", mod, raising=False)
    yield s
    s.gate.set()


def hit(rid, t, text, kind="line", title="Ders"):
    return {"id": rid, "title": title, "t": t, "text": text, "kind": kind}


def library_page(env):
    env.win._show_page(gui.PAGE_LIBRARY)
    settle()
    return env.win.lib_page


def texts(w):
    return [lb.text() for lb in w.findChildren(QLabel) if lb.isVisible()]


def hit_buttons(p):
    return [b for b in p.found.findChildren(QPushButton) if b.isVisible() and not b.text()]


def typed(p, q):
    p.query.setText(q)
    wait_until(lambda: not p._timer.isActive())
    settle()


def test_typing_searches_debounced_and_empty_box_restores_list(env, search):
    library.save(mkrec("r1"))
    library.save(live_rec())
    search.hits = [hit("r1", 105.0, "kedi burada"), hit("r1", None, "kedi özeti", "summary"), hit("live-1", 10.0, "kedi <i>", "line"),
                   hit("yok", 1.0, "kedi silinmiş")]
    p = library_page(env)
    assert p.views.currentIndex() == 0 and p.search_box.isVisible() and not p.ask_btn.isEnabled()
    for q in ("k", "ke", "kedi"):
        p.query.setText(q)
    assert not search.queries  # her tuşta aranmaz
    wait_until(lambda: search.queries)
    settle()
    assert search.queries == ["kedi"] and p.views.currentIndex() == 2 and p.ask_btn.isEnabled()
    assert "3 sonuç, 2 kayıtta" in texts(p) and "kedi <i>" in texts(p) and len(hit_buttons(p)) == 3
    typed(p, "zürafa")
    assert any(t.startswith("Aramada eşleşme yok") for t in texts(p)) and not hit_buttons(p)
    QTest.keyClick(p.query, Qt.Key_Escape)
    assert p.query.text() == "" and p.views.currentIndex() == 0 and btns(p, "İzle")


def test_hit_opens_player_at_second_or_summary_when_no_video(env, search):
    f = env.tmp / "v.mkv"
    f.write_bytes(b"0")
    library.save(mkrec("r1", path=str(f)))
    library.save(live_rec())
    search.hits = [hit("r1", 105.0, "kedi bir"), hit("live-1", 10.0, "kedi iki")]
    seen = []
    env.win._open_video = lambda rec, at=None: seen.append((rec["id"], at))
    p = library_page(env)
    typed(p, "kedi")
    by_id = {b.accessibleName().split()[-1]: b for b in hit_buttons(p)}
    by_id["bir"].click()
    assert seen == [("r1", 105.0)]
    by_id["iki"].click()
    settle()
    sp = env.win.sum_page
    assert env.win.stack.currentIndex() == gui.PAGE_SUMMARY and seen == [("r1", 105.0)]
    assert sp.lines.isVisible() and sp.lines.currentRow() == 1
    sp.back.emit()
    settle()
    assert env.win.stack.currentIndex() == gui.PAGE_LIBRARY and p.query.text() == "kedi"


def test_ask_all_shows_answer_with_sources_and_hides_it_when_query_changes(env, search):
    library.save(mkrec("r1"))
    p = library_page(env)
    typed(p, "kedi")
    QTest.keyClick(p.query, Qt.Key_Return)  # soru işareti yok: model çağrılmaz
    assert env.win.asker is None
    typed(p, "kedi nerede?")
    QTest.keyClick(p.query, Qt.Key_Return)
    wait_until(lambda: search.asked)
    assert search.asked == ["kedi nerede?"] and not p.ask_btn.isEnabled()
    assert any(t.startswith("Yanıt hazırlanıyor") for t in texts(p))
    typed(p, "başka")
    assert "Önceki soru yanıtlanıyor." == p.ask_note.text() and not any(t.startswith("Yanıt hazırlanıyor") for t in texts(p))
    search.gate.set()
    wait_until(lambda: env.win.asker is None)
    settle()
    assert not any("Yanıt&" in t or "&lt;b&gt;" in t for t in texts(p))  # eski yanıt yeni yazının altında görünmez
    typed(p, "kedi nerede?")
    assert any("&lt;b&gt;Yanıt" in t for t in texts(p)) and "Dayandığı yerler" in texts(p)
    seen = []
    env.win._open_video = lambda rec, at=None: seen.append((rec["id"], at))
    hit_buttons(p)[0].click()  # video yok: özet açılır
    assert env.win.stack.currentIndex() == gui.PAGE_SUMMARY and not seen


def test_ask_all_error_is_shown_and_blocks_follow_queue_live_and_writer(env, search):
    library.save(mkrec("r1"))
    w = env.win
    p = library_page(env)
    typed(p, "soru?")
    for attr, note in (("worker", "kuyruğu"), ("retrier", "Özet hazırlanırken"), ("session", "Canlı"), ("writer", "Videoya yazılırken")):
        setattr(w, attr, object())
        w._sync_ask()
        assert not p.ask_btn.isEnabled() and note in p.ask_note.text()
        w._start_ask_all("soru?")
        assert w.asker is None
        setattr(w, attr, None)
    w._sync_ask()
    search.err = "Ollama çalışmıyor."
    search.gate.set()
    p.ask_btn.click()
    wait_until(lambda: w.asker is None and p.qa["state"] == "err")
    settle()
    assert "Yeniden sorabilirsin." in texts(p) and any("Ollama çalışmıyor." in t for t in texts(p)) and p.query.text() == "soru?"


def test_missing_model_offers_download_in_library(env, search):
    library.save(mkrec("r1"))
    env.ollama.status = lambda cfg, model: "no_model"
    started = []
    env.win._start_pull = started.append
    p = library_page(env)
    typed(p, "x")
    env.win._check_setup()
    wait_until(lambda: p.model_btn.isVisible())
    p.model_btn.click()
    assert started == [env.win.cfg.ollama_model]


class Session(QObject):
    text, status, error, finished = Signal(str), Signal(str), Signal(str), Signal()
    result: str | None = "live-1"
    saved = 0

    def __init__(self, cfg):
        super().__init__()

    def start(self):
        pass

    def stop(self):
        pass

    def wait(self, timeout):
        pass

    def save(self):
        Session.saved += 1
        if self.result:
            library.save(live_rec(self.result))
        return self.result


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(gui, "LiveSession", Session)
    Session.result, Session.saved = "live-1", 0
    return Session


def live_tab(env):
    env.win.seg.set_index(1)
    env.win._sync_segment()
    settle()


def test_live_stop_saves_and_offers_summary_without_starting_it(env, session, retry):
    w = env.win
    live_tab(env)
    assert w.live_opts.isVisible() and not w.saved_box.isVisible() and "Ses saklanmaz" in w.save_note.text()
    w.live_btn.click()
    assert "kaydediliyor" in w.save_note.text() and not w.save_seg.isEnabled()
    w.live_btn.click()
    w.session.finished.emit()
    settle()
    assert w.saved_box.isVisible() and w.saved_lbl.text() == "Canlı kayıt Videolarım'a eklendi" and w.save_seg.isEnabled()
    assert not retry.calls and w.retrier is None  # kendiliğinden pahalı iş yok
    w.open_saved_btn.click()
    settle()
    sp = w.sum_page
    assert sp.msg_h.text() == "Bu kaydın özeti yok" and sp.retry_btn.text() == "Özet çıkar" and sp.lines.count() == 3
    assert not sp.open_btn.isVisible() and sp.lines.isVisible()
    sp.back.emit()
    w.sum_btn.click()
    wait_until(lambda: retry.calls == ["live-1"])
    retry.gate.set()
    wait_until(lambda: w.retrier is None)
    settle()
    assert sp.views.currentIndex() == 0 and sp.text_btn.isVisible() and not sp.open_btn.isVisible()
    sp.text_btn.click()
    settle()
    assert sp.lines.isVisible() and sp.text_btn.text() == "Özete dön" and not sp.msg_h.isVisible()
    QTest.keyClick(sp.lines, Qt.Key_Escape)
    assert sp.views.currentIndex() == 0 and w.stack.currentIndex() == gui.PAGE_SUMMARY
    w._show_page(gui.PAGE_MAIN)
    assert not w.sum_btn.isVisible() and w.open_saved_btn.isVisible()  # özet hazır: yeniden özetle yok
    w._delete_rec("live-1")
    w._show_page(gui.PAGE_MAIN)
    assert not w.saved_box.isVisible()


def test_nothing_shown_when_nothing_saved_and_switch_persists(env, session):
    w = env.win
    session.result = None
    live_tab(env)
    w.save_seg.group.button(1).click()
    assert not w.cfg.live_save and not gui.Config.load().live_save and "hiçbir şey kalmaz" in w.save_note.text()
    w.live_btn.click()
    assert w.save_note.text() == "Bu oturum kaydedilmiyor."
    w.live_btn.click()
    w.session.finished.emit()
    settle()
    assert session.saved == 1 and not w.saved_box.isVisible()


def test_close_while_live_saves_once(env, session):
    w = env.win
    live_tab(env)
    w.live_btn.click()
    s = w.session
    w.close()
    s.finished.emit()  # geç gelen sinyal ikinci kez kaydetmez
    assert session.saved == 1 and library.load("live-1")


def test_recover_does_not_delay_window_and_announces(env, monkeypatch):
    gate = threading.Event()

    def recover():
        assert gate.wait(5)
        library.save(live_rec("live-9"))
        return ["live-9"]

    monkeypatch.setattr(live, "recover", recover)
    w = gui.MainWindow()  # recover sürerken pencere kurulur
    w.show()
    w.seg.set_index(1)
    w._sync_segment()
    assert not w.saved_box.isVisible()
    gate.set()
    wait_until(lambda: w.saved_box.isVisible())
    assert "Yarım kalan" in w.saved_lbl.text()
    w.close()


def test_live_record_row_in_library(env, retry):
    library.save(live_rec())
    p = library_page(env)
    assert not btns(p, "İzle") and btns(p, "Özet çıkar") and "Canlı kayıt · 44 sn · Özet yok" in texts(p)
    btns(p, "Yazı")[0].click()
    settle()
    assert env.win.stack.currentIndex() == gui.PAGE_SUMMARY and env.win.sum_page.lines.isVisible() and not retry.calls
    env.win.sum_page.back.emit()
    settle()
    btns(p, "Kaydı sil")[0].click()
    settle()
    assert "Kaydın yazısı ve özeti silinir, geri alınamaz." in texts(p)
    btns(p, "Kaydı sil")[0].click()
    assert library.load("live-1") is None
    assert gui_summary.clean(live_rec(status="ok", summary="s", reason=""))["status"] == "ok"
