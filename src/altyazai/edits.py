"""Elle altyazı düzeltme: önce kütüphane kaydı güncellenir, sonra istenince mkv'deki Türkçe altyazı yenilenir."""
import tempfile
from pathlib import Path

from . import library
from .subtitles import Segment, replace_subtitle, split_all, write_srt


def _load(rec_id: str) -> dict:
    rec = library.load(rec_id)
    if not rec or not isinstance(rec.get("segments"), list):
        raise RuntimeError("Kayıt bulunamadı ya da metni yok.")
    return rec


def edit_segment(rec_id: str, index: int, text: str) -> dict:
    """index'inci satırın Türkçesini değiştirir ve kaydeder; videoya dokunmaz (bkz. apply_edits). Güncel kaydı döner."""
    rec = _load(rec_id)
    text = " ".join(text.split())
    if not text:
        raise RuntimeError("Altyazı metni boş olamaz.")
    row = rec["segments"][index] if 0 <= index < len(rec["segments"]) else None
    if not isinstance(row, list) or len(row) < 4:
        raise RuntimeError(f"Geçersiz satır numarası: {index}")
    if row[3] == text:
        return rec
    row[3] = text
    rec["edited"] = sorted({*(rec.get("edited") or []), index})
    if rec.get("source") != "live":  # canlı kayıtta yazılacak video yok
        rec["edits_pending"] = True
    library.save(rec)
    return rec


def apply_edits(rec_id: str) -> dict:
    """Kayıttaki metni mkv'nin Türkçe altyazı kanalına yazar. Hata olursa edits_pending kalır. Güncel kaydı döner."""
    rec = _load(rec_id)
    if rec.get("source") == "live":
        raise RuntimeError("Canlı kayıtta video yok, altyazı yazılacak dosya bulunmuyor.")
    mkv = Path(rec.get("path") or "")
    if not mkv.is_file():
        raise RuntimeError(f"Video dosyası bulunamadı: {mkv}")
    try:
        segs = [Segment(float(a), float(b), str(t)) for a, b, _, t in rec["segments"]]
    except (TypeError, ValueError):
        raise RuntimeError("Kayıttaki metin bozuk, altyazı güncellenemiyor.") from None
    with tempfile.TemporaryDirectory() as d:  # çıktı klasörüne srt bırakılmaz
        srt = Path(d) / "tr.srt"
        write_srt(split_all(segs), srt)
        replace_subtitle(mkv, srt)
    fresh = library.load(rec_id)
    if not fresh:  # arada silindi: kayıt diriltilmez
        return rec
    if fresh.get("segments") == rec["segments"]:  # arada yeni düzeltme yapıldıysa bekleyen kalır
        fresh["edits_pending"] = False
        library.save(fresh)
    return fresh
