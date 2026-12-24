"""Boru hattı: kaynak çözme, ön kontrol, yerel dosya, kaldığı yerden devam. Ağ ve model yok (monkeypatch)."""
import os
import time
import urllib.request
import urllib.error

import pytest

from altyazai import library as L
from altyazai import pipeline as P
from altyazai import translate as T
from altyazai.config import Config
from altyazai.subtitles import Segment

quiet = lambda *a: None  # noqa: E731


class Calls:
    def __init__(self):
        self.download = self.transcribe = self.embed = 0
        self.chapters = None  # embed'e verilen bölümler
        self.out_seen: list[list[str]] = []  # transcribe/çeviri sırasında out_dir içeriği
        self.chunks: list[int] = []  # her _call'da çevrilen satır sayısı
        self.fail_at_chunk: int | None = None  # bu sıradaki çeviri isteğinde patla (bir kez)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Gerçek kullanıcı önbelleğine/ayarına dokunmaz; ağ, Whisper, Ollama ve ffmpeg sahte."""
    cache = tmp_path / "cache"
    monkeypatch.setattr(P, "cache_dir", lambda: cache)
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "lib")  # gerçek kütüphaneye yazılmasın
    monkeypatch.setattr(P, "preflight", lambda cfg: None)
    monkeypatch.setattr(T, "read_user_glossary", lambda: "")  # gerçek kişisel sözlük okunmasın
    c = Calls()

    def fake_download(url, d, progress, cfg):
        c.download += 1
        v = d / "Video [id].mkv"
        v.write_bytes(b"video")
        return v, None

    def fake_transcribe(path, model, on_progress=None):
        c.transcribe += 1
        c.out_seen.append(_names(c.out) if c.out.exists() else [])
        return [Segment(i, i + 1, f"Line {i}.") for i in range(30)]  # her biri ayrı cümle -> 30 satır, 3 grup

    def fake_call(system, user, cfg, timeout=600):
        lines = user.split("Çevrilecek satırlar:\n")[1].splitlines()
        c.chunks.append(len(lines))
        c.out_seen.append(_names(c.out))
        if c.fail_at_chunk == len(c.chunks):
            c.fail_at_chunk = None
            raise RuntimeError("ağ koptu")
        return "\n".join(f"{n}: {l.split(': ', 1)[1]} tr" for n, l in enumerate(lines, 1))

    def fake_embed(video, srt, out, chapters=None):
        c.embed += 1
        c.chapters = chapters
        assert srt.exists()
        out.write_bytes(b"mkv")
        return out

    monkeypatch.setattr(P, "_download", fake_download)
    monkeypatch.setattr(P, "transcribe", fake_transcribe)
    monkeypatch.setattr(T, "_call", fake_call)
    monkeypatch.setattr(P, "embed", fake_embed)
    c.cache, c.out = cache, tmp_path / "out"
    c.cfg = Config(out_dir=str(c.out))
    return c


def _names(d):
    return sorted(p.name for p in d.iterdir())


# --- expand / is_local / preflight ---

