"""İngilizce -> Türkçe altyazı çevirisi (Ollama ya da Anthropic). Sözlük terimleri İngilizce kalır."""
import json
import re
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
        "- Girdideki satır sayısını ve 'N: ' numaralarını aynen koru; her satır için tek satır çıktı ver.\n"
        "- Yalnızca 'N: çeviri' satırlarını yaz; açıklama, not, tırnak ekleme."
    )
    if must_keep:
        s += "\n- Bu terimler çeviride MUTLAKA İngilizce aynen geçmeli: " + ", ".join(must_keep)
    return s


def _call(system: str, user: str, cfg: Config, timeout: float = 600) -> str:
    if cfg.provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=cfg.api_key(), timeout=timeout)
        r = client.messages.create(model=cfg.anthropic_model, max_tokens=4096, temperature=0.2,
                                   system=system, messages=[{"role": "user", "content": user}])
        return "".join(b.text for b in r.content if b.type == "text")
    body = {"model": cfg.ollama_model, "stream": False, "think": False, "keep_alive": "2m",
            "options": {"temperature": 0.2, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(cfg.ollama_url.rstrip("/") + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["message"]["content"]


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
    """Kaynakta geçip çeviride kaybolan sözlük terimleri."""
    def has(term, text):
        return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I) is not None
    return [t for t in load_glossary() if has(t, src) and not has(t, tr)]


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


def translate(texts: list[str], cfg: Config) -> list[str]:
    result: list[str] = []
    for i in range(0, len(texts), GROUP):
        chunk = texts[i:i + GROUP]
        result += _group(chunk, texts[max(0, i - CONTEXT):i], cfg)
    for i, (src, tr) in enumerate(zip(texts, result)):
        miss = missing_terms(src, tr)
        if miss:
            result[i] = translate_one(src, cfg, texts[max(0, i - CONTEXT):i], miss)
    return result
