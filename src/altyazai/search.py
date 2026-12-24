"""Tüm kayıtlarda arama ve soru-cevap. find(): modelsiz tam metin araması (Türkçe harf ve aksan duyarsız).
answer_all(): ilgili satırlar seçilir (embeddinggemma varsa anlamca, yoksa sözcükle), tek model isteğiyle yanıtlanır."""
import bisect
import hashlib
import math
import os
import re

import numpy as np

from . import ask, library, ollama
from .config import Config

PER_TURN = 3  # bir kaydın, sıra öbür kayıtlara geçmeden verdiği sonuç sayısı
NEAR = 3  # çok sözcüklü aramada sözcüklerin dağılabileceği komşu satır sayısı
SNIPPET = 160
WEIGHT = {"title": 100, "chapter": 60, "summary": 50, "line": 10}
NOT_FOUND = "Bu bilgi kayıtlarda geçmiyor."
TOP, TOP_CLAUDE, PER_RECORD = 12, 60, 6  # seçilen pencere sayısı; bir kayıttan en çok
CACHE_BYTES = 200 * 1024 * 1024  # gömme önbelleğinin üst sınırı
NEW_WINDOWS = 1500  # bir soruda en çok bu kadar yeni pencere gömülür (~1 dk); kalan kayıtlar sonraki sorulara
SYS = ("Birden çok kaydın (video ya da canlı kayıt) numaralı İngilizce konuşma cümleleri ve bir soru verilecek. 'Kayıt:' satırı, altındaki "
       "cümlelerin hangi kayda ait olduğunu söyler. " + ask.SYS.split("verilecek. ", 1)[1])

# İ/I/ı/i ve aksanlı harfler tek biçime iner: "ozet" -> "özet", "isik" -> "IŞIK"
_UPPER = (("İ", "i"), ("I", "i"))  # lower()'dan önce
_MARKS = tuple(zip("ıçğöşüâîû", "icgosuaiu"))
_STOP = set("acaba ama bir biri bu bunu icin ile ise gibi daha diye hangi nasil neden nedir neler kim kac kadar olan olarak olur "
            "var yok mi mu midir mudur veya sey hakkinda anlatiliyor anlatilan soyleniyor deniyor gore the and what how why".split())
_cache: dict = {}  # dosya yolu -> (damga, kayıt indeksi | None)


def _plain(s: str) -> str:
    """Küçük harfli, aksansız biçim (translate()'ten çok daha hızlı: büyük kütüphanede ilk arama bunu bekler)."""
    for a, b in _UPPER:
        s = s.replace(a, b)
    s = s.lower()
    for a, b in _MARKS:
        s = s.replace(a, b)
    return s


def _fold(s: str) -> str:
    """Katlanmış sözcükler, her biri tek boşlukla ayrılmış ve başında boşluk: ' terim' araması sözcük başını bulur.
    Satır sonları korunur (her satır ayrı katlanmış olur)."""
    return " " + re.sub(r"[^\w\n]+", " ", _plain(s)).strip(" ").replace("\n ", "\n").replace(" \n", "\n").replace("\n", "\n ")


def _text(x) -> str:
    return " ".join(x.split()) if isinstance(x, str) else ""


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and math.isfinite(x) else None


def _build(r: dict) -> dict:
    rows = [(float(s[0]), _text(s[2]), _text(s[3])) for s in r.get("segments") or []
            if isinstance(s, list) and len(s) >= 4 and _num(s[0]) is not None]
    title, summary = _text(r.get("title")), _text(r.get("summary"))
    heads = [("title", None, title), ("summary", None, summary)]
    for c in r.get("chapters") if isinstance(r.get("chapters"), list) else []:
        if not isinstance(c, dict):
            continue
        heads.append(("chapter", _num(c.get("start")), _text(c.get("title"))))
        heads += [("chapter", _num(p.get("t")), _text(p.get("text")))
                  for p in (c.get("points") if isinstance(c.get("points"), list) else []) if isinstance(p, dict)]
    blob = _fold("\n".join(f"{en} {tr}" for _, en, tr in rows))  # satır metinlerinde satır sonu yok (_text)
    folded = blob.split("\n") if rows else []
    offs, n = [], 0
    for f in folded:
        offs.append(n)
        n += len(f) + 1
    return {"id": r["id"], "title": title or "Adsız video", "created": str(r.get("created", "")), "rows": rows,
            "heads": [(k, t, s, _fold(s)) for k, t, s in heads if s], "lines": folded, "offs": offs, "blob": blob}


