"""Bölüm + özet: sahte modelle davranış; gerçek ffmpeg ile mkv bölümleri."""
import re
import subprocess

import pytest

from altyazai import insights as I
from altyazai import pipeline as P
from altyazai import subtitles as S
from altyazai import translate as T
from altyazai.config import Config
from altyazai.subtitles import Segment, write_srt

from test_core import _ff, _media, _streams, _subs


def segs(n=100, step=10.0):
    return [Segment(i * step, i * step + step, f"Sentence number {i + 1} about topic.") for i in range(n)]


class Model:
    """Numaralı satırlara göre davranan sahte model; calls: (system adı, user)."""

    def __init__(self, every=25):
        self.every, self.calls, self.script = every, [], {}

    def __call__(self, system, user, cfg, timeout=600, **k):
        kind = next((k for k, v in (("seg", I._SEG), ("points", I._POINTS), ("summary", I._SUMMARY), ("titles", I._TITLES), ("sec", I._SEC), ("retitle", I._RETITLE)) if v == system), None)
        if kind is None:  # altyazı çevirisi (özet çağrıları değil)
            lines = user.split("Çevrilecek satırlar:\n")[1].splitlines()
            return "\n".join(f"{n}: {l.split(': ', 1)[1]} tr" for n, l in enumerate(lines, 1))
        self.calls.append((kind, user))
        if kind in self.script and self.script[kind]:
            return self.script[kind].pop(0)
        nums = [int(n) for n in re.findall(r"^(\d+): ", user, re.M)]
        if kind == "seg":
            return "\n".join(f"{n}: Başlık {n}" for n in nums if (n - 1) % self.every == 0)
        if kind == "points":
            return f"{nums[0]}: ilk nokta\n{nums[len(nums) // 2]}: ikinci nokta"
        if kind == "sec":
            return "1, 3"
        if kind == "retitle":
            return f"Yeni Başlık {self.n('retitle')}."
        if kind == "titles":
            return "\n".join(f"{n}: TR {n}" for n in nums)
        return "Bu video test içindir. İkinci cümle burada."

    def n(self, kind):
        return sum(1 for k, _ in self.calls if k == kind)


@pytest.fixture
def model(monkeypatch):
    m = Model()
    monkeypatch.setattr(T, "_call", m)
    return m


def test_chapters_gapless_first_at_zero_times_from_segs(model):
    s = segs()  # 1000 sn
    r = I.build(s, ["x"] * len(s), 1000.0, Config())
    ch = r["chapters"]
    assert ch[0]["start"] == 0.0 and ch[-1]["end"] == 1000.0
    assert all(a["end"] == b["start"] for a, b in zip(ch, ch[1:]))
    assert [c["start"] for c in ch] == [0.0, 250.0, 500.0, 750.0]  # sıra numarasından (cümle zamanı), modelin sayısından değil
    assert all(p["t"] in {x.start for x in s} for c in ch for p in c["points"]) and all(2 <= len(c["points"]) <= 4 for c in ch)
    assert r["summary"].startswith("Bu video")


def test_invalid_numbers_retry_once_then_skip(model):
    for bad in ("500: Yok\n600: Daha yok", "3: A\n3: B", "10: A\n5: B", "metin yok"):  # aralık dışı, tekrar, azalan, numarasız
        model.calls.clear()
        model.script = {"seg": [bad]}  # ilk pencere geçersiz, yeniden denemede model düzgün
        r = I.build(segs(), [""] * 100, 1000.0, Config())
        assert model.n("seg") == 2 and len(r["chapters"]) == 4
    model.calls.clear()
    model.script = {"seg": [bad, bad]}  # iki kez geçersiz: atlanır -> bölüm bulunamaz
    with pytest.raises(RuntimeError, match="bölüm sınırı"):
        I.build(segs(), [""] * 100, 1000.0, Config())
    assert model.n("seg") == 2  # ikiden fazla denenmez


def test_invalid_points_skipped_chapter_stays(model):
    model.script = {"points": ["99999: x", "99999: x"]}  # ilk bölümün ana noktaları iki kez geçersiz
    r = I.build(segs(), [""] * 100, 1000.0, Config())
    assert r["chapters"][0]["points"] == [] and all(c["points"] for c in r["chapters"][1:])
    assert r["summary"]


