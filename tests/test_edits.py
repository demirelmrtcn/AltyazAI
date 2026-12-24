"""Elle düzeltme: cue'lar, mkv'de altyazı değiştirme (gerçek ffmpeg, 2 sn'lik klip), edit_segment/apply_edits."""
import subprocess

import pytest

from altyazai import edits as E
from altyazai import library as L
from altyazai import subtitles as S
from altyazai.subtitles import Segment, cues, embed, ffmpeg_exe, media_info, read_srt, replace_subtitle, split_all, write_chapters, write_srt

LONG = " ".join(["kelime"] * 40)
ROWS = [[0.0, 0.4, "Hi.", "Selam."], [0.5, 0.9, "Um.", ""], [1.0, 2.0, "Bye now.", "Hoşça kal."]]


def _ff(*args):
    r = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _info(path):
    """Kanal satırları ve altlarındaki metadata (süre etiketleri hariç)."""
    err = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8").stderr
    err = err[err.index("Input #0"):err.index("At least one output")]
    out = []
    for line in err.splitlines():
        if line.lstrip().startswith("Stream #"):
            out.append([line.split(":", 2)[2].strip()])
            out[-1].insert(0, "(" + line.split("(")[1].split(")")[0] + ")" if "(" in line.split(": ")[0] else "")
        elif out and line.lstrip().startswith(("title", "filename", "mimetype")):
            out[-1].append(" ".join(line.split()))
    return out, err


def _text(mkv, n, tmp_path):
    p = tmp_path / f"s{n}.srt"
    _ff("-i", mkv, "-map", f"0:s:{n}", p)
    return [s.text for s in read_srt(p)]


@pytest.fixture
def mkv(tmp_path):
    """embed çıktısı + ikinci (yabancı) altyazı kanalı, ek dosya, bölümler ve genel metadata."""
    write_srt([Segment(0, 1, "Eski")], tmp_path / "tr.srt")
    write_srt([Segment(0, 1, "Bonjour")], tmp_path / "fr.srt")
    (tmp_path / "font.ttf").write_bytes(b"font")
    src = tmp_path / "src.mkv"
    _ff("-f", "lavfi", "-i", "color=c=black:s=64x64:d=2", "-f", "lavfi", "-i", "sine=d=2", "-i", tmp_path / "fr.srt",
        "-map", 0, "-map", 1, "-map", 2, "-c:v", "mpeg4", "-c:a", "aac", "-c:s", "ass", "-metadata:s:s:0", "language=fre",
        "-metadata:s:s:0", "title=Français", "-disposition:s:0", "forced", "-metadata", "title=Genel",
        "-attach", tmp_path / "font.ttf", "-metadata:s:t:0", "mimetype=application/x-truetype-font", src)
    out = tmp_path / "out.mkv"
    embed(src, tmp_path / "tr.srt", out)
    _ff("-i", out, "-i", src, "-map", 0, "-map", "1:t", "-c", "copy", tmp_path / "full.mkv")  # embed ekleri taşımaz
    (tmp_path / "full.mkv").replace(out)
    write_chapters(out, [{"start": 0.0, "end": 1.0, "title": "Giriş"}, {"start": 1.0, "end": 2.0, "title": "Son"}])
    return out


def test_cues_match_split_all():
    rows = [*ROWS, [2.0, 12.0, "long", LONG]]
    got = cues(rows, "tr")
    want = [s for s in split_all([Segment(a, b, t) for a, b, _, t in rows]) if s.text]
    assert [(a, b, t) for a, b, t, _ in got] == [(s.start, s.end, s.text) for s in want]
    assert [i for *_, i in got][:2] == [0, 2] and {i for *_, i in got[2:]} == {3} and len(got) > 3
    assert [t for _, _, t, _ in cues(ROWS, "en")] == ["Hi.", "Um.", "Bye now."]


