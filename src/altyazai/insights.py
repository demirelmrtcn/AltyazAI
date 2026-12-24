"""Bölümler ve özet: modele numaralı cümleler verilir, model yalnız cümle numarası ve Türkçe metin döndürür.
Süreler her zaman cümlelerin kendi zamanından gelir; modelin verdiği numaralar doğrulanır."""
import bisect
import hashlib
import json
import re
import time

from . import translate as T
from .config import Config

WINDOW = 12000  # bir istekteki en çok karakter (~3000 token); num_ctx 8192'de çıktıya da yer kalır
SEC_PER_CHAPTER = 180  # modelden istenen bölüm sıklığı
MIN_CHAPTER = 120  # bundan kısa bölüm bırakılmaz
POINT_CHARS = 8000  # ana nokta isteği parçası (gerçek videolarda denendi)
METHOD = 4  # yöntem sürümü: checkpoint anahtarına girer, eski yarım işler karışmasın
MIN_POINTS, MAX_POINTS, SEC_PER_POINT = 4, 8, 90  # bölümdeki en çok nokta: uzunluğuna göre 4-8
TIMEOUT = 240
MIN_BUDGET, BUDGET_PER_VIDEO_SEC = 600, 0.5  # tüm bölüm+özet işi için süre sınırı: en az 10 dk, ya da video süresinin yarısı (gemma4:e4b ~%3 tutuyor)
_now = time.monotonic
_until = 0.0  # build'in bitiş zamanı (build tek seferde bir iş için çalışır)

_LINE = re.compile(r"^\W*(\d+)\s*[:.)\-]\s*(.+?)\s*$")

_SEG = ("Videonun konuşma metni numaralı İngilizce cümlelerle verilecek. Konunun belirgin biçimde değiştiği yerleri bul. "
        "Her yeni bölüm için o bölümün İLK cümlesinin numarasını ve kısa Türkçe başlığını (en çok 6 kelime) yaz. "
        "Teknik terimler İngilizce kalır. Numaralar artan sırada olsun. Yalnızca 'N: Başlık' satırlarını yaz, başka hiçbir şey yazma.")
_POINTS = ('Sana bir videonun bir bölümünün konuşma metni numaralı İngilizce cümlelerle verilecek. Videoyu izlemeyen birine bu bölümde ne anlatıldığını aktaran ana noktaları Türkçe yaz.\n'
           '- Konuşmacının savunduğu fikirleri, açıklamaları, gerekçeleri ve sonuçları seç. Selamlaşma, şaka, teşekkür ve hikâye ayrıntılarını alma; bir hikâye varsa neyi göstermek için anlatıldığını yaz.\n'
           '- Cümleleri tek tek çevirme: birkaç cümlenin ortak anlamını kendi cümlenle, doğal ve dilbilgisi doğru Türkçeyle yaz.\n'
           '- Her nokta tek başına anlaşılsın (kim, ne). Yalnızca metindeki bilgiyi kullan.\n'
           '- Günlük kelimeler Türkçe olsun; yalnız yerleşik teknik terimler (backpropagation, machine learning gibi) İngilizce kalır.\n'
           '- Her satır: o noktanın anlatılmaya başladığı cümlenin numarası, iki nokta, ana nokta. Numaralar artan sırada. Başka hiçbir şey yazma.')
_SUMMARY = ('Bir videonun bölümleri ve ana noktaları verilecek. Videoyu izlemeyen birine videonun ne anlattığını aktaran 3-4 cümlelik Türkçe özet yaz.\n'
            '- İlk cümle videonun asıl konusunu ya da savını söylesin; sonrakiler onu destekleyen en önemli fikirleri ve varılan sonucu.\n'
            '- Yalnızca verilen bilgiyi kullan. Doğal, dilbilgisi doğru Türkçe yaz. Günlük kelimeler Türkçe, yerleşik teknik terimler İngilizce.\n'
            '- Yalnızca özet paragrafını yaz.')
