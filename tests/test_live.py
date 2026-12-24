import os
import re
import threading
import time
from collections import deque

import numpy as np
import pytest
from PySide6.QtCore import Qt

from altyazai import library, live
from altyazai.capture import RATE, resample
from altyazai.config import Config
from altyazai.live import CARRY_IDLE_S, PENDING_MAX, Joiner, Segmenter, drain, is_hallucination


def tone(sec):
    return (0.3 * np.sin(2 * np.pi * 220 * np.arange(int(RATE * sec)) / RATE)).astype(np.float32)


def sil(sec):
    return np.zeros(int(RATE * sec), np.float32)


def test_segmenter_counts():
    audio = np.concatenate([sil(1), tone(2), sil(1), tone(0.1), sil(1), tone(2), sil(1)])
    seg, out = Segmenter(), []
    for i in range(0, len(audio), 1600):
        out += seg.feed(audio[i:i + 1600])
    assert len(out) == 2  # 0.1 sn'lik parça atılır
    assert all(1.9 < len(a) / RATE < 2.8 and not cut for a, cut, *_ in out)


def test_segmenter_max_cut():
    out = Segmenter().feed(np.concatenate([tone(13), sil(1)]))
    assert len(out) == 3 and max(len(a) for a, *_ in out) <= 6 * RATE
    assert [cut for _, cut, *_ in out] == [True, True, False]  # son parça sessizlikle biter


def test_resample_length():
    assert abs(len(resample(np.zeros(48000 * 2, np.float32), 48000, 2)) - 16000) <= 1  # 1 sn stereo
    assert len(resample(np.zeros(4800, np.float32), 48000, 1)) == 1600


def test_hallucination():
    assert is_hallucination("Thank you.") and is_hallucination(" Thanks for watching! ") and is_hallucination("")
    assert not is_hallucination("Thank you for the RAG pipeline explanation.")


def test_pending_drops_oldest():
    pending, got, stop = deque(maxlen=PENDING_MAX), [], threading.Event()
    pending.extend(range(5))  # çeviri yavaşken biriken parçalar
    drain(pending, stop, lambda x: (got.append(x), len(got) == PENDING_MAX and stop.set()))
    assert got == [3, 4]


def test_segmenter_preroll():
    out = Segmenter().feed(np.concatenate([sil(1), tone(1), sil(1)]))
    assert len(out) == 1 and 1.6 < len(out[0][0]) / RATE < 1.8  # 1 sn + 0.2 ön tampon + 0.5 sessizlik


def test_mac_model_names():
    from altyazai.transcribe import _mlx_repo
    assert _mlx_repo("large-v3-turbo") == "mlx-community/whisper-large-v3-turbo"
    assert _mlx_repo("small") == "mlx-community/whisper-small-mlx"
    assert _mlx_repo("me/custom") == "me/custom"


def test_joiner_merges_cut_sentence():
    j = Joiner()
    assert j.push("Overfitting happens when the model memorizes the training.", True, 0) is None
    assert j.push("data.", False, 1) == "Overfitting happens when the model memorizes the training data."


def test_joiner_short_piece_waits_then_flushes():
    j = Joiner()
    assert j.push("Okay, so.", False, 0) is None  # 2 kelime: tek başına satır olmaz
    assert j.flush(CARRY_IDLE_S / 2) is None
    assert j.push("Let us look at the loss.", False, 1) == "Okay, so. Let us look at the loss."
    assert j.push("Right.", False, 5) is None
    assert j.flush(5 + CARRY_IDLE_S) == "Right." and j.flush(99) is None


def test_joiner_short_piece_waits_while_speaking():
    j = Joiner()
    assert j.push("Okay, so.", False, 0) is None
    assert j.flush(5, speaking=True) is None  # sonraki parça 2 sn'den uzun sürüyor
    assert j.flush(5.5) is None
    assert j.push("Let us look at the loss.", False, 6) == "Okay, so. Let us look at the loss."
    long = "one two three four five"
    assert j.push(long, True, 10) is None and j.flush(10 + CARRY_IDLE_S, speaking=True) == long


def test_joiner_does_not_hold_forever():
    j, words = Joiner(), " ".join(["word"] * 15)
    assert j.push(words, True, 0) is None and j.push(words, True, 1) is None
    assert j.push(words, True, 2) is not None  # 45 kelime: kesik olsa da beklemeden çevrilir


def test_drain_calls_idle_when_empty():
    pending, stop, calls = deque(), threading.Event(), []
    drain(pending, stop, None, lambda: (calls.append(1), stop.set()))
    assert calls == [1]


def test_live_stops_after_repeated_failures(monkeypatch):
    """Parçalar arasında boş kalan süre hata sayacını sıfırlamamalı (ör. Ollama kapalıyken oturum durmalı)."""
    from altyazai import transcribe, translate

    class FakeCapture:
        n = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self):
            time.sleep(0.12)  # işçi parçalar arasında boşta kalsın
            self.n += 1
            return np.concatenate([tone(1), sil(1)]) if self.n <= 2 * live.MAX_FAILS else sil(0.1)

    def fail(*a, **k):
        raise RuntimeError("Ollama kapalı")

    class Seg:
        text = "this is a full sentence"

    monkeypatch.setattr(live, "Capture", FakeCapture)
    monkeypatch.setattr(transcribe, "transcribe", lambda *a, **k: [Seg()])
    monkeypatch.setattr(translate, "translate_one", fail)
    session, errors = live.LiveSession(Config(live_save=False)), []
    session.error.connect(errors.append, Qt.DirectConnection)
    session.start()
    session.wait(5)
    session.stop()
    assert errors and "üst üste" in errors[0]


