import threading
from collections import deque

import numpy as np

from altyazai.capture import RATE, resample
from altyazai.live import PENDING_MAX, Segmenter, drain, is_hallucination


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
    assert all(1.9 < len(o) / RATE < 2.8 for o in out)


def test_segmenter_max_cut():
    out = Segmenter().feed(np.concatenate([tone(13), sil(1)]))
    assert len(out) == 3 and max(len(o) for o in out) <= 6 * RATE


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
    assert len(out) == 1 and 1.6 < len(out[0]) / RATE < 1.8  # 1 sn + 0.2 ön tampon + 0.5 sessizlik


def test_mac_model_names():
    from altyazai.transcribe import _mlx_repo
    assert _mlx_repo("large-v3-turbo") == "mlx-community/whisper-large-v3-turbo"
    assert _mlx_repo("small") == "mlx-community/whisper-small-mlx"
    assert _mlx_repo("me/custom") == "me/custom"
