import re
import urllib.error

import numpy as np
import pytest

from altyazai import ask as A
from altyazai import translate as T
from altyazai.config import Config


def rec(n=20, text="sentence"):
    return {"segments": [[i * 2.0, i * 2.0 + 1, f"{text} {i + 1}", f"Cümle {i + 1}"] for i in range(n)]}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(A, "preflight", lambda cfg: None)
    monkeypatch.setattr(A, "_idx", None)


def model(monkeypatch, *outs):
    calls = []
    it = iter(outs)

    def fake(system, user, cfg, timeout=600, think=False, num_ctx=8192):
        calls.append((user, num_ctx))
        return next(it)
    monkeypatch.setattr(T, "_call", fake)
    return calls


@pytest.mark.parametrize("out,nums", [
    ("Cevap.\nKAYNAK: 3, 5", [3, 5]),
    ("Cevap.\n**KAYNAK:** 3", [3]),
    ("Cevap.\n[KAYNAK: 4-6]", [4, 5, 6]),
    ("Cevap.\nKaynak: 3, 99, 5", [3, 5]),  # verilmemiş numara atılır
])
def test_parse_variants(monkeypatch, out, nums):
    model(monkeypatch, out)
    r = A.answer(rec(), "soru?", Config())
    assert r["found"] and r["text"] == "Cevap."
    assert [s["t"] for s in r["sources"]] == [(n - 1) * 2.0 for n in nums]
    assert r["sources"][0]["text"] == f"Cümle {nums[0]}"


@pytest.mark.parametrize("out", ["YOK", "yok.", "**YOK**\nKAYNAK: YOK", "KAYNAK: YOK", "Belirtilmiyor.\n\nYOK"])
def test_not_found(monkeypatch, out):
    model(monkeypatch, out)
    assert A.answer(rec(), "soru?", Config()) == {"found": False, "text": A.NOT_FOUND, "sources": []}


def test_text_containing_yok_is_found(monkeypatch):
    model(monkeypatch, "Bu konuda bir sınır yok, her plan çalışır.\nKAYNAK: 2")
    assert A.answer(rec(), "soru?", Config())["found"]


def test_retry_when_no_sources(monkeypatch):
    calls = model(monkeypatch, "Cevap.", "Cevap.\nKAYNAK: 7")
    r = A.answer(rec(), "soru?", Config())
    assert len(calls) == 2 and A.RETRY in calls[1][0]
    assert [s["t"] for s in r["sources"]] == [12.0]


def test_no_sources_after_retry_returns_empty_sources(monkeypatch):
    model(monkeypatch, "Cevap.", "Cevap.", )
    r = A.answer(rec(), "soru?", Config())
    assert r["found"] and r["text"] == "Cevap." and r["sources"] == []


def test_sources_sorted_unique_max5(monkeypatch):
    model(monkeypatch, "C.\nKAYNAK: 9, 2, 9, 4, 6, 8, 3, 5")
    assert [s["t"] for s in A.answer(rec(), "q", Config())["sources"]] == [2.0, 6.0, 10.0, 14.0, 16.0]  # modelin ilk 5'i, zamana göre


def test_question_checks_and_limit(monkeypatch):
    with pytest.raises(RuntimeError):
        A.answer(rec(), "   ", Config())
    calls = model(monkeypatch, "C.\nKAYNAK: 1")
    A.answer(rec(), "x" * 900, Config())
    assert calls[0][0].rsplit("Soru: ", 1)[1] == "x" * A.MAX_QUESTION + A.LANG


def test_bad_record():
    for bad in ({}, {"segments": []}, {"segments": [[1, 2]]}):
        with pytest.raises(RuntimeError):
            A.answer(bad, "q", Config())


def test_short_video_sends_everything(monkeypatch):
    calls = model(monkeypatch, "C.\nKAYNAK: 1")
    A.answer(rec(5), "q", Config())
    assert calls[0][1] == A.CTX_FULL and all(f"{i}: sentence {i}" in calls[0][0] for i in range(1, 6))