def test_min_chapter_length(model):
    model.every = 3  # her 30 sn'de bir bölüm isteği: çok kısa bölümler elenir
    r = I.build(segs(), [""] * 100, 1000.0, Config())
    assert all(c["end"] - c["start"] >= I.MIN_CHAPTER for c in r["chapters"])


def test_source_chapters_kept_times_titles_translated(model):
    src = [{"start": 0, "end": 300, "title": "Intro"}, {"start": 300, "end": 700, "title": "Main"}, {"start": 700, "end": 1000, "title": "End"}]
    r = I.build(segs(), [""] * 100, 1000.0, Config(), source_chapters=src)
    assert [(c["start"], c["end"]) for c in r["chapters"]] == [(0, 300), (300, 700), (700, 1000)]
    assert [c["title"] for c in r["chapters"]][0] == "TR 1" and model.n("seg") == 0 and model.n("titles") == 1


def test_resume_and_invalidation(model):
    saved = []
    r1 = I.build(segs(), [""] * 100, 1000.0, Config(), checkpoint=saved.append)
    n = len(model.calls)
    r2 = I.build(segs(), [""] * 100, 1000.0, Config(), resume=saved[-1])
    assert len(model.calls) == n and r2 == r1  # tam kayıttan: model çağrılmaz
    partial = next(d for d in saved if d["points"] and not d["summary"])  # özetten önce kesilmiş
    model.calls.clear()
    I.build(segs(), [""] * 100, 1000.0, Config(), resume=partial)
    assert model.n("seg") == 0 and model.n("summary") == 1 and model.n("points") < 4
    model.calls.clear()
    I.build(segs(), [""] * 100, 1000.0, Config(ollama_model="baska:1b"), resume=saved[-1])  # model değişti
    assert model.n("seg") > 0
    model.calls.clear()
    s = segs()
    s[3] = Segment(30, 40, "Changed text.")  # metin değişti
    I.build(s, [""] * 100, 1000.0, Config(), resume=saved[-1])
    assert model.n("seg") > 0


def test_long_text_is_chunked_never_truncated(model, monkeypatch):
    monkeypatch.setattr(I, "WINDOW", 1500)
    monkeypatch.setattr(I, "POINT_CHARS", 1500)
    s = segs(200, 10.0)
    I.build(s, [""] * 200, 2000.0, Config())
    seen = set()
    for kind, user in model.calls:
        if kind in ("seg", "points"):
            assert len(user) < 1500 + 200  # bir istek pencereyi aşmaz
            seen |= {int(n) for n in re.findall(r"^(\d+): ", user, re.M)}
    assert seen == set(range(1, 201))  # her cümle bir istekte görüldü


