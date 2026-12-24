"""İngilizce -> Türkçe altyazı çevirisi (Ollama ya da Anthropic). Sözlük terimleri İngilizce kalır."""
import json
import re
import urllib.error
import urllib.request
from functools import lru_cache

from .config import GLOSSARY_PATH, Config, read_user_glossary

GROUP = 12  # cümle başına ~300 karaktere kadar; num_ctx içinde kalsın
CONTEXT = 3


def parse_glossary(text: str) -> dict[str, str]:
    """`terim` (İngilizce kalır: değer terimin kendisi) ya da `terim = karşılık` satırları; bozuk satır yok sayılır."""
    got: dict[str, str] = {}
    for line in text.lstrip("\ufeff").splitlines():
        term, _, value = line.partition("=")
        term = " ".join(term.split())
        if term and not term.startswith("#"):  # yalnız satır başındaki # nottur: "C#" bir terim
            got[term] = " ".join(value.split()) or term
    return got


def _keeps(term: str, value: str) -> bool:
    return value.casefold() == term.casefold()


@lru_cache(maxsize=1)
def _bundled() -> dict[str, str]:
    return {l.strip(): l.strip() for l in GLOSSARY_PATH.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.lstrip().startswith("#")}


def load_glossary(terms: dict[str, str] | None = None) -> dict[str, str]:
    """Birleşik sözlük: kişisel > videonun terimleri > paketteki liste (büyük/küçük harf duyarsız).
    Kişisel dosya her seferinde yeniden okunur; okunamazsa iş onsuz sürer."""
    try:
        user = parse_glossary(read_user_glossary())
    except (OSError, UnicodeError):
        user = {}
    merged: dict[str, tuple[str, str]] = {}
    for d in (_bundled(), terms or {}, user):
        merged |= {t.casefold(): (t, v) for t, v in d.items()}
    return dict(merged.values())


def _has(term: str, text: str, suffix: str = r"(?:s|es|['’]s)?") -> bool:  # kaynakta çoğul/iyelik
    return re.search(rf"(?<!\w){re.escape(term)}{suffix}(?!\w)", text, re.I) is not None


def present(glossary: dict[str, str], texts: list[str]) -> dict[str, str]:
    """Sözlüğün metinde geçen girdileri."""
    joined = "\n".join(texts)
    return {t: v for t, v in glossary.items() if _has(t, joined)}


def _hints(glossary: dict[str, str]) -> str:
    keep = [t for t, v in glossary.items() if _keeps(t, v)]
    fixed = [f"{t} = {v}" for t, v in glossary.items() if not _keeps(t, v)]
    s = ""
    if keep:
        s += "\n- Bu terimler çeviride İngilizce aynen geçmeli (Türkçe ek apostrofla): " + ", ".join(keep)
    if fixed:
        s += "\n- Şu ifadeleri hep aynı karşılıkla çevir (Türkçe ek alabilir): " + "; ".join(fixed)
    return s


def _system(must_keep: list[str] | None = None, glossary: dict[str, str] | None = None) -> str:
    s = (
        "Sen profesyonel bir altyazı çevirmenisin. İngilizce altyazı satırlarını doğal, akıcı, "
        "konuşma dilinde Türkçeye çevir. Kurallar:\n"
        "- Yapay zeka/yazılım terimleri, kod, ürün, şirket ve model adları ÇEVRİLMEZ, İngilizce aynen kalır "
        "(ör. machine learning, LLM, RAG, fine-tuning, prompt, embedding, token, GPU). "
        "Bu terimlerin Türkçe karşılığını ya da parantez içinde açıklamasını ASLA ekleme "
        "(yanlış: 'özellik mühendisliği (feature engineering)'; doğru: 'feature engineering').\n"
        "- Sözlük yalnız örnektir: sözlükte olmasa bile TÜM teknik, bilimsel, matematik ve programlama terimleri "
        "(calculus, derivative, chain rule, cost function, gradient, sigmoid, ReLU, neural network vb.) İngilizce kalır; "
        "Türkçe ekler apostrofla eklenir (gradient'i, calculus'a, neural network'ün). Parantez içinde açıklama ya da çeviri YOK.\n"
        "- Altyazı çevirisi: kısa ve öz yaz, anlamı koru, gereksiz kelimeleri at; Türkçe metin İngilizce kaynaktan uzun olmasın.\n"
        "- Girdideki satır sayısını ve 'N: ' numaralarını aynen koru; her satır için tek satır çıktı ver.\n"
        "- Yalnızca 'N: çeviri' satırlarını yaz; açıklama, not, tırnak ekleme."
    )
    s += _hints(glossary or {})
    if must_keep:
        s += "\n- Bu terimler çeviride MUTLAKA İngilizce aynen geçmeli: " + ", ".join(must_keep)
    return s