def _records() -> list[dict]:
    """Tüm kayıtların arama indeksi; dosya değişmedikçe yeniden okunmaz."""
    d = library.library_dir()
    out, seen = [], set()
    try:
        entries = list(os.scandir(d))
    except OSError:
        entries = []
    for e in entries:
        if not e.name.endswith(".json"):
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _cache.get(e.path)
        if not hit or hit[0] != stamp:
            try:
                r = library.load(e.name[:-5])
                ix = _build(r) if r and r.get("id") == e.name[:-5] else None
            except (ValueError, TypeError, KeyError, OverflowError):  # bozuk kayıt
                ix = None
            hit = _cache[e.path] = (stamp, ix)
        seen.add(e.path)
        if hit[1]:
            out.append(hit[1])
    for gone in set(list(_cache)) - seen:  # silinen kayıt bellekte de kalmaz
        _cache.pop(gone, None)  # arayüz ısıtma için başka iş parçacığından da çağırabilir
    return sorted(out, key=lambda r: r["created"], reverse=True)


def _snippet(text: str, terms: list[str]) -> str:
    if len(text) <= SNIPPET:
        return text
    f = _plain(text)
    at = min((i for t in terms if (i := f.find(t)) >= 0), default=0)
    a = max(0, min(at - SNIPPET // 4, len(text) - SNIPPET))
    return ("…" if a else "") + text[a:a + SNIPPET].strip() + ("…" if a + SNIPPET < len(text) else "")


def _score(kind: str, folded: str, terms: list[str]) -> int:
    whole = folded + " "
    return WEIGHT[kind] + 5 * (len(terms) > 1 and " " + " ".join(terms) in folded) + 2 * all(f" {t} " in whole for t in terms)


def _line_hits(r: dict, terms: list[str]) -> list[tuple[int, int, int]]:
    """-> (puan, ilk satır, son satır): tüm sözcükler NEAR komşu satır içinde."""
    if not all(" " + t in r["blob"] for t in terms):
        return []
    at: dict[int, set] = {}
    for t in terms:
        pos = r["blob"].find(" " + t)
        while pos >= 0:
            i = bisect.bisect_right(r["offs"], pos) - 1
            at.setdefault(i, set()).add(t)
            pos = r["blob"].find(" " + t, r["offs"][i + 1]) if i + 1 < len(r["offs"]) else -1
    out, last = [], -1
    for i in sorted(at):
        if i <= last:
            continue
        got, end = set(), i
        for j in range(i, i + NEAR):
            if at.get(j, set()) - got:
                got |= at[j]
                end = j
            if len(got) == len(set(terms)):
                out.append((_score("line", r["lines"][i] if end == i else "".join(r["lines"][i:end + 1]), terms) - (end - i), i, end))
                last = end
                break
    return out


def find(query: str, limit: int = 50) -> list[dict]:
    """-> [{"id", "title", "t": sn | None, "text", "kind": "title"|"summary"|"chapter"|"line"}], en ilgili önce."""
    terms = _fold(query or "").split()
    if not terms:
        return []
    groups = []
    for r in _records():
        hits = [(_score(k, f, terms), k, t, s) for k, t, s, f in r["heads"] if all(" " + x in f for x in terms)]
        hits += [(score, "line", None, (i, j)) for score, i, j in _line_hits(r, terms)]
        if hits:
            hits.sort(key=lambda h: -h[0])  # eşitlerde zaman sırası korunur
            groups.append((r, hits[:limit]))
    groups.sort(key=lambda g: -g[1][0][0])  # eşitlerde yeni kayıt önce
    out = []
    for turn in range(0, limit, PER_TURN):
        for r, hits in groups:
            for _, kind, t, s in hits[turn:turn + PER_TURN]:
                if kind == "line":
                    i, j = s
                    t, rows = r["rows"][i][0], r["rows"][i:j + 1]
                    en, tr = (" ".join(row[c] for row in rows) for c in (1, 2))
                    s = max((tr, en), key=lambda x: sum(" " + q in _fold(x) for q in terms))  # eşitse Türkçe
                out.append({"id": r["id"], "title": r["title"], "t": t, "text": _snippet(s, terms), "kind": kind})
                if len(out) >= limit:
                    return out
    return out


def _windows(r: dict) -> list[range]:
    n = len(r["rows"])
    return [range(a, min(a + ask.WIN, n)) for a in range(0, n, ask.STEP) if a == 0 or a + ask.WIN - ask.STEP < n]


def _vectors(r: dict, wins: list[range], cfg: Config, budget: list[int]) -> np.ndarray | None:
    """Kaydın pencere gömmeleri; içerik ve modele göre diske saklanır (bozuksa yeniden hesaplanır).
    Önbellekte yoksa ve bu sorunun payı (budget) bittiyse None."""
    texts = [f"title: {r['title']} | text: " + " ".join(r["rows"][i][1] for i in w) + " " + " ".join(r["rows"][i][2] for i in w) for w in wins]
    key = hashlib.sha1("\n".join([ask.EMBED_MODEL, *texts]).encode("utf-8", "replace")).hexdigest()
    p = library.embed_path(r["id"])
    try:
        with np.load(p, allow_pickle=False) as z:
            if str(z["key"]) == key and len(z["v"]) == len(wins):
                return z["v"].astype(np.float32)
    except Exception:  # yok ya da bozuk
        pass
    if budget[0] <= 0:
        return None
    budget[0] -= len(wins)
    v = ask._embed(cfg, texts).astype(np.float32)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.stem + ".tmp.npz")
        np.savez(tmp, key=key, v=v.astype(np.float16))
        os.replace(tmp, p)
    except OSError:
        pass
    return v


def _prune_cache(folder) -> None:
    """Sınır aşılırsa en eski yazılan gömmeler silinir."""
    try:
        files = sorted(((p.stat().st_mtime, p.stat().st_size, p) for p in folder.glob("*.npz")), reverse=True)
        total = 0
        for _, size, p in files:
            total += size
            if total > CACHE_BYTES:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def _lexical(recs: list[dict], wins: list[tuple[int, range]], question: str) -> list[int]:
    """Sözcük örtüşmesine göre pencere sırası. Türkçe ekler için sözcüğün ilk 5 harfi, sözcük başında aranır."""
    stems = {" " + w[:5] for w in _fold(question).split() if len(w) > 1 and w not in _STOP}
    texts = ["".join(recs[k]["lines"][i] for i in w) for k, w in wins]
    idf = {s: math.log(1 + len(wins) / df) for s in stems if (df := sum(s in t for t in texts))}
    titles = [_fold(r["title"]) for r in recs]
    scores = [sum(v for s, v in idf.items() if s in t) + sum(v / 2 for s, v in idf.items() if s in titles[k])
              for (k, _), t in zip(wins, texts)]
    return [i for i in sorted(range(len(wins)), key=lambda i: -scores[i]) if scores[i] > 0]


def _pick(recs: list[dict], question: str, cfg: Config) -> list[tuple[int, int]]:
    """-> modele verilecek (kayıt sırası, satır sırası) çiftleri. Hepsi sığıyorsa hepsi."""
    claude = cfg.provider == "anthropic"
    everything = [(k, i) for k, r in enumerate(recs) for i in range(len(r["rows"])) if r["rows"][i][1]]
    cost = sum(len(recs[k]["rows"][i][1]) + ask.NUM_CHARS for k, i in everything)
    if cost <= (ask.CLAUDE_CHARS if claude else ask.FULL_CHARS):
        return everything
    wins, ranges = [], []
    for k, r in enumerate(recs):
        ws = _windows(r)
        ranges.append(ws)
        wins += [(k, w) for w in ws]
    lex = _lexical(recs, wins, question)
    order, top = lex, TOP_CLAUDE if claude else TOP
    if ollama.status(cfg, ask.EMBED_MODEL) == "ok":
        try:
            budget, vecs, ids, start = [NEW_WINDOWS], [], [], 0
            for r, ws in zip(recs, ranges):  # yeniden eskiye: henüz gömülmeyen kayıtlar yalnız sözcükle aranır
                if ws and (got := _vectors(r, ws, cfg, budget)) is not None:
                    vecs.append(got)
                    ids += range(start, start + len(ws))
                start += len(ws)
            q = ask._embed(cfg, ["task: search result | query: " + question])[0]
            sem = [ids[i] for i in np.argsort(-(np.concatenate(vecs) @ q.astype(np.float32)))]
            # ilk sözcük eşleşmeleri (özel ad, terim) öne eklenir, kalanı anlam sırası doldurur
            order = list(dict.fromkeys([*sem[:top * 2 // 3], *lex[:top // 3], *sem]))
            _prune_cache(library.embed_path(recs[0]["id"]).parent)
        except (RuntimeError, ValueError):  # gömme başarısız: sözcük eşleşmesiyle devam
            pass
    cap, per, first, rest = PER_RECORD * (5 if claude else 1), {}, [], []
    for i in order:  # bir kayıt yeri doldurmadan önce öbürleri de sıra alır; yer kalırsa fazlası geri gelir
        k = wins[i][0]
        per[k] = per.get(k, 0) + 1
        (first if per[k] <= cap else rest).append(i)
    return sorted({(wins[i][0], j) for i in (first + rest)[:top] for j in wins[i][1] if recs[wins[i][0]]["rows"][j][1]})


def answer_all(question: str, cfg: Config) -> dict:
    """-> {"answer": str, "sources": [{"id", "title", "t"}], "found": bool}; hatalarda Türkçe RuntimeError."""
    question = (question or "").strip()[:ask.MAX_QUESTION]
    if not question:
        raise RuntimeError("Soru boş.")
    recs = [r for r in _records() if r["rows"]]
    if not recs:
        raise RuntimeError("Kütüphanede soru sorulacak bir döküm yok.")
    ask.preflight(cfg)
    picked = _pick(recs, question, cfg)
    missing = {"answer": NOT_FOUND, "sources": [], "found": False}
    if not picked:
        return missing
    lines, last = [], None
    for n, (k, i) in enumerate(picked, 1):
        if k != last:
            last = k
            lines.append(f"\nKayıt: {recs[k]['title']}")
        lines.append(f"{n}: {recs[k]['rows'][i][1]}")
    ctx = ask.CTX_FULL if len(picked) > TOP * ask.WIN else ask.CTX_PART
    user = "Cümleler:" + "\n".join(lines) + f"\n\nSoru: {question}"
    body, nums, none = ask._cited(cfg, user, set(range(1, len(picked) + 1)), ctx, SYS)
    if none:
        return missing
    sources = [{"id": recs[k]["id"], "title": recs[k]["title"], "t": recs[k]["rows"][i][0]}
               for k, i in (picked[n - 1] for n in sorted(nums[:ask.MAX_SOURCES]))]
    return {"answer": body, "sources": sources, "found": True}
