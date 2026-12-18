import random

from altyazai import translate as T
from altyazai.config import Config
from altyazai.subtitles import Segment, merge_sentences, parse_vtt, read_srt, split_all, split_segment, write_srt


def test_srt_roundtrip(tmp_path):
    segs = [Segment(0.0, 1.5, "Merhaba"), Segment(3661.25, 3662.0, "İki\nsatır? hayır")]
    write_srt(segs, tmp_path / "a.srt")
    got = read_srt(tmp_path / "a.srt")
    assert [(s.start, s.end) for s in got] == [(0.0, 1.5), (3661.25, 3662.0)]
    assert got[1].text == "İki satır? hayır"


def test_vtt():
    vtt = "WEBVTT\nKind: captions\n\n00:00:01.000 --> 00:00:02.500 align:start\n<c>Hello</c> there\n\n00:02.500 --> 00:04.000\nWorld\n"
    got = parse_vtt(vtt)
    assert [(s.start, s.end, s.text) for s in got] == [(1.0, 2.5, "Hello there"), (2.5, 4.0, "World")]


def test_split():
    text = " ".join(["word"] * 40)  # 199 karakter, 20 sn
    parts = split_segment(Segment(0, 20, text))
    assert len(parts) > 1 and all(p.end - p.start <= 6.01 for p in parts)
    assert all(len(l) <= 42 and p.text.count("\n") <= 1 for p in parts for l in p.text.split("\n"))
    assert " ".join(p.text.replace("\n", " ") for p in parts) == text
    assert parts[0].start == 0 and abs(parts[-1].end - 20) < 1e-6
    assert split_segment(Segment(0, 2, "short")) == [Segment(0, 2, "short")]


def test_split_fuzz():
    rng = random.Random(1)
    for _ in range(300):
        text = " ".join("x" * rng.randint(1, 30) + rng.choice(["", "", ",", ".", ";"]) for _ in range(rng.randint(1, 60)))
        parts = split_segment(Segment(5, 5 + rng.uniform(1, 30), text))
        for p in parts:
            lines = p.text.split("\n")
            assert len(lines) <= 2 and all(len(l) <= 42 for l in lines)
        assert all(a.end <= b.start + 1e-9 and a.start < a.end for a, b in zip(parts, parts[1:]))
        assert " ".join(p.text.replace("\n", " ") for p in parts) == text


def test_split_at_comma():
    parts = split_segment(Segment(0, 5, "This is the first part of it, and this is the second part"))
    assert len(parts) == 1 and parts[0].text.split("\n")[0].endswith(",")


def test_parse_vtt_cleanup():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n[Music]\n\n00:00:02.000 --> 00:00:03.000\n(laughter)\n\n" \
          "00:00:03.000 --> 00:00:04.000\n>> Tom &amp; Jerry &gt;&gt; fun\n"
    assert [s.text for s in parse_vtt(vtt)] == ["Tom & Jerry fun"]


def test_parse_numbered():
    assert T.parse_numbered("1: a\n2: b\nc", 2) == ["a", "b c"]
    assert T.parse_numbered("1: a", 2) is None
    assert T.parse_numbered("1: a\n3: c", 2) is None
    assert T.parse_numbered("1: sayı\n3.5 milyon dolar", 1) == ["sayı 3.5 milyon dolar"]


def test_translate_one_fallback(monkeypatch):
    monkeypatch.setattr(T, "_call", lambda *a, **k: "Merhaba\ndünya 2: tamam")
    assert T.translate_one("hi", Config()) == "Merhaba dünya 2: tamam"
    monkeypatch.setattr(T, "_call", lambda *a, **k: "1) Selam\ndünya")
    assert T.translate_one("hi", Config()) == "Selam dünya"


def test_translate_retry_and_glossary(monkeypatch):
    calls = []

    def fake(system, user, cfg, timeout=600):
        calls.append((system, user))
        if "Çevrilecek satırlar:\n1: We use RAG here\n" in user and "MUTLAKA" not in system:
            return "1: Burada geri getirme destekli üretim kullanıyoruz\n2: Hoş geldiniz"
        if "MUTLAKA" in system:
            return "1: Burada RAG kullanıyoruz"
        return "\n".join(f"{i}: tr{i}" for i in range(1, user.count("\n") + 1))

    monkeypatch.setattr(T, "_call", fake)
    out = T.translate(["We use RAG here", "Welcome"], Config())
    assert out == ["Burada RAG kullanıyoruz", "Hoş geldiniz"]
    assert any("MUTLAKA" in s and "RAG" in s for s, _ in calls)


def test_translate_line_by_line_fallback(monkeypatch):
    # grup çıktısı hep bozuk; tek satırlık istekler çalışır
    def fake(system, user, cfg, timeout=600):
        return "1: tamam" if "\n2:" not in user else "bozuk"

    monkeypatch.setattr(T, "_call", fake)
    assert T.translate(["a", "b", "c"], Config()) == ["tamam"] * 3


def test_missing_terms():
    assert T.missing_terms("Machine learning is fun", "makine öğrenmesi eğlenceli") == ["machine learning"]
    assert T.missing_terms("I paint a pair", "ben") == []  # kelime sınırı: 'AI' içinde 'pair' eşleşmez


def test_merge_sentences_then_split():
    segs = [Segment(0, 3, "Instead, feed data into an"), Segment(3, 6, "algorithm to improve. Next"), Segment(6, 9, "sentence here?")]
    got = merge_sentences(segs)
    assert [(s.start, s.end, s.text) for s in got] == [(0, 9, "Instead, feed data into an algorithm to improve. Next sentence here?")]
    assert len(merge_sentences([Segment(0, 2, "One."), Segment(2, 4, "Two?")])) == 2
    long = merge_sentences([Segment(i, i + 1, "word " * 30) for i in range(10)])  # noktasız: üst sınırda kesilir
    assert all(len(s.text) <= 300 for s in long) and len(long) > 1
    tr = split_all([Segment(0, 20, " ".join(["kelime"] * 40))])  # çeviriden sonra bölme: kelime ortasından değil
    assert all(set(p.text.split()) == {"kelime"} for p in tr)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(tr, tr[1:]))
