from types import SimpleNamespace as NS

import numpy as np

from altyazai import transcribe as TR


class FakeModel:
    device, name = "cpu", "m"

    def __init__(self, speech_sec, spoken, sung):
        self.speech_sec, self.spoken, self.sung, self.calls = speech_sec, spoken, sung, []

    def transcribe(self, audio, language, vad_filter, **kw):
        self.calls.append(vad_filter)
        rows = self.spoken if vad_filter else self.sung
        return iter([NS(start=i, end=i + 1, text=t, avg_logprob=lp) for i, (t, lp) in enumerate(rows)]), NS(duration_after_vad=self.speech_sec)


AUDIO = np.zeros(16000 * 100, np.float32)


def texts(m):
    return [s.text for s in TR._fw(m, AUDIO)]


def test_music_falls_back_without_vad():
    m = FakeModel(0, [], [("la la some lyrics", -0.3), ("garbage tail", -2.7), ("Thank you.", -0.2)])
    assert texts(m) == ["la la some lyrics"]  # düşük olasılıklı ve uydurma satırlar elenir
    assert m.calls == [True, False]


def test_speech_keeps_single_vad_pass():
    m = FakeModel(80, [("normal talk here", -0.2)], [("x " * 50, -0.1)])
    assert texts(m) == ["normal talk here"] and m.calls == [True]


def test_sparse_speech_kept_unless_clearly_more_lyrics():
    assert texts(FakeModel(10, [("a short real talk", -0.2)], [("a short real talk ok", -0.2)])) == ["a short real talk"]
    assert texts(FakeModel(10, [("hello", -0.2)], [("many sung words in here", -0.2)])) == ["many sung words in here"]
