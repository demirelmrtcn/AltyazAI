import json
import sys

from altyazai import library as L
from altyazai.config import library_dir


def rec(i, created):
    return {"version": 1, "id": i, "title": "T", "created": created, "status": "ok"}


def test_save_load_list_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "lib")
    L.save(rec("a" * 16, "2026-01-01T10:00:00+03:00"))
    L.save(rec("b" * 16, "2026-02-01T10:00:00+03:00"))
    (tmp_path / "lib" / "bozuk.json").write_text("{bozuk", encoding="utf-8")
    (tmp_path / "lib" / "liste.json").write_text("[1]", encoding="utf-8")
    assert [r["id"] for r in L.list_records()] == ["b" * 16, "a" * 16]  # yeniden eskiye, bozuklar atlanır
    assert L.load("a" * 16)["title"] == "T" and L.load("yok") is None
    L.delete("a" * 16)
    L.delete("a" * 16)  # yoksa hata yok
    assert [r["id"] for r in L.list_records()] == ["b" * 16]
    assert not list((tmp_path / "lib").glob("*.tmp"))


def test_unicode_and_empty_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "yok")
    assert L.list_records() == []
    L.save(rec("c" * 16, "x") | {"summary": "Türkçe özet ğüşiöç"})
    assert "ğüşiöç" in (tmp_path / "yok" / ("c" * 16 + ".json")).read_text(encoding="utf-8")
    assert json.loads((tmp_path / "yok" / ("c" * 16 + ".json")).read_text(encoding="utf-8"))["version"] == 1


def test_library_dir_per_platform(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert library_dir() == tmp_path / "AltyazAI" / "kutuphane"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    assert library_dir() == tmp_path / "d" / "AltyazAI" / "kutuphane"


def test_delete_leaves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "lib")
    monkeypatch.setattr(L, "cache_dir", lambda: tmp_path / "cache")
    L.save(rec("d" * 16, "x"))
    for p in (L.journal_path("d" * 16), L.embed_path("d" * 16), L._path("d" * 16).with_suffix(".json.tmp")):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    L.delete("d" * 16)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]
