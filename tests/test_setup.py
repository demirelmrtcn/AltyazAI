"""Model kurulum kartı, indirme ve sözlük sayfası: sahte ollama ve sözlük (env fixture), offscreen Qt."""
import threading

import pytest
from PySide6.QtWidgets import QMessageBox

from altyazai import config, gui
from test_gui import _ask, _open, ask, env, idle, mkrec, settle, states, wait_until  # noqa: F401


class Puller:
    """Kapı açılana ya da iptal edilene kadar süren sahte indirme."""

    def __init__(self):
        self.calls, self.gate, self.err, self.cancel_seen = [], threading.Event(), None, False

    def __call__(self, cfg, model, on_progress, cancelled):
        self.calls.append(model)
        on_progress("indiriliyor", 0.42)
        while not self.gate.wait(0.01):
            if cancelled():
                self.cancel_seen = True
                return
        if self.err:
            raise RuntimeError(self.err)


@pytest.fixture
def pull(env):
    p = Puller()
    env.ollama.pull = p
    yield p
    p.gate.set()


def check(env, result, model="gemma4:e4b"):
    env.ollama.status = lambda cfg, m: result
    env.win._check_setup()
    card = env.win.setup_card
    wait_until(lambda: env.win._setup == ("" if result == "ok" else result))
    settle()
    return card


def downloading(env):
    check(env, "no_model").get_btn.click()
    wait_until(lambda: env.win.setup_card.pct.text() == "%42")


def test_missing_model_card_and_size_only_for_default(env):
    w = env.win
    card = check(env, "no_model")
    assert card.isVisible() and card.title.text() == "Çeviri modeli kurulu değil (gemma4:e4b, yaklaşık 9,5 GB)"
    assert card.get_btn.isVisible() and not card.stop_btn.isVisible() and not card.bar.isVisible()
    assert card.geometry().bottom() <= card.parentWidget().height() and w.height() >= w.minimumHeight()
    w.cfg = config.Config(ollama_model="llama3")
    w._render_setup()
    assert card.title.text() == "Çeviri modeli kurulu değil (llama3)"


def test_no_server_card_opens_site_and_rechecks(env, monkeypatch):
    urls = []
    monkeypatch.setattr(gui, "open_url", urls.append)
    card = check(env, "no_server")
    assert card.title.text() == "Ollama çalışmıyor ya da kurulu değil" and card.site_btn.isVisible()
    card.site_btn.click()
    assert urls == [gui.OLLAMA_URL]
    env.ollama.status = lambda cfg, m: "ok"
    card.check_btn.click()
    wait_until(lambda: not card.isVisible())


def test_claude_has_no_card_and_stale_check_is_ignored(env):
    w = env.win
    gate, done = threading.Event(), threading.Event()

    def slow(cfg, model):
        assert gate.wait(5)
        done.set()
        return "no_model"

    env.ollama.status = slow
    w._check_setup()
    w._show_page(gui.PAGE_SETTINGS)
    w.provider.set_index(1)
    w._save()
    gate.set()
    assert done.wait(5)
    for _ in range(20):
        settle()
    assert w._setup == "" and not w.setup_card.isVisible()


def test_failed_job_triggers_check(env):
    w = env.win
    env.ollama.status = lambda cfg, m: "no_model"
    env.fake.fail = {"a"}
    w._enqueue([("a", "A")])
    wait_until(lambda: w.setup_card.isVisible())


def test_queue_waits_for_download_then_starts(env, pull):
    w = env.win
    downloading(env)
    w._enqueue([("a", "A")])
    settle()
    assert states(w) == ["wait"] and w.worker is None and w.qlist.isVisible()
    assert "bitince başlar" in w.setup_card.note.text() and w.setup_card.bar.isVisible()
    pull.gate.set()
    wait_until(lambda: states(w) == ["done"] and idle(w)())
    assert not w.setup_card.isVisible() and pull.calls == ["gemma4:e4b"]


def test_stop_says_it_resumes_and_queue_runs(env, pull):
    w = env.win
    downloading(env)
    w._enqueue([("a", "A")])
    w.setup_card.stop_btn.click()
    wait_until(lambda: w._pull is None and idle(w)() and states(w) == ["done"])
    assert pull.cancel_seen and "kaldığı yerden" in w.setup_card.note.text() and w.setup_card.get_btn.isVisible()


