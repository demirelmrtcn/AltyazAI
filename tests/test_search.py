import json

import numpy as np
import pytest

from altyazai import ask as A
from altyazai import library as L
from altyazai import search as S
from altyazai import translate as T
from altyazai.config import Config


@pytest.fixture(autouse=True)
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "lib")
    monkeypatch.setattr(L, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(S, "_cache", {})
    monkeypatch.setattr(A, "preflight", lambda cfg: None)
    monkeypatch.setattr(S.ollama, "status", lambda cfg, m: "no_model")
    return tmp_path


def save(rid, title, rows, **kw):
    L.save({"id": rid, "title": title, "created": kw.pop("created", rid),
            "segments": [[i * 5.0, i * 5.0 + 4, en, tr] for i, (en, tr) in enumerate(rows)]} | kw)


def test_fold_turkish_and_diacritics():
    save("a", "IŞIK ve İnternet", [("Hello there.", "Özet geçiyorum.")])
    assert [h["kind"] for h in S.find("ışık")] == ["title"] and S.find("isik internet")[0]["id"] == "a"
    h = S.find("ozet")[0]
    assert (h["kind"], h["t"], h["text"]) == ("line", 0.0, "Özet geçiyorum.")
    assert S.find("HELLO")[0]["text"] == "Hello there."
    assert S.find("zet") == [] and S.find("  ") == [] and S.find("yokböyle") == []


def test_multiword_within_neighbouring_lines():
    save("a", "T", [("the gradient", ""), ("x", ""), ("descent step", ""), ("y", ""), ("y", ""), ("y", ""), ("alpha", ""), ("y", ""), ("y", ""), ("omega", "")])
    assert [(h["t"], h["kind"]) for h in S.find("gradient descent")] == [(0.0, "line")]
    assert S.find("alpha omega") == []


def test_ranking_and_fairness():
    save("a", "Kedi", [("cat", "kedi")] * 10, created="1")
    save("b", "Başka", [("cat", "kedi")] * 10, created="2", summary="Kedi üzerine.",
         chapters=[{"start": 5, "title": "Kediler", "points": [{"t": 7, "text": "Kedi uyur."}]}])
    hits = S.find("kedi")
    assert (hits[0]["id"], hits[0]["kind"]) == ("a", "title")
    assert [h["id"] for h in hits[:6]] == ["a"] * 3 + ["b"] * 3
    assert [h["kind"] for h in hits[3:6]] == ["chapter", "chapter", "summary"]
    assert len(S.find("kedi", limit=4)) == 4


def test_changes_and_deletes_are_seen(lib):
    save("a", "Elma", [])
    assert S.find("elma")
    save("a", "Armut ağacı", [])
    assert S.find("armut") and not S.find("elma")
    (lib / "lib" / "bozuk.json").write_text("{", encoding="utf-8")
    L.delete("a")
    assert S.find("armut") == []


def model(monkeypatch, out):
    calls = []
    monkeypatch.setattr(T, "_call", lambda system, user, *a, **k: calls.append(user) or out)
    return calls


def test_answer_all_sources_across_records(monkeypatch):
    save("a", "Bir", [("alpha", "a")], created="2")
    save("b", "İki", [("beta", "b"), ("gamma", "c")], created="1")
    calls = model(monkeypatch, "Cevap.\nKAYNAK: 3, 1, 99")
    r = S.answer_all("soru?", Config())
    assert r == {"answer": "Cevap.", "found": True,
                 "sources": [{"id": "a", "title": "Bir", "t": 0.0}, {"id": "b", "title": "İki", "t": 5.0}]}
    assert "Kayıt: Bir\n1: alpha" in calls[0] and "Kayıt: İki\n2: beta\n3: gamma" in calls[0]
    model(monkeypatch, "YOK")
    assert S.answer_all("soru?", Config()) == {"answer": S.NOT_FOUND, "sources": [], "found": False}


def test_answer_all_empty_library(monkeypatch):
    with pytest.raises(RuntimeError, match="döküm yok"):
        S.answer_all("soru?", Config())


def big(monkeypatch):
    monkeypatch.setattr(A, "FULL_CHARS", 100)
    save("a", "Yemek", [("we cook rice", "pilav pişiriyoruz")] * 40)
    save("b", "Uzay", [("filler words", "dolgu")] * 40 + [("the telescope mirror", "teleskobun aynası")] + [("filler words", "dolgu")] * 40)


def test_selection_without_embeddings(monkeypatch):
    big(monkeypatch)
    calls = model(monkeypatch, "C.\nKAYNAK: 1")
    S.answer_all("Teleskopta ayna nasıl?", Config())
    assert "telescope" in calls[0] and "rice" not in calls[0]
    model(monkeypatch, "olmamalı")
    assert not S.answer_all("zürafa?", Config())["found"]  # eşleşme yoksa model çağrılmaz


def test_selection_with_embeddings_is_cached_and_tolerates_corruption(monkeypatch):
    big(monkeypatch)
    batches = []

    def embed(cfg, texts):
        batches.append(len(texts))
        return np.array([[1.0, 0.0] if ("telescope" in t or "query:" in t) else [0.0, 1.0] for t in texts])

    monkeypatch.setattr(S.ollama, "status", lambda cfg, m: "ok")
    monkeypatch.setattr(A, "_embed", embed)
    calls = model(monkeypatch, "C.\nKAYNAK: 1")
    S.answer_all("soru?", Config())
    assert "telescope" in calls[0] and len(batches) == 3  # iki kayıt + soru
    S.answer_all("soru?", Config())
    assert len(batches) == 4  # yalnız soru
    L.embed_path("a").write_bytes(b"bozuk")
    S.answer_all("soru?", Config())
    assert len(batches) == 6
    L.delete("a")
    assert not L.embed_path("a").exists()


def test_embedding_work_per_question_is_bounded(monkeypatch):
    big(monkeypatch)
    batches = []
    monkeypatch.setattr(S, "NEW_WINDOWS", 1)
    monkeypatch.setattr(S.ollama, "status", lambda cfg, m: "ok")
    monkeypatch.setattr(A, "_embed", lambda cfg, texts: batches.append(len(texts)) or np.ones((len(texts), 2)))
    model(monkeypatch, "C.\nKAYNAK: 1")
    S.answer_all("teleskop?", Config())
    assert len(batches) == 2 and L.embed_path("b").exists() and not L.embed_path("a").exists()  # bir kayıt + soru
    S.answer_all("teleskop?", Config())
    assert L.embed_path("a").exists()