_SEC = ('Bir video bölümünün numaralı notları verilecek. Videoyu izlemeyen birine bu bölümü en iyi anlatan notları seç: asıl fikirler, gerekçeler ve sonuçlar. Şaka, örnek ayrıntısı ve birbirini tekrar eden notları seçme. Notların bölümün başını, ortasını ve sonunu temsil etmesine dikkat et. Yalnızca seçtiğin notların numaralarını virgülle ayırarak yaz.')
_RETITLE = ('Bir video bölümünün ana noktaları verilecek. Bölümün tamamını anlatan 2-4 kelimelik kısa bir Türkçe başlık yaz (en çok 30 karakter). '
            'Doğal bir isim tamlaması olsun; iki nokta, virgül ve tırnak kullanma, yalnız ilk harf ve özel adlar büyük olsun. Günlük kelimeler Türkçe, yerleşik teknik terimler İngilizce. Yalnızca başlığı yaz.\n'
            'Örnekler: Giriş ve hedef / Kayıp fonksiyonu / Sık yapılan hatalar')
_TITLES = ("İngilizce video bölüm başlıklarını kısa Türkçeye çevir. Teknik terimler, ürün ve özel adlar İngilizce kalır. "
           "Numaraları koru; yalnızca 'N: başlık' satırlarını yaz.")


def _clean(t: str) -> str:
    return t.strip(" \t*#\"'`_")


def _parse(out: str, lo: int, hi: int) -> list[tuple[int, str]] | None:
    """'N: metin' satırları; numaralar lo..hi aralığında, kesin artan (tekrarsız) değilse None."""
    rows = [(int(m[1]), _clean(m[2])) for m in map(_LINE.match, out.splitlines()) if m]
    nums = [n for n, _ in rows]
    if not rows or not all(t for _, t in rows) or not all(lo <= n <= hi for n in nums) or any(a >= b for a, b in zip(nums, nums[1:])):
        return None
    return rows


def _parse_points(out: str, lo: int, hi: int) -> list[tuple[int, str]] | None:
    """Hoşgörülü: aralık dışı, sırayı bozan ve boş satırlar atılır; geçerli satır kaldıysa kabul. Hiç yoksa None."""
    rows, last = [], lo - 1
    for m in map(_LINE.match, out.splitlines()):
        if not m:
            continue
        n, text = int(m[1]), _clean(re.sub(r"^\d+\s*[:.)]\s+", "", _clean(m[2])))  # "67: Yapay zeka" -> tekrar numara atılır, "3 tema var" kalır
        if lo <= n <= hi and n > last and text:
            rows.append((n, text))
            last = n
    return rows or None


def _even(items: list, k: int) -> list:
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]


def _select(pts: list[dict], title: str, limit: int, cfg: Config) -> list[dict]:
    """En çok limit nokta: model seçer; geçersiz ya da fazla numara verirse eşit aralıklı seçilir (baştakiler değil)."""
    if len(pts) <= limit:
        return pts
    def parse(o):
        k = sorted({int(x) for x in re.findall(r"\d+", o) if 1 <= int(x) <= len(pts)})
        return k or None
    k = _ask(_SEC, f"En çok {limit} not seç.\nBölüm: {title}\n" + "\n".join(f"{i}: {p['text']}" for i, p in enumerate(pts, 1)), parse, cfg)
    return [pts[i - 1] for i in k] if k and len(k) <= limit else _even(pts, limit)


def _retitle(pts: list[dict], old: str, cfg: Config) -> str:
    """Başlığı seçilen noktalardan yeniden yazdırır; boş, çok satırlı ya da 60 karakterden uzunsa eskisi kalır."""
    def parse(o):
        t = o.strip()
        t = _clean(t.rstrip(".")) if t and "\n" not in t else ""
        return t if t and len(t) <= 60 else None
    return _ask(_RETITLE, "\n".join(p["text"] for p in pts), parse, cfg) or old


def _ask(system: str, user: str, parse, cfg: Config, think: bool = False):
    """Çıktı geçersizse bir kez yeniden dener (think yalnız ilk denemede); yine geçersizse None. Model/ağ hatası olduğu gibi çıkar."""
    for first in (True, False):
        if _now() > _until:
            raise RuntimeError("Özet için ayrılan süre doldu")
        got = parse(T._call(system, user, cfg, TIMEOUT, think=think and first))
        if got is not None:
            return got
    return None