def test_long_video_selects_windows_and_caches_index(monkeypatch):
    monkeypatch.setattr(A, "FULL_CHARS", 100)
    r = rec(200)
    embedded = []

    def fake_embed(cfg, texts):
        embedded.append(len(texts))
        # pencere vektörü: ilk cümle numarası etrafında; sorgu 100. cümleyi arar
        if texts[0].startswith("task:"):
            return np.array([[1.0, 0.0]])
        out = []
        for t in texts:
            first = int(re.search(r"\d+", t)[0])
            out.append([1.0, abs(first - 100) / 200])
        v = np.array(out)
        return v / np.linalg.norm(v, axis=1, keepdims=True)
    monkeypatch.setattr(A, "_embed", fake_embed)
    calls = model(monkeypatch, "C.\nKAYNAK: 100", "C.\nKAYNAK: 100", "C.\nKAYNAK: 100")
    out = A.answer(r, "q", Config())
    user, ctx = calls[0]
    assert ctx == A.CTX_PART and "100: sentence 100" in user and "1: sentence 1\n" not in user and "200: sentence 200" not in user and user.count("sentence") < 60
    assert out["sources"][0]["t"] == 198.0
    A.answer(r, "q2", Config())
    assert embedded == [50, 1, 1]  # ikinci soruda yalnız sorgu gömüldü
    A.answer(rec(200, "other"), "q3", Config())  # içerik değişti: yeniden indeksle
    assert embedded[3] == 50


def test_embed_batches_and_missing_model(monkeypatch):
    sizes = []
    monkeypatch.setattr(A, "_post", lambda cfg, p, b: sizes.append(len(b["input"])) or {"embeddings": [[1.0, 0.0]] * len(b["input"])})
    assert A._embed(Config(), ["a"] * 130).shape == (130, 2) and sizes == [64, 64, 2]

    def missing(*a):
        raise urllib.error.HTTPError("u", 404, "nf", {}, None)
    monkeypatch.setattr(A, "_post", missing)
    with pytest.raises(RuntimeError, match="ollama pull embeddinggemma"):
        A._embed(Config(), ["a"])


def test_claude_sends_all_and_limits(monkeypatch):
    cfg = Config(provider="anthropic")
    monkeypatch.setattr(A, "FULL_CHARS", 10)
    calls = model(monkeypatch, "C.\nKAYNAK: 1")
    A.answer(rec(50), "q", cfg)
    assert "50: sentence 50" in calls[0][0]
    monkeypatch.setattr(A, "CLAUDE_CHARS", 100)
    with pytest.raises(RuntimeError, match="uzun"):
        A.answer(rec(50), "q", cfg)


def test_errors_are_turkish_runtime(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("timed out")
    monkeypatch.setattr(T, "_call", boom)
    with pytest.raises(RuntimeError, match="yanıt vermedi"):
        A.answer(rec(), "q", Config())

    def http(*a, **k):
        raise urllib.error.HTTPError("u", 500, "x", {}, None)
    monkeypatch.setattr(T, "_call", http)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        A.answer(rec(), "q", Config())

    def down(cfg):
        raise RuntimeError("Ollama'ya ulaşılamadı")
    monkeypatch.setattr(A, "preflight", down)
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        A.answer(rec(), "q", Config())


def test_explanation_with_source_yok_is_not_found():
    assert A._parse("Metinde bir avantaj belirtilmemektedir.\nKAYNAK: YOK", {1, 2})[2]
    assert A._parse("Öneri yapılmamıştır.\n**KAYNAK: YOK**", {1, 2})[2]
    assert not A._parse("Ek ücret yok, plan yeterli.\nKAYNAK: 2", {1, 2})[2]


def test_short_sentences_count_numbering_and_bad_time_is_rejected(monkeypatch):
    seen = []
    monkeypatch.setattr(A, "_select", lambda segs, q, cfg: seen.append(len(segs)) or [1, 2])
    model(monkeypatch, "Cevap.\nKAYNAK: 1")
    short = {"segments": [[i, i + 1, "x" * 20, "c"] for i in range(1800)]}  # 36 bin karakter ama 1800 numara: bütünü sığmaz
    assert A.answer(short, "soru?", Config())["found"] and seen == [1800]
    with pytest.raises(RuntimeError, match="döküm yok"):
        A.answer({"segments": [[None, 1, "a", "b"]]}, "soru?", Config())


def test_live_record_not_found_and_empty_translation(monkeypatch):
    r = rec()
    r["source"], r["segments"][0][3] = "live", ""
    model(monkeypatch, "YOK", "C.\nKAYNAK: 1")
    assert A.answer(r, "soru?", Config())["text"] == A.NOT_FOUND_LIVE
    assert A.answer(r, "soru?", Config())["sources"][0]["text"] == "sentence 1"
