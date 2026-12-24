"""Videoya özgü terim listesi ve sözlük birleştirme. Ağ ve model yok."""
import pytest

from altyazai import config as C
from altyazai import terms as X
from altyazai import translate as T
from altyazai.config import Config


@pytest.fixture(autouse=True)
def userdir(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "config_dir", lambda: tmp_path / "cfg")


LINES = [f"Then you open a new session and run the skill file {'now' if i % 2 else 'today'}." for i in range(50)]


def test_user_glossary_read_write_and_parse():
    assert C.read_user_glossary() == ""
    C.write_user_glossary("skill\n# yorum\ngradient descent = dik iniş\n")
    assert C.read_user_glossary().startswith("skill") and not list((C.config_dir()).glob("*.tmp"))
    assert T.parse_glossary("\ufeffA\r\n\r\n = boş\r\nb =\r\n  c  d = x  y\r\n#e") == {"A": "A", "b": "b", "c d": "x y"}


def test_priority_and_fresh_read():
    assert T.load_glossary()["neural network"] == "neural network"
    C.write_user_glossary("Neural Network = sinir ağı\n")
    g = T.load_glossary({"neural network": "neural network", "session": "session"})
    assert g["Neural Network"] == "sinir ağı" and "neural network" not in g and g["session"] == "session"
    assert T.missing_terms("A neural network.", "Bir sinir ağı.") == []
    C.write_user_glossary("")
    assert T.missing_terms("A neural network.", "Bir sinir ağı.") == ["neural network"]


def test_mapped_phrase_hides_inner_keep_term():
    C.write_user_glossary("gradient descent = dik iniş\n")
    assert T.missing_terms("Use gradient descent.", "Dik inişi kullan.") == []


def test_unreadable_user_glossary_is_ignored():
    C.user_glossary_path().parent.mkdir(parents=True)
    C.user_glossary_path().write_bytes(b"\xfd\xfe\xff")
    assert "LLM" in T.load_glossary()
    with pytest.raises(UnicodeError):
        C.read_user_glossary()


def test_prompt_lists_only_present_entries(monkeypatch):
    C.write_user_glossary("run = koştur\nbanana\n")
    systems = []
    monkeypatch.setattr(T, "_call", lambda s, u, c, timeout=600: systems.append(s) or "1: session run")
    T.translate(["Run the session."], Config(), terms={"session": "session", "widget": "widget"})
    assert "session" in systems[0] and "run = koştur" in systems[0]
    assert "banana" not in systems[0] and "widget" not in systems[0]


def test_extract_labels_and_drops_malformed(monkeypatch):
    def fake(system, user, cfg, timeout=600, think=False):
        nums = dict(line.split(": ", 1)[::-1] for line in user.split("\n\n")[1].splitlines())
        return f"{nums['skill file']}: T\n{nums['open']}: O\n999: T\njunk\nuydurma = beceri"

    monkeypatch.setattr(T, "_call", fake)
    assert X.extract(LINES, Config()) == {"skill file": "skill file"}


def test_extract_skips_short_and_survives_errors(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError

    monkeypatch.setattr(T, "_call", boom)
    assert X.extract(LINES, Config()) == {} and X.extract(LINES[:10], Config()) == {}