def feed(seg, audio):
    out = []
    for i in range(0, len(audio), 1600):
        chunk = audio[i:i + 1600]
        out += seg.feed(chunk, (i + len(chunk)) / RATE)
    return out


def test_segmenter_times_follow_audio():
    out = feed(Segmenter(), np.concatenate([sil(3), tone(2), sil(1), tone(1), sil(1)]))
    spans = [(round(a, 1), round(b, 1)) for _, _, a, b in out]
    assert spans == [(2.8, 5.0), (5.8, 7.0)]  # 0.2 sn ön tampon; sondaki sessizlik sayılmaz


def test_joiner_keeps_span_of_carried_pieces():
    j = Joiner()
    assert j.push("Okay, so.", False, 0, 1.0, 2.0) is None
    assert j.push("Let us look at the loss.", False, 1, 4.0, 6.0) and (j.start, j.end) == (1.0, 6.0)
    assert j.push("Now we look at the data.", False, 2, 8.0, 9.0) and (j.start, j.end) == (8.0, 9.0)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "library_dir", lambda: tmp_path / "lib")
    monkeypatch.setattr(library, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(live, "cache_dir", lambda: tmp_path / "cache")
    return tmp_path


def session(n=4, step=12.0, **cfg):
    s = live.LiveSession(Config(**cfg))
    for i in range(n):
        s._record(i * step, i * step + 2, f"line {i}", f"satır {i}")
    return s


def test_save_writes_record_and_removes_journal(lib):
    s = session()
    journal = library.journal_path(s.id)
    assert journal.is_file() and live.recover() == [] and journal.is_file()  # süren oturuma dokunulmaz
    rid = s.save()
    r = library.load(rid)
    assert rid == s.id == s.save() and not journal.exists()
    assert r["source"] == "live" and r["path"] == "" and r["duration"] == 38 and r["status"] == "failed"
    assert re.fullmatch(r"Canlı kayıt, \d{1,2} \w+ \d{4} \d\d:\d\d", r["title"])
    assert r["segments"][1] == [12.0, 14.0, "line 1", "satır 1"]
    s._record(99, 100, "late", "geç")  # kayıttan sonra gelen satır günlüğü diriltmez
    assert not journal.exists()


@pytest.mark.parametrize("n,step", [(2, 40.0), (4, 3.0)])
def test_short_session_not_saved(lib, n, step):
    s = session(n, step)
    assert s.save() is None and library.list_records() == [] and not library.journal_path(s.id).exists()


def test_live_save_off_writes_nothing(lib):
    s = session(live_save=False)
    assert s.save() is None and not (lib / "cache").exists() and library.list_records() == []


def test_recover_crashed_session_with_truncated_line(lib):
    s = session()
    os.close(s._fd)  # süreç öldü: kilit kalktı
    with library.journal_path(s.id).open("ab") as f:
        f.write(b'[60.0, 61.0, "half')
    assert live.recover() == [s.id] and live.recover() == []
    assert len(library.load(s.id)["segments"]) == 4 and not library.journal_path(s.id).exists()


def test_disk_error_does_not_break_live(lib, monkeypatch):
    monkeypatch.setattr(library, "cache_dir", lambda: lib / "file")
    (lib / "file").write_text("x")
    s = session()
    assert len(s.lines) == 4 and s.save() == s.id  # günlük yazılamasa da kayıt bellekten çıkar


def test_run_records_shown_and_failed_lines(lib, monkeypatch):
    from altyazai import transcribe, translate

    pieces = [np.concatenate([tone(1), sil(1)])] * 3

    class FakeCapture:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self):
            time.sleep(0.15)
            return pieces.pop() if pieces else sil(0.1)

    texts = iter(["this is the first sentence.", "this is the second sentence.", "this is the third sentence."])

    def tr(en, *a, **k):
        if "second" in en:
            raise RuntimeError("çevrilemedi")
        return "TR " + en

    class Seg:
        def __init__(self, t):
            self.text = t

    monkeypatch.setattr(live, "Capture", FakeCapture)
    monkeypatch.setattr(transcribe, "transcribe", lambda a, *x, **k: [Seg(next(texts))] if np.abs(a).max() > 0 else [])
    monkeypatch.setattr(translate, "translate_one", tr)
    s, shown = live.LiveSession(Config()), []
    s.text.connect(shown.append, Qt.DirectConnection)
    s.start()
    end = time.monotonic() + 5
    while len(s.lines) < 3 and time.monotonic() < end:
        time.sleep(0.05)
    s.stop()
    s.wait(5)
    assert [r[3][:2] for r in s.lines] == ["TR", "", "TR"] and len(shown) == 2
    assert all(0 <= a < b for a, b, *_ in s.lines)