def _call(system: str, user: str, cfg: Config, timeout: float = 600, think: bool = False,
          num_ctx: int = 8192) -> str:
    """think: Ollama modeli yanıttan önce düşünür (yavaş, daha güvenilir); desteklemeyen modelde düşünmeden sorulur."""
    if cfg.provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=cfg.api_key(), timeout=timeout)
        r = client.messages.create(model=cfg.anthropic_model, max_tokens=4096, temperature=0.2,
                                   system=system, messages=[{"role": "user", "content": user}])
        return "".join(b.text for b in r.content if b.type == "text")
    body = {"model": cfg.ollama_model, "stream": False, "think": think, "keep_alive": "2m",
            "options": {"temperature": 0.2, "num_ctx": num_ctx},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(cfg.ollama_url.rstrip("/") + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)["message"]["content"]
    except urllib.error.HTTPError as e:
        if think and e.code == 400:  # "does not support thinking"
            return _call(system, user, cfg, timeout, num_ctx=num_ctx)
        raise


_LINE = re.compile(r"^\s*(\d+)\s*(?::\s*|[.)\-]\s+|[.)\-]$)(.*)$")  # "3.5 milyon" madde sayılmaz
_PREFIX = re.compile(r"^\s*\d+\s*[:.)]\s*")


def parse_numbered(out: str, n: int) -> list[str] | None:
    """'1: ...' satırlarını ayrıştırır; 1..n eksiksiz değilse None."""
    got: dict[int, str] = {}
    last = None
    for line in out.splitlines():
        m = _LINE.match(line)
        if m and int(m[1]) in range(1, n + 1) and int(m[1]) not in got:
            last = int(m[1])
            got[last] = m[2].strip()
        elif line.strip() and last in got:
            got[last] += " " + line.strip()  # satır bölünmüşse birleştir
    if sorted(got) != list(range(1, n + 1)) or not all(got.values()):
        return None
    return [got[i] for i in range(1, n + 1)]


def _numbered(texts: list[str]) -> str:
    return "\n".join(f"{i}: {t}" for i, t in enumerate(texts, 1))


def _prompt(texts: list[str], context: list[str]) -> str:
    ctx = ("Önceki satırlar (yalnızca bağlam, ÇEVİRME):\n" + "\n".join(context) + "\n\n") if context else ""
    return ctx + "Çevrilecek satırlar:\n" + _numbered(texts)


def missing_terms(src: str, tr: str, glossary: dict[str, str] | None = None) -> list[str]:
    """Kaynakta geçip çeviride kaybolan ya da parantez içine alınmış, İngilizce kalması gereken sözlük terimleri.
    Sabit Türkçe karşılıklar denetlenmez (ek ve ünsüz yumuşaması: kitap -> kitabı)."""
    glossary = load_glossary() if glossary is None else glossary
    for t, v in glossary.items():
        if not _keeps(t, v):  # "gradient descent = ..." varken içindeki "gradient" aranmasın
            src = re.sub(rf"(?<!\w){re.escape(t)}(?:s|es)?(?!\w)", " ", src, flags=re.I)

    def paren(term, text):
        return re.search(rf"\(\s*{re.escape(term)}\s*\)", text, re.I) is not None
    turkish = r"(?:['’]\w+)?"  # çeviride Türkçe ek
    return [t for t, v in glossary.items() if _keeps(t, v)
            and ((_has(t, src) and not _has(t, tr, turkish)) or (paren(t, tr) and not paren(t, src)))]


def translate_one(text: str, cfg: Config, context: list[str] | None = None, must_keep: list[str] | None = None,
                  timeout: float = 600, terms: dict[str, str] | None = None) -> str:
    system = _system(must_keep, present(load_glossary(terms), [text]))
    out = _call(system, _prompt([text], context or []), cfg, timeout)
    got = parse_numbered(out, 1)
    return got[0] if got else _PREFIX.sub("", " ".join(out.split())) or text


def _group(texts: list[str], context: list[str], cfg: Config, glossary: dict[str, str]) -> list[str]:
    system = _system(glossary=present(glossary, texts))
    got = parse_numbered(_call(system, _prompt(texts, context), cfg), len(texts))
    if got:
        return got
    if len(texts) == 1:
        return [translate_one(texts[0], cfg, context, terms=glossary)]
    h = len(texts) // 2  # bozuk çıktıda aynı isteği tekrarlamak yerine ikiye böl
    return _group(texts[:h], context, cfg, glossary) + _group(texts[h:], context + texts[:h], cfg, glossary)


def translate(texts: list[str], cfg: Config, on_progress=None, resume: list[str] | None = None, checkpoint=None,
              terms: dict[str, str] | None = None) -> list[str]:
    """resume: önceki turda çevrilmiş ilk satırlar (GROUP katı); checkpoint(result) her grup bitince çağrılır.
    terms: videonun terim listesi (terms.extract)."""
    glossary = load_glossary(terms)
    result: list[str] = list(resume or [])
    for i in range(len(result), len(texts), GROUP):
        chunk = texts[i:i + GROUP]
        result += _group(chunk, texts[max(0, i - CONTEXT):i], cfg, glossary)
        if checkpoint:
            checkpoint(list(result))
        if on_progress:
            on_progress(len(result), len(texts))
    for i, (src, tr) in enumerate(zip(texts, result)):
        miss = missing_terms(src, tr, glossary)
        if miss:
            result[i] = translate_one(src, cfg, texts[max(0, i - CONTEXT):i], miss, terms=terms)
    return result


MAX_CPS, TARGET_CPS = 17, 15


def shorten(srcs: list[str], trs: list[str], durs: list[float], cfg: Config, on_progress=None,
            terms: dict[str, str] | None = None) -> list[str]:
    """Okuma hızı MAX_CPS'i aşan çevirileri tek turda kısaltır; limit aşılırsa ya da terim kaybolursa eskisi kalır."""
    glossary = load_glossary(terms)
    result = list(trs)
    todo = [i for i, (t, d) in enumerate(zip(trs, durs)) if len(t) / d > MAX_CPS]
    system = ("Altyazı editörüsün. Numaralı Türkçe altyazı satırlarını, başındaki [en fazla N karakter] sınırına uyacak şekilde kısalt. "
              "Anlamı ve İngilizce teknik terimleri aynen koru, parantez kullanma. Numaraları koru; yalnızca 'N: metin' satırlarını yaz.")
    for k in range(0, len(todo), GROUP):
        idx = todo[k:k + GROUP]
        limits = [int(TARGET_CPS * durs[i]) for i in idx]
        user = "\n".join(f"{n}: [en fazla {lim} karakter] {trs[i]}" for n, (i, lim) in enumerate(zip(idx, limits), 1))
        got = parse_numbered(_call(system + _hints(present(glossary, [srcs[i] for i in idx])), user, cfg), len(idx))
        for i, lim, new in zip(idx, limits, got or []):
            new = re.sub(r"^\[[^\]]*\]\s*", "", new)  # model sınır etiketini geri yazabiliyor
            if len(new) <= lim and not missing_terms(srcs[i], new, glossary):
                result[i] = new
        if on_progress:
            on_progress(min(k + GROUP, len(todo)), len(todo))
    return result
