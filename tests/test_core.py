import random
import re
import subprocess

import pytest

from altyazai import translate as T
from altyazai.config import Config, cache_dir
from altyazai.subtitles import Segment, embed, ffmpeg_exe, fix_timing, merge_sentences, parse_vtt, read_srt, split_all, split_segment, write_srt


@pytest.fixture(autouse=True)
def no_user_glossary(monkeypatch):
    monkeypatch.setattr(T, "read_user_glossary", lambda: "")  # gerçek kişisel sözlük okunmasın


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
    assert len(parts) > 1 and all(p.end - p.start <= 7.01 for p in parts)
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
    assert [s.text for s in got] == ["Instead, feed data into an algorithm to improve. Next", "sentence here?"]
    assert len(merge_sentences([Segment(0, 2, "One."), Segment(2, 4, "Two?")])) == 2
    long = merge_sentences([Segment(i, i + 1, "word " * 30) for i in range(10)])  # noktasız: üst sınırda kesilir
    assert all(len(s.text) <= 300 for s in long) and len(long) > 1
    tr = split_all([Segment(0, 20, " ".join(["kelime"] * 40))])  # çeviriden sonra bölme: kelime ortasından değil
    assert all(set(p.text.split()) == {"kelime"} for p in tr)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(tr, tr[1:]))


def test_missing_terms_forms():
    assert T.missing_terms("how neural networks learn", "sinir ağları nasıl öğrenir") == ["neural network"]
    assert T.missing_terms("how neural networks learn", "neural network'ler nasıl öğrenir") == []
    assert T.missing_terms("the gradient of it", "gradient'i budur") == []
    assert T.missing_terms("calculus", "kalkülüs") == ["calculus"]
    assert T.missing_terms("the gradient", "eğim (gradient) budur") == ["gradient"]  # parantezli çeviri
    assert T.missing_terms("(AI) works", "(AI) çalışır") == []


def test_fix_timing():
    segs = [Segment(0, 1, "x" * 17), Segment(1.5, 1.7, "kısa"), Segment(10, 10.2, "y" * 85), Segment(10.3, 12, "z")]
    got = fix_timing(segs)
    assert abs(got[0].end - 1.2) < 1e-9 and abs(got[1].end - 2.7) < 1e-9  # yeterli süre / sonrakine boşluk varken uzar
    assert all(a.end <= b.start - 0.1 + 1e-9 for a, b in zip(got[2:], got[3:]))
    assert got[2].start >= 9.5 and got[2].end <= 10.2 + 1e-9  # sığmayan: sonraki 10.3'te, en çok 0.5 sn öne çekilir
    assert all(a.end <= b.start for a, b in zip(got, got[1:]))


def test_shorten(monkeypatch):
    srcs = ["How neural networks learn", "The gradient is nice", "Short"]
    trs = ["neural network'lerin nasıl öğrendiğini hep birlikte uzun uzun görelim", "gradient'in çok ama çok güzel bir şey olduğunu söyleyelim", "Kısa"]
    seen = []

    def fake(system, user, cfg, timeout=600):
        seen.append(user)
        return "1: [en fazla 45 karakter] neural network'ler nasıl öğrenir\n2: eğim güzeldir"  # 2. satır terim (gradient) kaybeder

    monkeypatch.setattr(T, "_call", fake)
    got = T.shorten(srcs, trs, [3.0, 3.0, 3.0], Config())
    assert got == ["neural network'ler nasıl öğrenir", trs[1], "Kısa"]
    assert "[en fazla 45 karakter]" in seen[0] and "3:" not in seen[0]  # yalnız limit üstü satırlar gider


def test_download_hook_monotonic():
    from altyazai.pipeline import _download_hook
    got = []
    hook = _download_hook(lambda s, f: got.append(f))
    info = {"requested_formats": [{}, {}]}
    for name in ("v.mp4", "a.m4a"):
        for b in range(0, 101, 5):
            hook({"status": "downloading", "filename": name, "downloaded_bytes": b, "total_bytes": 100, "info_dict": info})
    assert got == sorted(got) and got[0] >= 0.02 and abs(got[-1] - 0.15) < 1e-9


def test_translate_resume(monkeypatch):
    seen = []
    monkeypatch.setattr(T, "_call", lambda s, u, c, timeout=600: seen.append(u) or "\n".join(f"{i}: x" for i in range(1, u.count("\n") + 1)))
    texts = [f"t{i}" for i in range(T.GROUP + 3)]
    part = [f"eski{i}" for i in range(T.GROUP)]
    saved = []
    out = T.translate(texts, Config(), resume=part, checkpoint=saved.append)
    assert out[:T.GROUP] == part and len(out) == len(texts) and len(seen) == 1 and len(saved) == 1


def test_cache_dir(monkeypatch, tmp_path):
    import sys
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert cache_dir() == tmp_path / "AltyazAI" / "isler"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    assert cache_dir() == tmp_path / "c" / "AltyazAI" / "isler"


# --- embed: imageio-ffmpeg'in ürettiği küçük gerçek dosyalarla ---

def _ff(*args):
    r = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _subs(path):
    """(dil, varsayılan mı, codec) listesi; ffmpeg -i çıktısından."""
    err = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8").stderr
    return [(re.search(r"\((\w+)\)", l.split("Subtitle")[0]).group(1), "(default)" in l, l.split("Subtitle: ")[1].split()[0])
            for l in err.splitlines() if "Subtitle:" in l]


