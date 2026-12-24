"""Videoya özgü terim listesi: çeviriden önce tekrar eden ad ve terimler bulunur, tek bir model isteğiyle sabitlenir."""
import re
from collections import Counter

from . import translate as T
from .config import Config

MIN_LINES = 40  # kısa videoda (3 gruptan az) tutarsızlık sorunu yok
MIN_COUNT = 3
MAX_CANDIDATES = 70
MAX_TERMS = 30
TIMEOUT = 120

_STOP = set("""a about above after again all also am an and any are around as at back be because been before being
both but by can come could did do does doing done down each entire even every few first for from get gets getting give go goes
going gonna good got had has have having he her here him his how i if in into is it its just know let like little look
lot make makes making many may me more most much my need new next no not now of off ok okay on once one only or other
our out over own people pretty put really right same say says see she so some something start still such take tell than
that the their them then there these they thing things think this those through time to too two up us use used using very
want was way we well were what when where which while who why will with within without would yeah yes you your""".split())
_WORD = re.compile(r"[A-Za-z0-9](?:[\w+./'’-]*[\w+])?")


def _candidates(texts: list[str], known: set[str]) -> list[tuple[str, int]]:
    """(ifade, geçiş sayısı): en az MIN_COUNT kez geçen 1-3 kelimelik ifadeler; adlar ve öbekler önce."""
    count: Counter = Counter()
    forms: dict[str, Counter] = {}
    named: set[str] = set()
    for text in texts:
        for part in re.split(r"[.,;:!?()\"]+(?:\s|$)", text):
            words = _WORD.findall(part)
            for n in (1, 2, 3):
                for i in range(len(words) - n + 1):
                    gram = words[i:i + n]
                    ends = (gram[0].lower(), gram[-1].lower())
                    if any(w in _STOP or "'" in w or "’" in w or len(w) < 2 or w.isdigit() for w in ends) or {"and", "or"} & set(gram):
                        continue
                    if n == 1 and gram[0].islower() and gram[0].endswith(("ly", "ed")):  # weekly, scheduled: terim değil
                        continue
                    phrase = " ".join(gram)
                    key = phrase.lower()
                    count[key] += 1
                    forms.setdefault(key, Counter())[phrase] += 1
                    if i and any(w[0].isupper() for w in gram):  # cümle ortasında büyük harf: ad
                        named.add(key)
    for key in [k for k in count if k.endswith("s") and k[:-1] in count]:  # çoğul tekile sayılır
        count[key[:-1]] += count.pop(key)
    keys = [k for k, c in count.items() if c >= MIN_COUNT and k not in known]
    keys = [k for k in keys  # hep daha uzun bir öbeğin içinde geçen parça atılır ("upper left" -> "upper left-hand corner")
            if not any(k != o and f" {k} " in f" {o} " and count[o] >= count[k] for o in keys)]
    keys.sort(key=lambda k: count[k] * (2 if k in named or " " in k else 1), reverse=True)
    return [(forms[k].most_common(1)[0][0], count[k]) for k in keys[:MAX_CANDIDATES]]


# ponytail: elle tutulan küçük liste; Türkçesi oturmuş gündelik bilgisayar kelimeleri zorla İngilizce kalmasın
_EVERYDAY = {"app", "button", "click", "computer", "file", "folder", "instruction", "log", "table", "task", "test"}

_SYSTEM = (
    "Below are numbered phrases that recur in the subtitles of a video, after a sample of the subtitles.\n"
    "Label EVERY number with exactly one letter:\n"
    "N = name of a product, company, person or file\n"
    "T = technical term or app feature of this field\n"
    "O = ordinary English word or phrase\n"
    "Output one line per number, like `3: O`. Nothing else."
)
_LABEL = re.compile(r"^\W*(\d+)\s*[:.)=-]\s*([NTO])\b", re.M)


def _parse(out: str, candidates: list[str]) -> dict[str, str]:
    """N/T etiketli adaylar İngilizce kalır; model karşılık uyduramaz (teknik terim Türkçeleşmesin)."""
    got = {int(n): label for n, label in _LABEL.findall(out)}
    keep = [c for i, c in enumerate(candidates, 1) if got.get(i) in ("N", "T") and c.lower() not in _EVERYDAY]
    return {c: c for c in keep[:MAX_TERMS]}


def extract(texts: list[str], cfg: Config, progress=None) -> dict[str, str]:
    """{terim: terim} (İngilizce kalacaklar). Kısa videoda ya da herhangi bir hatada {}."""
    if len(texts) < MIN_LINES:
        return {}
    try:
        cands = [c[0] for c in _candidates(texts, {t.casefold() for t in T.load_glossary()})]
        if not cands:
            return {}
        if progress:
            progress("Terimler belirleniyor", 0.5)
        mid = len(texts) // 5
        user = ("Sample: " + " ".join(texts[:4] + texts[mid:mid + 4]) + "\n\n"
                + "\n".join(f"{i}: {c}" for i, c in enumerate(cands, 1)))
        return _parse(T._call(_SYSTEM, user, cfg, TIMEOUT, think=True), cands)  # düşünmeden etiketler çok hatalı
    except Exception:  # model/ağ/bozuk çıktı işi durdurmaz; KeyboardInterrupt geçer
        return {}