def _pack(nums: list[int], texts: list[str], limit: int | None = None) -> list[list[int]]:
    """Cümle numaralarını limit (varsayılan WINDOW) karakteri aşmayan ardışık gruplara böler (hiçbir cümle atılmaz)."""
    limit = limit or WINDOW
    out, size = [], 0
    for n in nums:
        if not out or size + len(texts[n - 1]) + 8 > limit:
            out.append([])
            size = 0
        out[-1].append(n)
        size += len(texts[n - 1]) + 8
    return out


def _numbered(nums: list[int], texts: list[str]) -> str:
    return "\n".join(f"{n}: {texts[n - 1]}" for n in nums)


def _model_chapters(segs, cfg, say) -> list[dict]:
    texts = [s.text for s in segs]
    wins = _pack(list(range(1, len(texts) + 1)), texts)
    found: list[tuple[int, str]] = []
    for k, w in enumerate(wins):
        say("Bölümler bulunuyor", 0.3 * k / len(wins))
        want = max(1, round((segs[w[-1] - 1].end - segs[w[0] - 1].start) / SEC_PER_CHAPTER))
        want = min(want, max(1, len(w) // 5))  # canlı kayıttaki uzun sessizlikler bölüm sayısını şişirmesin
        rows = _ask(_SEG, f"Yaklaşık {want} bölüm bul.\nCümleler:\n" + _numbered(w, texts), lambda o: _parse(o, w[0], w[-1]), cfg)
        found += rows or []  # geçersiz pencere atlanır: cümleleri önceki bölümde kalır
    keep: list[dict] = []
    for n, title in found:
        start = segs[n - 1].start if keep else 0.0  # ilk bölüm her zaman 0.0'da
        if not keep or start - keep[-1]["start"] >= MIN_CHAPTER:
            keep.append({"start": start, "title": title})
    end = segs[-1].end
    if len(keep) > 1 and end - keep[-1]["start"] < MIN_CHAPTER:
        keep.pop()
    if not keep:
        raise RuntimeError("Model geçerli bölüm sınırı vermedi")
    return keep


def _source_chapters(source: list[dict], duration: float, cfg: Config) -> list[dict]:
    """Videonun kendi bölümleri: zamanlar aynen, başlıklar Türkçeye çevrilir (olmazsa özgün kalır)."""
    ch = sorted((c for c in source if 0 <= c["start"] < duration and c.get("title")), key=lambda c: c["start"])
    ch = [c for i, c in enumerate(ch) if i == 0 or c["start"] > ch[i - 1]["start"]]
    titles = [c["title"] for c in ch]
    tr = _ask(_TITLES, T._numbered(titles), lambda o: T.parse_numbered(o, len(titles)), cfg) if titles else None
    return [{"start": c["start"], "title": _clean(t) or c["title"]} for c, t in zip(ch, tr or titles)]


def _assign(segs, chapters: list[dict]) -> list[list[int]]:
    """Her bölümün cümle numaraları (zamana göre; ilk bölüm baştaki cümleleri de alır)."""
    starts = [c["start"] for c in chapters]
    out: list[list[int]] = [[] for _ in chapters]
    for n, s in enumerate(segs, 1):
        out[max(bisect.bisect_right(starts, s.start) - 1, 0)].append(n)
    return out


def _summarize(lines: list[str], cfg: Config) -> str:
    def ask(group: list[str]) -> str:
        got = _ask(_SUMMARY, "\n".join(group), lambda o: " ".join(o.replace("**", "").split()) if len(o.strip()) >= 20 else None, cfg, think=True)
        if not got:
            raise RuntimeError("Model geçerli özet vermedi")
        return got

    while sum(len(l) + 1 for l in lines) > WINDOW:  # uzun videoda önce gruplar özetlenir
        groups, size = [[]], 0
        before = sum(len(l) + 1 for l in lines)
        for l in lines:
            if groups[-1] and size + len(l) + 1 > WINDOW:
                groups.append([])
                size = 0
            groups[-1].append(l)
            size += len(l) + 1
        lines = [ask(g) for g in groups]
        if sum(len(l) + 1 for l in lines) >= before:  # küçülmüyorsa sonsuz döngü olur
            raise RuntimeError("Özet kısaltılamadı")
    return ask(lines)


def build(segs_en, tr, duration: float, cfg: Config, source_chapters=None, progress=None, resume=None, checkpoint=None) -> dict:
    """segs_en: İngilizce cümleler (Segment); tr: Türkçe karşılıkları (özet İngilizce kaynaktan çıkarıldığı için kullanılmaz).
    progress(metin, 0..1); resume: önceki turun checkpoint'i (model ya da metin değiştiyse yok sayılır); checkpoint(durum) her adımdan sonra.
    Döner: {summary, chapters: [{start, end, title, points: [{t, text}]}]}. Hata olursa istisna fırlatır."""
    global _until
    _until = _now() + max(MIN_BUDGET, BUDGET_PER_VIDEO_SEC * duration)
    say = progress or (lambda *a: None)
    model = cfg.anthropic_model if cfg.provider == "anthropic" else cfg.ollama_model
    raw = "\n".join(s.text for s in segs_en) + json.dumps(source_chapters or [], sort_keys=True)
    key = f"{METHOD}:{cfg.provider}:{model}:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]}"
    st = resume if isinstance(resume, dict) and resume.get("key") == key else {}
    st = {"key": key, "chapters": st.get("chapters"), "points": dict(st.get("points") or {}), "summary": st.get("summary") or "",
          "retitle": bool(st.get("retitle")), "retitled": dict(st.get("retitled") or {})}

    def save():
        if checkpoint:
            checkpoint(json.loads(json.dumps(st)))

    ch = st["chapters"]
    if not (isinstance(ch, list) and ch and all(isinstance(c, dict) and {"start", "title"} <= c.keys() for c in ch)):
        say("Bölümler bulunuyor", 0.0)
        ch = _source_chapters(source_chapters, duration, cfg) if source_chapters else []
        st["retitle"] = not ch  # yalnız modelin bulduğu bölümlerin başlığı noktalardan yeniden yazılır
        st["chapters"] = ch = ch or _model_chapters(segs_en, cfg, say)
        st["points"], st["retitled"], st["summary"] = {}, {}, ""
        save()
    for c, nxt in zip(ch, ch[1:] + [{"start": max(duration, segs_en[-1].end)}]):
        c["end"] = nxt["start"]
    texts = [s.text for s in segs_en]
    chunks = [_pack(nums, texts, POINT_CHARS) if nums else [] for nums in _assign(segs_en, ch)]
    total = sum(map(len, chunks)) + 1
    done = 0
    for i, groups in enumerate(chunks):
        if str(i) not in st["points"]:
            pts = []
            for g in groups:
                done += 1
                say(f"Özet yazılıyor: {done} / {total}", 0.3 + 0.6 * (done - 1) / total)
                want = "3-4" if len(groups) == 1 else "2-3"
                rows = _ask(_POINTS, f"Bölüm başlığı: {ch[i]['title']}\n{want} ana nokta yaz.\nCümleler:\n" + _numbered(g, texts),
                            lambda o: _parse_points(o, g[0], g[-1]), cfg)
                pts += [{"t": segs_en[n - 1].start, "text": t} for n, t in rows or []]
            limit = max(MIN_POINTS, min(MAX_POINTS, round((ch[i]["end"] - ch[i]["start"]) / SEC_PER_POINT)))
            st["points"][str(i)] = _select(pts, ch[i]["title"], limit, cfg)
            save()
        else:
            done += len(groups)
        if st["retitle"] and st["points"][str(i)] and str(i) not in st["retitled"]:
            ch[i]["title"] = _retitle(st["points"][str(i)], ch[i]["title"], cfg)
            st["retitled"][str(i)] = True
            save()
    if not st["summary"]:
        lines = [f"{c['title']}: " + " ".join(p["text"] for p in st["points"][str(i)]) for i, c in enumerate(ch) if st["points"].get(str(i))]
        if not lines:
            raise RuntimeError("Model geçerli ana nokta vermedi")
        say(f"Özet yazılıyor: {total} / {total}", 0.9)
        st["summary"] = _summarize(lines, cfg)
        save()
    say("Özet hazır", 1.0)
    return {"summary": st["summary"], "chapters": [dict(c, points=st["points"].get(str(i), [])) for i, c in enumerate(ch)]}
