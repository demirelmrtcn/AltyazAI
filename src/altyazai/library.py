"""Kütüphane: her video için bir JSON kaydı (özet, bölümler, çeviri). Videoya dokunmaz."""
import json
import os
import re

from .config import library_dir


def _path(rec_id: str):
    if not re.fullmatch(r"[\w-]+", rec_id):  # yol kaçışı olmasın
        raise ValueError(f"Geçersiz kayıt kimliği: {rec_id!r}")
    return library_dir() / f"{rec_id}.json"


def save(rec: dict) -> None:
    p = _path(rec["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)  # atomik: yarım kayıt görünmez


def load(rec_id: str) -> dict | None:
    try:
        d = json.loads(_path(rec_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def list_records() -> list[dict]:
    """Yeniden eskiye; bozuk dosyalar atlanır."""
    d = library_dir()
    if not d.is_dir():
        return []
    recs = [r for p in d.glob("*.json") if (r := load(p.stem)) is not None]
    return sorted(recs, key=lambda r: str(r.get("created", "")), reverse=True)


def delete(rec_id: str) -> None:
    _path(rec_id).unlink(missing_ok=True)
