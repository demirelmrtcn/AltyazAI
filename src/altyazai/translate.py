"""İngilizce -> Türkçe altyazı çevirisi (Ollama ya da Anthropic). Sözlük terimleri İngilizce kalır."""
import json
import re
import urllib.error
import urllib.request
from functools import lru_cache

from .config import GLOSSARY_PATH, Config

GROUP = 12  # cümle başına ~300 karaktere kadar; num_ctx içinde kalsın
CONTEXT = 3


@lru_cache(maxsize=1)
def load_glossary() -> list[str]:
    lines = GLOSSARY_PATH.read_text(encoding="utf-8").splitlines()
    return [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def _system(must_keep: list[str] | None = None) -> str:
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


def missing_terms(src: str, tr: str) -> list[str]:
    """Kaynakta geçip çeviride kaybolan ya da parantez içine alınmış sözlük terimleri."""
    def has(term, text, suffix):
        return re.search(rf"(?<!\w){re.escape(term)}{suffix}(?!\w)", text, re.I) is not None
    def paren(term, text):
        return re.search(rf"\(\s*{re.escape(term)}\s*\)", text, re.I) is not None
    plural, turkish = r"(?:s|es|['’]s)?", r"(?:['’]\w+)?"  # kaynakta çoğul/iyelik, çeviride Türkçe ek
    return [t for t in load_glossary()
            if (has(t, src, plural) and not has(t, tr, turkish)) or (paren(t, tr) and not paren(t, src))]


def translate_one(text: str, cfg: Config, context: list[str] | None = None, must_keep: list[str] | None = None,
                  timeout: float = 600) -> str:
    out = _call(_system(must_keep), _prompt([text], context or []), cfg, timeout)
    got = parse_numbered(out, 1)
    return got[0] if got else _PREFIX.sub("", " ".join(out.split())) or text


def _group(texts: list[str], context: list[str], cfg: Config) -> list[str]:
    got = parse_numbered(_call(_system(), _prompt(texts, context), cfg), len(texts))
    if got:
        return got
    if len(texts) == 1:
        return [translate_one(texts[0], cfg, context)]
    h = len(texts) // 2  # bozuk çıktıda aynı isteği tekrarlamak yerine ikiye böl
    return _group(texts[:h], context, cfg) + _group(texts[h:], context + texts[:h], cfg)


def translate(texts: list[str], cfg: Config, on_progress=None, resume: list[str] | None = None, checkpoint=None) -> list[str]:
    """resume: önceki turda çevrilmiş ilk satırlar (GROUP katı); checkpoint(result) her grup bitince çağrılır."""
    result: list[str] = list(resume or [])
    for i in range(len(result), len(texts), GROUP):
        chunk = texts[i:i + GROUP]
        result += _group(chunk, texts[max(0, i - CONTEXT):i], cfg)
        if checkpoint:
            checkpoint(list(result))
        if on_progress:
            on_progress(len(result), len(texts))
    for i, (src, tr) in enumerate(zip(texts, result)):
        miss = missing_terms(src, tr)
        if miss:
            result[i] = translate_one(src, cfg, texts[max(0, i - CONTEXT):i], miss)
    return result


MAX_CPS, TARGET_CPS = 17, 15


def shorten(srcs: list[str], trs: list[str], durs: list[float], cfg: Config, on_progress=None) -> list[str]:
    """Okuma hızı MAX_CPS'i aşan çevirileri tek turda kısaltır; limit aşılırsa ya da terim kaybolursa eskisi kalır."""
    result = list(trs)
    todo = [i for i, (t, d) in enumerate(zip(trs, durs)) if len(t) / d > MAX_CPS]
    system = ("Altyazı editörüsün. Numaralı Türkçe altyazı satırlarını, başındaki [en fazla N karakter] sınırına uyacak şekilde kısalt. "
              "Anlamı ve İngilizce teknik terimleri aynen koru, parantez kullanma. Numaraları koru; yalnızca 'N: metin' satırlarını yaz.")
    for k in range(0, len(todo), GROUP):
        idx = todo[k:k + GROUP]
        limits = [int(TARGET_CPS * durs[i]) for i in idx]
        user = "\n".join(f"{n}: [en fazla {lim} karakter] {trs[i]}" for n, (i, lim) in enumerate(zip(idx, limits), 1))
        got = parse_numbered(_call(system, user, cfg), len(idx))
        for i, lim, new in zip(idx, limits, got or []):
            new = re.sub(r"^\[[^\]]*\]\s*", "", new)  # model sınır etiketini geri yazabiliyor
            if len(new) <= lim and not missing_terms(srcs[i], new):
                result[i] = new
        if on_progress:
            on_progress(min(k + GROUP, len(todo)), len(todo))
    return result