def _streams(path):
    err = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8").stderr
    return re.findall(r"Stream #0:\d+\S*: (\w+):", err)


def _media(tmp_path):
    srt = tmp_path / "tr.srt"
    write_srt([Segment(0, 1, "Merhaba")], srt)
    en = tmp_path / "en.srt"
    write_srt([Segment(0, 1, "Hello")], en)
    base = ["-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", "-f", "lavfi", "-i", "sine=d=1"]
    plain = tmp_path / "plain.mp4"
    _ff(*base, "-c:v", "mpeg4", "-c:a", "aac", plain)
    movtext = tmp_path / "movtext.mp4"
    _ff(*base, "-i", en, "-map", 0, "-map", 1, "-map", 2, "-c:v", "mpeg4", "-c:a", "aac", "-c:s", "mov_text",
        "-metadata:s:s:0", "language=eng", movtext)
    mkv = tmp_path / "en.mkv"
    _ff(*base, "-i", en, "-map", 0, "-map", 1, "-map", 2, "-c:v", "mpeg4", "-c:a", "aac", "-c:s", "srt",
        "-metadata:s:s:0", "language=eng", "-disposition:s:0", "default", mkv)
    return srt, plain, movtext, mkv


def test_embed_real_files(tmp_path):
    srt, plain, movtext, mkv = _media(tmp_path)
    src_bytes = {p: p.read_bytes() for p in (plain, movtext, mkv)}

    out = embed(plain, srt, tmp_path / "o1.mkv")  # altyazısız kaynak
    assert _subs(out) == [("tur", True, "subrip")]

    out = embed(movtext, srt, tmp_path / "o2.mkv")  # mov_text srt'ye çevrilir, Türkçe ilk ve tek varsayılan
    assert _subs(out) == [("tur", True, "subrip"), ("eng", False, "subrip")]

    out = embed(mkv, srt, tmp_path / "o3.mkv")  # kaynağın varsayılan İngilizcesi varsayılan kalmaz
    assert _subs(out) == [("tur", True, "subrip"), ("eng", False, "subrip")]
    assert _streams(out).count("Video") == 1 and _streams(out).count("Audio") == 1
    assert all(p.read_bytes() == b for p, b in src_bytes.items())  # kaynaklara dokunulmadı


def test_embed_no_reencode_and_no_data(tmp_path):
    srt, plain, *_ = _media(tmp_path)
    tc = tmp_path / "tc.mp4"
    _ff("-i", plain, "-c", "copy", "-timecode", "01:00:00:00", tc)  # tmcd veri kanalı
    assert "Data" in _streams(tc)
    out = embed(tc, srt, tmp_path / "o.mkv")
    assert "Data" not in _streams(out) and _subs(out)[0][:2] == ("tur", True)


def test_embed_unembeddable_falls_back(tmp_path, monkeypatch):
    from altyazai import subtitles as S
    srt, plain, movtext, _ = _media(tmp_path)
    monkeypatch.setattr(S, "_subtitle_codecs", lambda p: ["bogus_codec"])  # yanlış codec bildirimi -> ilk deneme patlar
    out = embed(movtext, srt, tmp_path / "o.mkv")
    assert _subs(out) == [("tur", True, "subrip")]  # kaynak altyazısı bırakıldı, iş çökmedi


def test_vtt_hls_duplicate_cues_without_blank_line():
    vtt = ("WEBVTT\n\n00:00:26.000 --> 00:00:28.000\nso here we are\n\n"
           "00:00:28.491 --> 00:00:30.904\nin all of X\n00:00:28.491 --> 00:00:30.904\nin all of X\n\n"
           "00:00:30.904 --> 00:00:33.000\nnext line\n00:00:33.000 --> 00:00:35.000\nand another\n")
    got = parse_vtt(vtt)
    assert [(s.start, s.text) for s in got] == [(26.0, "so here we are"), (28.491, "in all of X"), (30.904, "next line"), (33.0, "and another")]
    assert not any("-->" in s.text for s in got)


def test_srt_index_not_in_text_and_repeats_dropped():
    srt = "1\n00:00:01,000 --> 00:00:02,000\nHello\n2\n00:00:02,000 --> 00:00:03,000\n42\n\n3\n00:00:03,000 --> 00:00:04,000\nBye\n"
    from altyazai.subtitles import _parse
    assert [s.text for s in _parse(srt)] == ["Hello", "42", "Bye"]  # gerçek metin '42' kalır, sıra numarası karışmaz
    same = "00:00:01.000 --> 00:00:02.000\nA\n\n00:00:01.000 --> 00:00:02.000\nA\n\n00:00:02.000 --> 00:00:03.000\nA\n"
    assert len(_parse(same)) == 2  # yalnız aynı zaman + metin tekrarı atılır


def test_think_falls_back_when_model_cannot_think(monkeypatch):
    import io
    import json
    import urllib.error
    sent = []

    def urlopen(req, timeout=None):
        sent.append(json.loads(req.data)["think"])
        if sent[-1]:
            raise urllib.error.HTTPError(req.full_url, 400, "does not support thinking", {}, None)
        return io.BytesIO(b'{"message": {"content": "tamam"}}')
    monkeypatch.setattr(T.urllib.request, "urlopen", urlopen)
    assert T._call("s", "u", Config(provider="ollama"), think=True) == "tamam" and sent == [True, False]


def test_glossary_hash_only_comments_whole_lines():
    assert T.parse_glossary("# not\n  # not\nC#\nF# = F diyez\n\n=x") == {"C#": "C#", "F#": "F diyez"}