def test_replace_subtitle_keeps_everything_else(mkv, tmp_path):
    before, _ = _info(mkv)
    chapters = media_info(mkv)[1]
    new = tmp_path / "new.srt"
    write_srt([Segment(0, 1, "Yeni şarkı"), Segment(1, 2, "İkinci")], new)
    replace_subtitle(mkv, new)
    after, err = _info(mkv)
    assert after == before  # kanallar, diller, codec'ler, başlıklar, ek dosya, varsayılan/zorunlu durumları
    assert media_info(mkv)[1] == chapters and [c["title"] for c in chapters] == ["Giriş", "Son"]
    assert "Genel" in err and any("(default)" in s[1] and "title : Türkçe" in s for s in after)
    assert _text(mkv, 0, tmp_path) == ["Yeni şarkı", "İkinci"] and _text(mkv, 1, tmp_path) == ["Bonjour"]
    assert not list(tmp_path.glob(".altyazai-*"))


def test_replace_subtitle_failure_leaves_original(mkv, tmp_path, monkeypatch):
    original = mkv.read_bytes()
    with pytest.raises(RuntimeError, match="güncelleyemedi"):
        replace_subtitle(mkv, tmp_path / "yok.srt")

    def busy(a, b):
        raise PermissionError(13, "Erişim engellendi")

    monkeypatch.setattr(S.os, "replace", busy)
    with pytest.raises(RuntimeError, match="başka bir programda açık"):
        replace_subtitle(mkv, tmp_path / "tr.srt")
    assert mkv.read_bytes() == original and not list(tmp_path.glob(".altyazai-*"))


def test_replace_subtitle_refuses_foreign_track(mkv, tmp_path):
    foreign = tmp_path / "foreign.mkv"
    _ff("-i", tmp_path / "src.mkv", "-c", "copy", foreign)
    original = foreign.read_bytes()
    with pytest.raises(RuntimeError, match="dokunulmadı"):
        replace_subtitle(foreign, tmp_path / "tr.srt")
    assert foreign.read_bytes() == original


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path / "lib")

    def make(path):
        L.save({"id": "r1", "path": str(path), "segments": [list(r) for r in ROWS]})

    return make


def test_edit_segment(lib, tmp_path):
    lib(tmp_path / "yok.mkv")
    assert "edits_pending" not in E.edit_segment("r1", 0, " Selam. ")  # değişmedi
    E.edit_segment("r1", 2, "  Görüşürüz \n dostum ")
    rec = E.edit_segment("r1", 0, "Merhaba.")
    assert rec == L.load("r1") and rec["edited"] == [0, 2] and rec["edits_pending"] is True
    assert rec["segments"][2][3] == "Görüşürüz dostum"
    for args in (("r1", 0, "  "), ("r1", 3, "x"), ("r1", -1, "x"), ("yok", 0, "x")):
        with pytest.raises(RuntimeError):
            E.edit_segment(*args)
    with pytest.raises(RuntimeError, match="bulunamadı"):
        E.apply_edits("r1")
    assert L.load("r1")["edits_pending"] is True


def test_apply_edits(lib, mkv, tmp_path, monkeypatch):
    lib(mkv)
    E.edit_segment("r1", 0, "Merhaba.")
    assert E.apply_edits("r1")["edits_pending"] is False and L.load("r1")["edited"] == [0]
    assert _text(mkv, 0, tmp_path) == ["Merhaba.", "Hoşça kal."]

    E.edit_segment("r1", 0, "Bir.")
    real = E.replace_subtitle

    def meanwhile(m, s):
        real(m, s)
        E.edit_segment("r1", 2, "İki.")  # mkv yazılırken gelen yeni düzeltme

    monkeypatch.setattr(E, "replace_subtitle", meanwhile)
    rec = E.apply_edits("r1")
    assert rec["edits_pending"] is True and rec["segments"][2][3] == "İki."


def test_live_record_has_no_video(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "library_dir", lambda: tmp_path)
    L.save({"id": "live-1", "source": "live", "path": "", "segments": [[0, 1, "Hi.", ""]]})
    assert "edits_pending" not in E.edit_segment("live-1", 0, "Selam.")
    with pytest.raises(RuntimeError, match="Canlı kayıtta video yok"):
        E.apply_edits("live-1")