def test_download_failure_shows_message_and_job_reports_error(env, pull):
    w = env.win
    pull.err, env.fake.fail = "disk dolu", {"a"}
    downloading(env)
    w._enqueue([("a", "A")])
    pull.gate.set()
    wait_until(lambda: states(w) == ["fail"] and idle(w)())
    settle()
    assert "boom a" in w.meta.text() and w.setup_card.note.text() == "İndirilemedi: disk dolu"


def test_switching_provider_cancels_download(env, pull):
    w = env.win
    downloading(env)
    w._show_page(gui.PAGE_SETTINGS)
    w.provider.set_index(1)
    w._save()
    assert w._pull is None and not w.setup_card.isVisible()
    wait_until(lambda: pull.cancel_seen)


def test_close_during_download_cancels_without_question(env, pull):
    w = env.win
    downloading(env)
    thread = w._pull.thread
    assert w.close() and not env.dialogs.questions
    assert pull.cancel_seen and not thread.is_alive()


def test_ask_embed_model_one_click(env, ask, pull):
    w = env.win

    def answer(rec, q, cfg):
        raise RuntimeError("Uzun videolarda soru sormak için bir kez çalıştır: ollama pull embeddinggemma")

    import sys
    sys.modules["altyazai.ask"].answer = answer
    _open(w, mkrec(n=3))
    _ask(w)
    p = w.sum_page
    wait_until(lambda: p.model_btn.isVisible())
    assert p.ans["state"] == "err" and "ollama pull" not in str(p.ans)
    p.model_btn.click()
    wait_until(lambda: "%42" in p.ask_note.text())
    assert p.model_btn.text() == "Durdur" and pull.calls == ["embeddinggemma"]
    pull.gate.set()
    wait_until(lambda: w._pull is None)
    assert not p.model_btn.isVisible() and "yeniden sorabilirsin" in p.ask_note.text()


def test_settings_edits_survive_glossary_and_save(env):
    w = env.win
    w._show_page(gui.PAGE_SETTINGS)
    w.whisper.setText("yarım")
    w._show_page(gui.PAGE_GLOSSARY)
    g = w.gloss_page
    g.edit.setPlainText("prompt\nweights = ağırlıklar")
    g.save_btn.click()
    assert w.stack.currentIndex() == gui.PAGE_SETTINGS and w.whisper.text() == "yarım"
    assert env.gloss["text"] == "prompt\nweights = ağırlıklar" and not env.dialogs.questions
    w._show_page(gui.PAGE_GLOSSARY)
    assert g.edit.toPlainText() == env.gloss["text"] and not g.dirty()


def test_unsaved_glossary_is_asked_for_back_and_close(env):
    w = env.win
    w._show_page(gui.PAGE_GLOSSARY)
    g = w.gloss_page
    g.edit.setPlainText("x")
    env.dialogs.answer = QMessageBox.No
    g.back_btn.click()
    assert w.stack.currentIndex() == gui.PAGE_GLOSSARY and g.edit.toPlainText() == "x"
    assert not w.close() and len(env.dialogs.questions) == 2 and g.edit.toPlainText() == "x"
    env.dialogs.answer = QMessageBox.Yes
    g.back_btn.click()
    assert w.stack.currentIndex() == gui.PAGE_SETTINGS and env.gloss["text"] == ""


def test_glossary_save_error_keeps_text(env, monkeypatch):
    def boom(text):
        raise OSError("salt okunur")

    monkeypatch.setattr(config, "write_user_glossary", boom)
    w = env.win
    w._show_page(gui.PAGE_GLOSSARY)
    g = w.gloss_page
    g.edit.setPlainText("x")
    g.save_btn.click()
    assert w.stack.currentIndex() == gui.PAGE_GLOSSARY and g.edit.toPlainText() == "x" and g.dirty()
    assert "salt okunur" in g.error.text() and g.error.isVisible()


def test_open_url_hides_our_qt_settings(monkeypatch):
    import os
    seen = []
    monkeypatch.setenv("QT_PLUGIN_PATH", "bizim")
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda u: seen.append("QT_PLUGIN_PATH" in os.environ))
    gui.open_url("https://example.invalid")
    assert seen == [False] and os.environ["QT_PLUGIN_PATH"] == "bizim"