def test_model_error_propagates(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("zaman aşımı")
    monkeypatch.setattr(T, "_call", boom)
    with pytest.raises(TimeoutError):
        I.build(segs(), [""] * 100, 1000.0, Config())


# --- ffmetadata ve gerçek mkv ---

def test_ffmetadata_escaping():
    txt = S.ffmetadata([{"start": 0, "end": 5.5, "title": "a=b;c#d\\e\nf"}])
    assert "title=a\\=b\\;c\\#d\\\\e f\n" in txt and "START=0" in txt and "END=5500" in txt and txt.startswith(";FFMETADATA1")


@pytest.fixture
def media(tmp_path):
    return _media(tmp_path), tmp_path


def test_embed_writes_chapters_and_keeps_metadata(media):
    (srt, plain, movtext, mkv), tmp = media
    src = tmp / "meta.mkv"
    _ff("-i", mkv, "-c", "copy", "-metadata", "title=Genel Başlık", src)
    chapters = [{"start": 0, "end": 0.5, "title": "Giriş = ; # \\ x"}, {"start": 0.5, "end": 1.0, "title": "İkinci\nsatır"}]
    out = S.embed(src, srt, tmp / "o.mkv", chapters)
    dur, got = S.media_info(out)
    assert [c["title"] for c in got] == ["Giriş = ; # \\ x", "İkinci satır"] and abs(got[1]["start"] - 0.5) < 1e-6 and abs(dur - 1.0) < 0.2
    err = subprocess.run([S.ffmpeg_exe(), "-hide_banner", "-i", str(out)], capture_output=True, text=True, encoding="utf-8").stderr
    assert "Genel Başlık" in err  # kaynağın genel metadata'sı kayıp değil
    assert _subs(out) == [("tur", True, "subrip"), ("eng", False, "subrip")]


def test_local_chapters_preserved_when_none_given(media):
    (srt, plain, movtext, mkv), tmp = media
    withch = tmp / "ch.mkv"
    meta = tmp / "m.txt"
    meta.write_text(S.ffmetadata([{"start": 0, "end": 0.4, "title": "Yerel A"}, {"start": 0.4, "end": 1.0, "title": "Yerel B"}]), encoding="utf-8")
    _ff("-i", plain, "-i", meta, "-map", "0", "-map_chapters", "1", "-c", "copy", withch)
    assert [c["title"] for c in S.media_info(withch)[1]] == ["Yerel A", "Yerel B"]
    out = S.embed(withch, srt, tmp / "o.mkv")  # bölüm verilmedi: kaynağınki geçer
    assert [c["title"] for c in S.media_info(out)[1]] == ["Yerel A", "Yerel B"]


def test_write_chapters_keeps_streams_and_fails_safely(media, monkeypatch):
    (srt, plain, movtext, mkv), tmp = media
    base = S.embed(mkv, srt, tmp / "base.mkv")
    before = (_streams(base), _subs(base))
    S.write_chapters(base, [{"start": 0, "end": 1, "title": "Tek"}])
    assert (_streams(base), _subs(base)) == before and [c["title"] for c in S.media_info(base)[1]] == ["Tek"]
    data = base.read_bytes()
    monkeypatch.setattr(S, "ffmpeg_exe", lambda: "ffmpeg-yok-boyle-bir-sey")
    with pytest.raises(OSError):
        S.write_chapters(base, [{"start": 0, "end": 1, "title": "Yeni"}])
    assert base.read_bytes() == data and not [p for p in tmp.iterdir() if p.name.startswith(".altyazai-")]


# --- pipeline ---

from test_pipeline import env, quiet, _names  # noqa: E402,F401
from altyazai import library as L  # noqa: E402


def long_transcribe(env, n=40, step=10.0, sung=False):
    from altyazai.transcribe import Lyrics
    rows = [Segment(i * step, i * step + step, f"Line {i}.") for i in range(n)]
    return lambda *a, **k: (Lyrics(rows) if sung else rows)


def test_run_saves_record_after_move_with_path(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))  # 400 sn
    monkeypatch.setattr(model, "every", 10)
    got = []
    out = P.run("https://x/v", env.cfg, lambda s, f: got.append((s, f)))
    rec = L.load(P.record_id("https://x/v"))
    assert rec["status"] == "ok" and rec["path"] == str(out) and out.exists() and rec["summary"] and rec["chapters"][0]["start"] == 0.0
    assert rec["segments"][0][:3] == [0.0, 10.0, "Line 0."] and rec["segments"][0][3].endswith("tr")
    fr = [f for _, f in got]
    assert fr == sorted(fr) and any("Bölümler bulunuyor" in s for s, _ in got) and any(re.match(r"Özet yazılıyor: \d+ / \d+", s) for s, _ in got)
    from altyazai.gui import step_of
    assert all(step_of(f) == 3 for s, f in got if "Bölümler" in s or "Özet yazılıyor" in s)


def test_skipped_cases(env, monkeypatch, model):
    P.run("https://x/v", env.cfg, quiet)  # 30 sn
    assert L.load(P.record_id("https://x/v"))["status"] == "skipped" and model.calls == []
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40, sung=True))
    P.run("https://x/s", env.cfg, quiet)
    r = L.load(P.record_id("https://x/s"))
    assert r["status"] == "skipped" and r["reason"] == "Şarkı" and model.calls == []
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    from dataclasses import replace
    P.run("https://x/k", replace(env.cfg, insights=False), quiet)
    assert L.load(P.record_id("https://x/k"))["status"] == "skipped" and model.calls == []