def test_is_local(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    assert P.is_local(str(f)) and not P.is_local(str(tmp_path)) and not P.is_local("https://youtu.be/x")
    assert not P.is_local("bad\0path")


def test_expand_local_and_invalid(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    assert P.expand(str(f), Config()) == [P.Item(str(f), "a.mp4")]
    with pytest.raises(RuntimeError, match="Dosya bulunamadı ya da bağlantı geçersiz"):
        P.expand(str(tmp_path / "yok.mp4"), Config())


def _fake_ydl(monkeypatch, info):
    import yt_dlp
    seen = {}

    class Y:
        def __init__(self, opts):
            seen["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            assert download is False
            return info

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Y)
    return seen


def test_expand_playlist_skips_dead_entries(monkeypatch):
    info = {"entries": [
        {"url": "https://www.youtube.com/watch?v=a", "title": "A"},
        None,
        {"url": "https://www.youtube.com/watch?v=p", "title": "[Private video]"},
        {"url": "https://www.youtube.com/watch?v=d", "title": "[Deleted video]"},
        {"entries": [{"url": "https://www.youtube.com/watch?v=b", "title": "B"}]},  # kanal sekmesi
    ]}
    seen = _fake_ydl(monkeypatch, info)
    got = P.expand("https://www.youtube.com/playlist?list=L", Config())
    assert [(i.source, i.title) for i in got] == [("https://www.youtube.com/watch?v=a", "A"), ("https://www.youtube.com/watch?v=b", "B")]
    assert seen["opts"]["extract_flat"] == "in_playlist" and seen["opts"]["noplaylist"] is True


def test_expand_single_video_and_empty_list(monkeypatch):
    _fake_ydl(monkeypatch, {"id": "x", "title": "Tek"})
    assert P.expand("https://youtu.be/x", Config()) == [P.Item("https://youtu.be/x", "Tek")]
    _fake_ydl(monkeypatch, {"entries": [None]})
    with pytest.raises(RuntimeError, match="Oynatma listesinde"):
        P.expand("https://www.youtube.com/playlist?list=L", Config())


def _tags(monkeypatch, names=None, error=None):
    import io
    import json

    def fake(req, timeout=None):
        assert timeout and timeout <= 5 and req.endswith("/api/tags")
        if error:
            raise error
        return io.BytesIO(json.dumps({"models": [{"name": n} for n in names]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake)


def test_preflight_ollama(monkeypatch):
    cfg = Config(ollama_model="gemma4:e4b")
    _tags(monkeypatch, error=urllib.error.URLError("kapalı"))
    with pytest.raises(RuntimeError, match="ollama pull gemma4:e4b"):
        P.preflight(cfg)
    _tags(monkeypatch, names=["llama3:8b"])
    with pytest.raises(RuntimeError, match="ollama pull gemma4:e4b"):
        P.preflight(cfg)
    _tags(monkeypatch, names=["gemma4:e4b"])
    P.preflight(cfg)
    _tags(monkeypatch, names=["qwen:latest"])  # etiketsiz ad ":latest" sayılır
    P.preflight(Config(ollama_model="qwen"))
    with pytest.raises(RuntimeError):
        P.preflight(Config(ollama_model="qwen:7b"))


def test_preflight_anthropic(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("ağ isteği atılmamalı"))
    with pytest.raises(RuntimeError, match="API anahtarı"):
        P.preflight(Config(provider="anthropic"))
    P.preflight(Config(provider="anthropic", anthropic_api_key="k"))


def test_run_calls_preflight_first(env, monkeypatch, tmp_path):
    def boom(cfg):
        raise RuntimeError("hazır değil")

    monkeypatch.setattr(P, "preflight", boom)
    with pytest.raises(RuntimeError, match="hazır değil"):
        P.run("https://x/y", env.cfg, quiet)
    assert env.download == 0 and not env.out.exists()


# --- yerel dosya ---

def test_run_local_file(env, tmp_path):
    src = tmp_path / "Ders.mp4"
    src.write_bytes(b"orijinal")
    mtime = os.stat(src).st_mtime_ns
    out = P.run(str(src), env.cfg, quiet)
    assert out == env.out / "Ders.mkv" and out.read_bytes() == b"mkv"
    assert env.download == 0 and env.transcribe == 1
    assert src.read_bytes() == b"orijinal" and os.stat(src).st_mtime_ns == mtime and _names(tmp_path).count("Ders.mp4") == 1
    assert _names(env.out) == ["Ders.mkv"]  # çıktı klasöründe yalnız sonuç
    assert not env.cache.exists() or list(env.cache.iterdir()) == []  # başarıda iş klasörü silindi


def test_run_local_never_overwrites(env, tmp_path):
    env.out.mkdir()
    src = env.out / "Film.mkv"  # kaynak çıktı klasörünün içinde ve adı çakışıyor
    src.write_bytes(b"orijinal")
    assert P.run(str(src), env.cfg, quiet).name == "Film (Türkçe).mkv"
    assert P.run(str(src), env.cfg, quiet).name == "Film (Türkçe 2).mkv"
    assert P.run(str(src), env.cfg, quiet).name == "Film (Türkçe 3).mkv"
    assert src.read_bytes() == b"orijinal" and _names(env.out) == ["Film (Türkçe 2).mkv", "Film (Türkçe 3).mkv", "Film (Türkçe).mkv", "Film.mkv"]


def test_run_url_output_name_and_cleanup(env):
    out = P.run("https://x/v", env.cfg, quiet)
    assert out.name == "Video [id].mkv" and _names(env.out) == ["Video [id].mkv"]
    assert env.download == 1 and list(env.cache.iterdir()) == []


def test_failure_leaves_only_job_dir(env, monkeypatch, tmp_path):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")

    def boom(*a):
        raise RuntimeError("ffmpeg yok")

    monkeypatch.setattr(P, "embed", boom)
    with pytest.raises(RuntimeError):
        P.run(str(src), env.cfg, quiet)
    assert _names(env.out) == []  # .part artığı yok
    assert len(list(env.cache.iterdir())) == 1  # iş klasörü hatada kalır


def test_embed_writes_into_job_dir_not_out_dir(env, monkeypatch):
    seen = []
    real = P.embed

    def spy(v, s, out):
        seen.append((out, _names(env.out)))
        return real(v, s, out)

    monkeypatch.setattr(P, "embed", spy)
    P.run("https://x/v", env.cfg, quiet)
    assert seen[0][0].parent.parent == env.cache and seen[0][1] == []  # gömme sırasında out_dir tamamen boş


def test_cross_device_copy_then_replace(env, monkeypatch):
    import errno
    real, calls = os.replace, []

    def fake(a, b):
        if str(b).endswith(".json"):  # devam kaydı etkilenmesin
            return real(a, b)
        calls.append(str(a))  # kaynak: ilkinde job/out.mkv, ikincide .part
        if len(calls) == 1:
            raise OSError(errno.EXDEV, "farklı disk")
        return real(a, b)

    monkeypatch.setattr(P.os, "replace", fake)
    out = P.run("https://x/v", env.cfg, quiet)
    assert out.read_bytes() == b"mkv" and _names(env.out) == ["Video [id].mkv"]
    assert os.path.basename(calls[1]).startswith(".altyazai-") and os.path.basename(calls[0]) == "out.mkv"


def test_cross_device_failure_removes_part(env, monkeypatch):
    import errno

    real = os.replace
    fake = lambda a, b: real(a, b) if str(b).endswith(".json") else (_ for _ in ()).throw(OSError(errno.EXDEV, "farklı disk"))  # noqa: E731
    monkeypatch.setattr(P.os, "replace", fake)
    monkeypatch.setattr(P.shutil, "copyfile", lambda s, d: (_ for _ in ()).throw(OSError("disk dolu")))
    with pytest.raises(RuntimeError, match="Video \\[id\\].mkv"):
        P.run("https://x/v", env.cfg, quiet)
    assert _names(env.out) == [] and len(list(env.cache.iterdir())) == 1


def test_locked_target_clear_error_and_job_kept(env, monkeypatch):
    real = os.replace
    fake = lambda a, b: real(a, b) if str(b).endswith(".json") else (_ for _ in ()).throw(PermissionError(13, "Erişim engellendi"))  # noqa: E731
    monkeypatch.setattr(P.os, "replace", fake)
    with pytest.raises(RuntimeError, match="Video \\[id\\].mkv.*başka bir programda"):
        P.run("https://x/v", env.cfg, quiet)
    assert _names(env.out) == [] and len(list(env.cache.iterdir())) == 1


# --- kaldığı yerden devam ---

def test_resume_translation_from_group(env):
    env.fail_at_chunk = 2  # 1. grup biter, 2. grupta ağ kopar
    with pytest.raises(RuntimeError, match="ağ koptu"):
        P.run("https://x/v", env.cfg, quiet)
    assert (env.download, env.transcribe, env.chunks) == (1, 1, [12, 12])
    assert _names(env.out) == []

    env.chunks.clear()
    out = P.run("https://x/v", env.cfg, quiet)  # ikinci tur: indirme ve Whisper yok, 1. grup tekrar çevrilmez
    assert (env.download, env.transcribe) == (1, 1)
    assert env.chunks == [12, 6] and out.exists() and list(env.cache.iterdir()) == []


def test_resume_progress_never_goes_back(env):
    env.fail_at_chunk = 3
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    got = []
    P.run("https://x/v", env.cfg, lambda s, f: got.append(f))
    assert got == sorted(got) and got[-1] == 1.0


def test_setting_change_refreshes_only_affected_step(env, monkeypatch):
    def boom(*a):
        raise RuntimeError("gömülemedi")

    real = P.embed
    monkeypatch.setattr(P, "embed", boom)
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)  # her şey bitti, yalnız gömme patladı
    monkeypatch.setattr(P, "embed", real)
    n_calls = len(env.chunks)

    from dataclasses import replace
    P.run("https://x/v", replace(env.cfg, ollama_model="baska:1b"), quiet)  # çeviri modeli değişti
    assert env.download == 1 and env.transcribe == 1 and len(env.chunks) == n_calls + 3  # yalnız çeviri yenilendi


def test_whisper_model_change_redoes_transcription_only(env, monkeypatch):
    real = P.embed
    monkeypatch.setattr(P, "embed", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    monkeypatch.setattr(P, "embed", real)
    from dataclasses import replace
    P.run("https://x/v", replace(env.cfg, whisper_model="small"), quiet)
    assert env.download == 1 and env.transcribe == 2


def test_same_settings_resume_skips_everything(env, monkeypatch):
    real = P.embed
    monkeypatch.setattr(P, "embed", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    monkeypatch.setattr(P, "embed", real)
    n = len(env.chunks)
    P.run("https://x/v", env.cfg, quiet)
    assert (env.download, env.transcribe, len(env.chunks)) == (1, 1, n)


def test_corrupt_state_is_ignored(env):
    env.fail_at_chunk = 2
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    (job,) = env.cache.iterdir()
    (job / "state.json").write_text("{bozuk", encoding="utf-8")
    P.run("https://x/v", env.cfg, quiet)  # sıfırdan, çökmeden
    assert env.download == 2 and env.transcribe == 2


def test_local_job_key_changes_with_file(env, tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"1")
    a = P._job_dir(str(f))
    f.write_bytes(b"22")  # boyut değişti: başka iş
    assert P._job_dir(str(f)) != a


def test_prune_old_jobs_only(env, tmp_path):
    env.cache.mkdir()
    old, fresh, cur = env.cache / "old", env.cache / "fresh", env.cache / "cur"
    for d in (old, fresh, cur):
        d.mkdir()
    long_ago = time.time() - 8 * 86400
    for d in (old, cur):
        os.utime(d, (long_ago, long_ago))
    other = tmp_path / "baska"
    other.mkdir()
    os.utime(other, (long_ago, long_ago))
    P._prune(cur)
    assert not old.exists() and fresh.exists() and cur.exists() and other.exists()


def test_out_dir_empty_during_work_and_old_part_cleaned(env, tmp_path):
    env.out.mkdir()
    (env.out / ".altyazai-eski.part").write_bytes(b"artik")
    (env.out / ".baska.part").write_bytes(b"dokunma")
    (env.out / "not.txt").write_bytes(b"dokunma")
    P.run("https://x/v", env.cfg, quiet)
    assert env.out_seen and all(".altyazai-eski.part" not in n for n in env.out_seen)
    assert all(n == [".baska.part", "not.txt"] for n in env.out_seen)  # çalışırken yeni geçici dosya yok
    assert _names(env.out) == [".baska.part", "Video [id].mkv", "not.txt"]


def test_retry_hints_shared(monkeypatch):
    import yt_dlp
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    err = lambda m: yt_dlp.utils.DownloadError(m)  # noqa: E731

    def boom(m):
        def f():
            raise err(m)
        return f

    with pytest.raises(RuntimeError, match="bot engeli"):
        P._retry(boom("Sign in to confirm you're not a bot"), quiet)
    with pytest.raises(RuntimeError, match="DPAPI|çerezleri çözülemedi"):
        P._retry(boom("Failed to decrypt with DPAPI"), quiet)
    n = []
    with pytest.raises(RuntimeError, match="Bağlantı sürekli kesiliyor"):
        P._retry(lambda: n.append(1) or boom("HTTP Error 503")(), quiet)
    assert len(n) == 3
    with pytest.raises(yt_dlp.utils.DownloadError):  # kalıcı hata yeniden denenmez, olduğu gibi çıkar
        P._retry(boom("Private video"), quiet)


def test_expand_retries_network_and_hints(monkeypatch):
    import yt_dlp
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    calls = []

    def flaky(opts, url, download):
        calls.append(1)
        if len(calls) < 3:
            raise yt_dlp.utils.DownloadError("Remote end closed connection")
        return {"id": "x", "title": "T"}

    monkeypatch.setattr(P, "_extract", flaky)
    assert P.expand("https://youtu.be/x", Config(), quiet)[0].title == "T" and len(calls) == 3

    def bot(opts, url, download):
        raise yt_dlp.utils.DownloadError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(P, "_extract", bot)
    with pytest.raises(RuntimeError, match="Ayarlar'dan tarayıcı çerezlerini seç"):
        P.expand("https://youtu.be/x", Config(), quiet)


def test_empty_transcript_is_not_reused(env, tmp_path, monkeypatch):
    """Boş yazıya dökme kaydı 'Yeniden dene'yi kalıcı olarak bozmasın."""
    f = tmp_path / "sarki.mp4"
    f.write_bytes(b"x")
    real = P.transcribe
    monkeypatch.setattr(P, "transcribe", lambda *a: [])
    with pytest.raises(RuntimeError, match="bulunamadı"):
        P.run(str(f), env.cfg, quiet)
    monkeypatch.setattr(P, "transcribe", real)
    assert P.run(str(f), env.cfg, quiet).exists()


def test_vtt_with_only_sound_tags_falls_back_to_whisper(env, monkeypatch):
    def dl(url, d, progress, cfg):
        v, s = d / "Klip [id].mkv", d / "Klip [id].en.vtt"
        v.write_bytes(b"v")
        s.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:05.000\n[Music]\n", encoding="utf-8")
        return v, s
    monkeypatch.setattr(P, "_download", dl)
    assert P.run("https://x/klip", env.cfg, quiet).exists()
    assert env.transcribe == 1


# --- elle düzeltmeler ve biçim seçimi ---

def test_edits_survive_reprocessing(env, tmp_path):
    from altyazai import edits as E
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    P.run(str(src), env.cfg, quiet)
    rid = P.record_id(str(src))
    E.edit_segment(rid, 3, "Elle düzeltildi.")
    P.run(str(src), env.cfg, quiet)
    rec = L.load(rid)
    assert rec["segments"][3][3] == "Elle düzeltildi." and rec["edited"] == [3] and not rec.get("edits_pending")
    assert rec["segments"][4][3] != "Elle düzeltildi."


@pytest.mark.parametrize("old", [{"segments": None}, {"segments": [1]}, {"segments": [], "edited": 5}, {"edited": [0]},
                                 {"segments": [[0, 1, f"Line {i}."] for i in range(30)], "edited": [0]},
                                 {"segments": [[0, 1, f"Line {i}.", "t"] for i in range(30)], "edited": 5}])
def test_malformed_old_record_is_ignored(env, tmp_path, old):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    L.save({"id": P.record_id(str(src))} | old)
    P.run(str(src), env.cfg, quiet)
    rec = L.load(P.record_id(str(src)))
    assert len(rec["segments"]) == 30 and "edited" not in rec


def test_retry_insights_keeps_edits_made_meanwhile(env, monkeypatch):
    from altyazai import edits as E
    L.save({"id": "r1", "path": "", "segments": [[0, 1, "Hi.", "Selam."]]})

    def slow_build(*a):
        E.edit_segment("r1", 0, "Merhaba.")
        return {"summary": "Özet", "chapters": []}

    monkeypatch.setattr(P.insights, "build", slow_build)
    rec = P.retry_insights("r1", env.cfg, quiet)
    assert rec == L.load("r1") and rec["summary"] == "Özet" and rec["status"] == "ok"
    assert rec["segments"][0][3] == "Merhaba." and rec["edited"] == [0] and rec["edits_pending"] is True


def _pick(formats):
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "format": P.FORMAT, "format_sort": P.FORMAT_SORT}) as ydl:
        info = ydl.process_ie_result({
            "id": "x", "title": "x", "extractor": "youtube", "extractor_key": "Youtube", "webpage_url": "https://x",
            "formats": [{"url": "https://x/" + f["format_id"], "ext": "mp4", "protocol": "https"} | f for f in formats],
            "_format_sort_fields": ("quality", "res", "fps", "hdr:12", "source", "vcodec", "channels", "acodec", "lang", "proto"),
        }, download=False)
    return [f["format_id"] for f in info.get("requested_formats") or [info]]


def test_format_prefers_non_av1_at_same_resolution():
    v = lambda i, h, codec, q: {"format_id": i, "height": h, "vcodec": codec, "acodec": "none", "quality": q, "tbr": h}  # noqa: E731
    a = lambda i, lang, pref: {"format_id": i, "vcodec": "none", "acodec": "opus", "language": lang, "language_preference": pref}  # noqa: E731
    av1, vp9, h264 = v("av1", 1080, "av01.0.08M.08", 9), v("vp9", 1080, "vp09.00.40.08", 9), v("h264", 360, "avc1.4d401e", 6)
    audio = [a("en", "en", -1), a("tr", "tr", 10)]
    assert _pick([av1, vp9, h264, *audio]) == ["vp9", "en"]
    assert _pick([av1, h264, *audio]) == ["av1", "en"]  # 1080p AV1, 360p'ye yenilmez
    assert _pick([av1, v("big", 2160, "vp9", 11), *audio]) == ["av1", "en"]  # 1080 sınırı
    premium = v("premium", 1080, "av01.0.09M.08", 9) | {"source_preference": 99}
    assert _pick([av1, vp9, premium, *audio]) == ["vp9", "en"]  # YouTube "1080p Premium" AV1 (gerçek videoda görüldü)


def test_terms_saved_and_glossary_change_retranslates(env, monkeypatch, tmp_path):
    def boom(*a):
        raise RuntimeError("gömülemedi")

    asked = []
    monkeypatch.setattr(P.terms, "extract", lambda texts, cfg, progress=None: asked.append(1) or {"Line": "Line"})
    real = P.embed
    monkeypatch.setattr(P, "embed", boom)
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)
    n = len(env.chunks)
    with pytest.raises(RuntimeError):
        P.run("https://x/v", env.cfg, quiet)  # aynı sözlük: ne liste ne çeviri yenilenir
    assert asked == [1] and len(env.chunks) == n
    monkeypatch.setattr(T, "read_user_glossary", lambda: "Line = satır")
    monkeypatch.setattr(P, "embed", real)
    env.chunks.clear()
    P.run("https://x/v", env.cfg, quiet)
    assert asked == [1] and env.chunks[:3] == [12, 12, 6]
    assert L.load(P.record_id("https://x/v"))["terms"] == {"Line": "Line"}


def test_retry_insights_live_record_writes_no_chapters(env, monkeypatch):
    L.save({"id": "live-1", "source": "live", "path": "", "duration": 900.0, "status": "failed",
            "segments": [[0, 1, "Hi.", "Selam."], [890, 900, "Bye.", ""]]})
    monkeypatch.setattr(P.insights, "build", lambda *a: {"summary": "Özet", "chapters": [{"start": 0, "end": 900, "title": "A", "points": []}]})
    monkeypatch.setattr(P, "write_chapters", lambda *a: pytest.fail("videosuz kayıt"))
    monkeypatch.setattr(P, "media_info", lambda *a: pytest.fail("videosuz kayıt"))
    rec = P.retry_insights("live-1", env.cfg, quiet)
    assert rec["status"] == "ok" and rec["reason"] == "" and rec["source"] == "live" and L.load("live-1") == rec


def test_prune_keeps_live_journals_and_embeddings(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "cache_dir", lambda: tmp_path)
    for name in ("live", "embed", "eski"):
        (tmp_path / name).mkdir()
        os.utime(tmp_path / name, (0, 0))
    P._prune(tmp_path / "yeni")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["embed", "live"]