def test_song_flag_survives_resume(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40, sung=True))
    monkeypatch.setattr(P, "embed", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        P.run("https://x/s", env.cfg, quiet)
    monkeypatch.setattr(P, "transcribe", lambda *a: pytest.fail("kayıttan alınmalı"))
    monkeypatch.setattr(P, "embed", lambda v, s, o, *a: (o.write_bytes(b"mkv"), o)[1])
    P.run("https://x/s", env.cfg, quiet)
    assert L.load(P.record_id("https://x/s"))["reason"] == "Şarkı" and model.calls == []


def test_model_failure_still_delivers_video(env, monkeypatch):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    real = T._call

    def flaky(system, user, cfg, timeout=600, **k):
        if system in (I._SEG, I._POINTS, I._SUMMARY, I._TITLES, I._SEC, I._RETITLE):
            raise TimeoutError("zaman aşımı")
        return real(system, user, cfg, timeout)

    monkeypatch.setattr(T, "_call", flaky)
    out = P.run("https://x/v", env.cfg, quiet)
    r = L.load(P.record_id("https://x/v"))
    assert out.exists() and r["status"] == "failed" and "zaman aşımı" in r["reason"] and r["segments"] and r["path"] == str(out)


def test_keyboard_interrupt_not_swallowed(env, monkeypatch):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    real = T._call

    def stop(system, user, cfg, timeout=600, **k):
        if system == I._SEG:
            raise KeyboardInterrupt
        return real(system, user, cfg, timeout)

    monkeypatch.setattr(T, "_call", stop)
    with pytest.raises(KeyboardInterrupt):
        P.run("https://x/v", env.cfg, quiet)
    assert _names(env.out) == []


def test_library_failure_still_delivers(env, monkeypatch):
    monkeypatch.setattr(L, "save", lambda r: (_ for _ in ()).throw(OSError("disk dolu")))
    assert P.run("https://x/v", env.cfg, quiet).exists()


def test_pipeline_resume_reuses_insights(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    real = P.embed
    monkeypatch.setattr(P, "embed", lambda *a: (_ for _ in ()).throw(RuntimeError("gömülemedi")))
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    n = len(model.calls)
    monkeypatch.setattr(P, "embed", real)
    P.run("https://x/v", env.cfg, quiet)
    assert len(model.calls) == n


def test_embed_gets_model_chapters_not_local_ones(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    seen = []
    monkeypatch.setattr(P, "embed", lambda v, s, o, *a: (seen.append(a), o.write_bytes(b"mkv"), o)[2])
    P.run("https://x/v", env.cfg, quiet)
    assert seen[0] and seen[0][0][0]["start"] == 0.0
    seen.clear()
    monkeypatch.setattr(P, "media_info", lambda v: (400.0, [{"start": 0, "end": 400, "title": "Kendi"}]))  # videonun kendi bölümü var
    P.run("https://x/w", env.cfg, quiet)
    assert seen[0] == ()  # yazılmaz, kaynağınki korunur


def test_retry_real_mkv_keeps_channels(env, tmp_path, monkeypatch, model):
    srt, plain, movtext, mkv = _media(tmp_path)
    base = S.embed(mkv, srt, tmp_path / "film.mkv")
    before = (_streams(base), _subs(base))
    s = segs(40)
    L.save({"version": 1, "id": "r" * 16, "title": "F", "source": "x", "path": str(base), "created": "2026-01-01T00:00:00+03:00",
            "duration": 400.0, "model": "m", "segments": [[x.start, x.end, x.text, "tr"] for x in s], "status": "failed",
            "reason": "x", "summary": "", "chapters": []})
    rec = P.retry_insights("r" * 16, env.cfg, quiet)
    assert rec["status"] == "ok" and rec["reason"] == "" and L.load("r" * 16)["summary"]
    assert (_streams(base), _subs(base)) == before and S.media_info(base)[1]  # kanallar aynı, bölümler yazıldı
    # model hatası: kayıt ve mkv aynı kalır
    data = base.read_bytes()
    monkeypatch.setattr(T, "_call", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("x")))
    L.save(rec | {"status": "failed", "summary": ""})
    with pytest.raises(TimeoutError):
        P.retry_insights("r" * 16, env.cfg, quiet)
    assert base.read_bytes() == data and L.load("r" * 16)["status"] == "failed"


def test_retry_without_mkv_only_updates_record(env, tmp_path, model):
    s = segs(40)
    L.save({"version": 1, "id": "m" * 16, "title": "F", "source": "x", "path": str(tmp_path / "yok.mkv"), "created": "2026-01-01T00:00:00+03:00",
            "duration": 400.0, "model": "m", "segments": [[x.start, x.end, x.text, "tr"] for x in s], "status": "failed", "reason": "x",
            "summary": "", "chapters": []})
    assert P.retry_insights("m" * 16, env.cfg, quiet)["status"] == "ok" and not (tmp_path / "yok.mkv").exists()


# --- ikinci tur düzeltmeleri ---

YT = [{"start": 0.0, "end": 200.0, "title": "Intro"}, {"start": 200.0, "end": 400.0, "title": "Main"}]


def yt_download(env):
    def dl(url, d, progress, cfg):
        env.download += 1
        v = d / "Video [id].mkv"
        v.write_bytes(b"video")
        P._save(d, chapters=YT, title="Video")
        return v, None
    return dl


def test_youtube_chapters_written_with_original_titles_when_insights_fail(env, monkeypatch):
    monkeypatch.setattr(P, "_download", yt_download(env))
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    monkeypatch.setattr(T, "_call", lambda system, user, cfg, timeout=600, **k: (_ for _ in ()).throw(TimeoutError("x")) if system in (
        I._SEG, I._POINTS, I._SUMMARY, I._TITLES, I._SEC, I._RETITLE) else "\n".join(f"{n}: {l.split(': ', 1)[1]} tr" for n, l in enumerate(user.split("Çevrilecek satırlar:\n")[1].splitlines(), 1)))
    P.run("https://x/v", env.cfg, quiet)
    r = L.load(P.record_id("https://x/v"))
    assert r["status"] == "failed" and [c["title"] for c in env.chapters] == ["Intro", "Main"]  # özgün başlık, özetsiz de yazıldı
    assert r["source_chapters_kind"] == "youtube" and [c["title"] for c in r["source_chapters"]] == ["Intro", "Main"]


def test_local_own_chapters_distinguished_and_not_written(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    monkeypatch.setattr(P, "media_info", lambda v: (400.0, [{"start": 0, "end": 400, "title": "Kendi"}]))
    P.run("https://x/v", env.cfg, quiet)
    r = L.load(P.record_id("https://x/v"))
    assert r["source_chapters_kind"] == "local" and env.chapters is None  # mkv'ye bölüm verilmedi, kaynağınki geçer


def test_retry_uses_recorded_source_chapters_and_ignores_our_own_in_mkv(env, tmp_path, model):
    srt, plain, movtext, mkv = _media(tmp_path)
    base = S.embed(mkv, srt, tmp_path / "film.mkv", [{"start": 0, "end": 1, "title": "Eski bizim başlık"}])  # önceki denemede bizim yazdığımız
    s = segs(40)
    rec = {"version": 1, "id": "y" * 16, "title": "F", "source": "x", "path": str(base), "created": "2026-01-01T00:00:00+03:00",
           "duration": 400.0, "model": "m", "segments": [[x.start, x.end, x.text, "tr"] for x in s], "status": "failed", "reason": "x",
           "summary": "", "chapters": [], "source_chapters": YT, "source_chapters_kind": "youtube"}
    L.save(rec)
    out = P.retry_insights("y" * 16, env.cfg, quiet)
    assert [c["title"] for c in out["chapters"]] == ["TR 1", "TR 2"] and model.n("seg") == 0  # kayıttaki YouTube bölümleri kullanıldı
    assert [c["title"] for c in S.media_info(base)[1]] == ["TR 1", "TR 2"]  # mkv'deki eski bölümler 'kendi bölüm' sayılıp atlanmadı
    L.save(rec | {"source_chapters_kind": "local", "status": "failed"})
    before = S.media_info(base)[1]
    P.retry_insights("y" * 16, env.cfg, quiet)
    assert S.media_info(base)[1] == before  # gerçek yerel bölüm: mkv'ye yazılmaz


def test_summarize_must_shrink(monkeypatch):
    monkeypatch.setattr(I, "WINDOW", 300)
    monkeypatch.setattr(T, "_call", lambda *a, **k: "x" * 400)  # model her seferinde uzun cevap verir
    with pytest.raises(RuntimeError, match="kısaltılamadı"):
        I._summarize(["satır " * 20] * 6, Config())


def test_build_time_budget(model, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(I, "_now", lambda: clock[0])
    real = model.__call__

    def slow(system, user, cfg, timeout=600, **k):
        clock[0] += 400  # her çağrı 400 sn
        return real(system, user, cfg, timeout)

    monkeypatch.setattr(T, "_call", slow)
    with pytest.raises(RuntimeError, match="süre doldu"):
        I.build(segs(), [""] * 100, 1000.0, Config())  # bütçe max(600, 500) = 600 sn
    assert len(model.calls) == 2  # 2. çağrıdan sonra durdu, sonsuza dek sürmedi
    clock[0] = 0
    monkeypatch.setattr(T, "_call", real)
    assert I.build(segs(), [""] * 100, 1000.0, Config())["summary"]


def test_reprocess_keeps_old_ok_result(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    P.run("https://x/v", env.cfg, quiet)
    old = L.load(P.record_id("https://x/v"))
    assert old["status"] == "ok"
    from dataclasses import replace
    out = P.run("https://x/v", replace(env.cfg, insights=False), quiet)  # yeniden işleme, bu sefer özet kapalı
    new = L.load(P.record_id("https://x/v"))
    assert new["status"] == "ok" and new["summary"] == old["summary"] and new["chapters"] == old["chapters"] and new["model"] == old["model"]
    assert new["path"] == str(out) and [c["title"] for c in env.chapters] == [c["title"] for c in old["chapters"]]  # bölümler mkv'ye de yazıldı
    monkeypatch.setattr(P, "transcribe", lambda *a, **k: [Segment(i * 10.0, i * 10.0 + 10, f"Baska {i}.") for i in range(40)])
    P.run("https://x/v", replace(env.cfg, insights=False, whisper_model="small"), quiet)  # metin farklı
    assert L.load(P.record_id("https://x/v"))["status"] == "skipped"


def test_library_save_retried_then_job_kept(env, monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    real, n = L.save, []

    def flaky(r):
        n.append(1)
        if len(n) < 3:
            raise OSError("kilitli")
        real(r)

    monkeypatch.setattr(L, "save", flaky)
    P.run("https://x/v", env.cfg, quiet)
    assert len(n) == 3 and L.load(P.record_id("https://x/v")) and list(env.cache.iterdir()) == []
    monkeypatch.setattr(L, "save", lambda r: (_ for _ in ()).throw(OSError("disk dolu")))
    n.clear()
    assert P.run("https://x/w", env.cfg, quiet).exists() and len(list(env.cache.iterdir())) == 1  # video teslim, iş klasörü kaldı


def test_write_chapters_cleans_up_when_meta_fails(tmp_path, monkeypatch):
    srt, plain, movtext, mkv = _media(tmp_path)
    monkeypatch.setattr(S, "_meta_file", lambda c, f: (_ for _ in ()).throw(OSError("disk dolu")))
    with pytest.raises(OSError):
        S.write_chapters(mkv, [{"start": 0, "end": 1, "title": "x"}])
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".altyazai-")]


def test_run_cleans_old_ffmeta(env):
    env.out.mkdir()
    (env.out / ".altyazai-eski.ffmeta").write_text("x")
    (env.out / ".baska.ffmeta").write_text("dokunma")
    P.run("https://x/v", env.cfg, quiet)
    assert ".altyazai-eski.ffmeta" not in _names(env.out) and ".baska.ffmeta" in _names(env.out)


def test_media_info_unreadable(tmp_path, monkeypatch):
    bad = tmp_path / "bozuk.mkv"
    bad.write_bytes(b"degil")
    assert S.media_info(bad) == (None, [])
    def hang(*a, **k):
        raise subprocess.TimeoutExpired("ffmpeg", 60)
    monkeypatch.setattr(S.subprocess, "run", hang)
    assert S.media_info(bad) == (None, [])


def test_process_delivers_when_media_info_breaks(env, monkeypatch, model):
    monkeypatch.setattr(P, "transcribe", long_transcribe(env, 40))
    monkeypatch.setattr(P, "media_info", lambda v: (_ for _ in ()).throw(RuntimeError("ffmpeg bozuk")))
    assert P.run("https://x/v", env.cfg, quiet).exists() and L.load(P.record_id("https://x/v"))["status"] == "ok"


def test_retry_unreadable_mkv_skips_write_and_keeps_file(env, tmp_path, model):
    bad = tmp_path / "bozuk.mkv"
    bad.write_bytes(b"degil")
    L.save({"version": 1, "id": "u" * 16, "title": "F", "source": "x", "path": str(bad), "created": "2026-01-01T00:00:00+03:00", "duration": 400.0,
            "model": "m", "segments": [[x.start, x.end, x.text, "tr"] for x in segs(40)], "status": "failed", "reason": "x", "summary": "", "chapters": []})
    out = P.retry_insights("u" * 16, env.cfg, quiet)
    assert out["status"] == "ok" and "okunamadı" in out["reason"] and bad.read_bytes() == b"degil"


def test_retry_corrupt_segments_clear_error(env):
    base = {"version": 1, "title": "F", "source": "x", "path": "", "created": "x", "duration": 400.0, "model": "m", "status": "failed", "reason": "x",
            "summary": "", "chapters": []}
    L.save(base | {"id": "c" * 16, "segments": [[0, 1, "a"]]})  # eksik sütun
    with pytest.raises(RuntimeError, match="bozuk"):
        P.retry_insights("c" * 16, env.cfg, quiet)
    L.save(base | {"id": "d" * 16, "segments": [["x", "y", "a", "b"]]})
    with pytest.raises(RuntimeError, match="bozuk"):
        P.retry_insights("d" * 16, env.cfg, quiet)


def test_retry_works_for_skipped_with_insights_off(env, model):
    from dataclasses import replace
    L.save({"version": 1, "id": "k" * 16, "title": "F", "source": "x", "path": "", "created": "x", "duration": 400.0, "model": "", "status": "skipped",
            "reason": "Özet ayarı kapalı", "summary": "", "chapters": [], "segments": [[x.start, x.end, x.text, "tr"] for x in segs(40)]})
    out = P.retry_insights("k" * 16, replace(env.cfg, insights=False), quiet)
    assert out["status"] == "ok" and out["reason"] == "" and out["summary"]


# --- denenmiş yöntem: nokta seçimi, hoşgörülü ayrıştırma, başlığı yeniden yazma ---

SIX = "1: a\n2: b\n3: c\n4: d\n5: e\n6: f"
ONE = [{"start": 0, "end": 300, "title": "Tek"}]  # kaynak bölüm: başlık yeniden yazılmaz


def one_chapter(model, duration=300.0, **kw):
    return I.build(segs(10), [""] * 10, duration, Config(), source_chapters=ONE, **kw)


def test_points_user_message_format(model):
    one_chapter(model)
    user = next(u for k, u in model.calls if k == "points")
    assert user.startswith("Bölüm başlığı: TR 1\n3-4 ana nokta yaz.\nCümleler:\n1: Sentence number 1")


def test_more_than_four_points_model_selects(model):
    model.script = {"points": [SIX], "sec": ["1, 3, 3, 99, 5"]}  # tekrar atılır, aralık dışı yok sayılır, sıralanır
    r = one_chapter(model)
    assert [p["text"] for p in r["chapters"][0]["points"]] == ["a", "c", "e"] and model.n("sec") == 1
    assert "En çok 4 not seç.\nBölüm: TR 1\n1: a\n" in next(u for k, u in model.calls if k == "sec")


@pytest.mark.parametrize("bad", ["hiçbiri", "1, 2, 3, 4, 5", "99, 100"])
def test_selection_invalid_or_too_many_takes_evenly_spaced(model, bad):
    model.script = {"points": [SIX], "sec": [bad, bad]}
    r = one_chapter(model)
    assert [p["text"] for p in r["chapters"][0]["points"]] == ["a", "c", "d", "f"]  # baştakiler değil, eşit aralıklı


def test_long_chapter_keeps_more_points(model):
    model.script = {"points": [SIX]}  # 10 dk'lık bölüm: sınır 7, seçim gerekmez
    assert len(one_chapter(model, 600.0)["chapters"][0]["points"]) == 6 and model.n("sec") == 0


def test_four_or_fewer_points_no_selection(model):
    one_chapter(model)
    assert model.n("sec") == 0


def test_lenient_points_parse():
    got = I._parse_points("Giriş yazısı\n3: iyi\n99: aralık dışı\n2: sıra bozuk\n4: \n5: başka", 1, 10)
    assert got == [(3, "iyi"), (5, "başka")]  # yalnız bozuk satırlar atıldı
    assert I._parse_points("99: x\nmetin", 1, 10) is None
    assert I._parse_points("67: Yapay zeka önemlidir\n68: 3 tema var\n69: 3.5 milyon kişi", 1, 100) == [
        (67, "Yapay zeka önemlidir"), (68, "3 tema var"), (69, "3.5 milyon kişi")]
    assert I._parse_points("5: 5: Tekrar numara", 1, 10) == [(5, "Tekrar numara")]
    assert I._parse("1: a\n99: b", 1, 10) is None  # bölüm bulmada sıkı kural


def test_one_bad_point_line_does_not_empty_chapter(model):
    model.script = {"points": ["1: iyi nokta\n999: bozuk"]}
    r = one_chapter(model)
    assert [p["text"] for p in r["chapters"][0]["points"]] == ["iyi nokta"] and model.n("points") == 1  # yeniden denenmedi


def test_no_valid_point_retries_once(model):
    model.script = {"points": ["999: x", "2: ikinci deneme"]}
    assert one_chapter(model)["chapters"][0]["points"][0]["text"] == "ikinci deneme" and model.n("points") == 2


def test_model_chapters_retitled_from_points_source_not(model):
    r = I.build(segs(), [""] * 100, 1000.0, Config())
    assert [c["title"] for c in r["chapters"]] == [f"Yeni Başlık {i}" for i in range(1, 5)]  # nokta metninden yazıldı
    assert "Yeni Başlık 1: " in next(u for k, u in model.calls if k == "summary")  # özet yeni başlıkla
    assert "ilk nokta" in next(u for k, u in model.calls if k == "retitle")
    model.calls.clear()
    assert one_chapter(model)["chapters"][0]["title"] == "TR 1" and model.n("retitle") == 0


@pytest.mark.parametrize("out", ["", "x" * 61, "iki\nsatır"])
def test_retitle_invalid_keeps_old(model, out):
    model.script = {"retitle": [out, out]}
    r = I.build(segs(10), [""] * 10, 1000.0, Config())
    assert r["chapters"][0]["title"] == "Başlık 1"


def test_retitle_cleans_dot_and_quotes(model):
    model.script = {"retitle": ['"Temiz başlık".']}
    assert I.build(segs(10), [""] * 10, 1000.0, Config())["chapters"][0]["title"] == "Temiz başlık"


def test_retitle_checkpointed_not_asked_again(model):
    saved = []
    r1 = I.build(segs(), [""] * 100, 1000.0, Config(), checkpoint=saved.append)
    partial = next(d for d in saved if len(d["retitled"]) == 2 and not d["summary"])  # iki bölüm yeniden adlandırılmış
    model.calls.clear()
    r2 = I.build(segs(), [""] * 100, 1000.0, Config(), resume=partial)
    assert model.n("retitle") == 2 and model.n("points") == 2 and model.n("seg") == 0
    assert [c["title"] for c in r2["chapters"]][:2] == [c["title"] for c in r1["chapters"]][:2]


def test_method_version_in_key(model, monkeypatch):
    saved = []
    I.build(segs(), [""] * 100, 1000.0, Config(), checkpoint=saved.append)
    model.calls.clear()
    monkeypatch.setattr(I, "METHOD", I.METHOD + 1)
    I.build(segs(), [""] * 100, 1000.0, Config(), resume=saved[-1])
    assert model.n("seg") > 0  # eski yöntemin yarım işi kullanılmadı


def test_chapter_without_points_keeps_summary(model):
    model.script = {"points": ["999: x", "999: x"]}  # ilk bölümün noktaları geçersiz
    r = I.build(segs(), [""] * 100, 1000.0, Config())
    assert r["chapters"][0]["points"] == [] and r["chapters"][0]["title"] == "Başlık 1" and r["summary"]


def test_only_summary_thinks_and_retry_is_plain(model, monkeypatch):
    seen = []

    def call(system, user, cfg, timeout=600, think=False):
        if system == I._SUMMARY:
            seen.append(think)
            return "" if think else "Bu video test içindir. İkinci cümle burada."  # düşünürken cevap yarım kaldı
        assert not think
        return model(system, user, cfg, timeout)
    monkeypatch.setattr(T, "_call", call)
    assert one_chapter(model)["summary"].startswith("Bu video") and seen == [True, False]
