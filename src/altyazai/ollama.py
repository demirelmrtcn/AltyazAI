"""Ollama sunucusu: model kurulu mu, modeli indir. Yalnız standart kütüphane."""
import json
import queue
import socket
import threading
import urllib.error
import urllib.request
from http.client import HTTPException

from .config import Config


def _url(cfg: Config, path: str) -> str:
    return cfg.ollama_url.rstrip("/") + path


def status(cfg: Config, model: str) -> str:
    """"ok" | "no_server" | "no_model"."""
    try:
        with urllib.request.urlopen(_url(cfg, "/api/tags"), timeout=3) as r:
            names = {m.get("name") for m in json.load(r).get("models", [])}
    except (OSError, ValueError, AttributeError, HTTPException):
        return "no_server"
    return "ok" if (model if ":" in model else f"{model}:latest") in names else "no_model"


def _error(model: str, msg: str) -> RuntimeError:
    low = msg.lower()
    if "no space left" in low or "not enough space" in low:
        return RuntimeError(f"Model indirilemedi: diskte yeterli yer yok. Yer açıp yeniden dene. ({msg})")
    if "file does not exist" in low or "not found" in low or "invalid model name" in low:
        return RuntimeError(f"'{model}' adında bir model Ollama kütüphanesinde bulunamadı. ({msg})")
    return RuntimeError(f"Model indirilemedi: {msg}")


_STATUS = (("pulling manifest", "Model bilgisi alınıyor"), ("pulling", "Model indiriliyor"), ("verifying", "İndirme doğrulanıyor"),
           ("writing", "Model kaydediliyor"), ("success", "İndirme tamamlandı"))


def pull(cfg: Config, model: str, on_progress, cancelled) -> None:
    """Modeli indirir. on_progress(durum, oran|None): oran katmanların toplamıdır, geri gitmez.
    cancelled() True olunca bağlantı kapatılır ve sessizce dönülür (Ollama kaldığı yerden devam edebilir)."""
    lost = f"Ollama'ya ulaşılamadı ya da bağlantı koptu ({cfg.ollama_url}). Ollama'yı başlatıp yeniden dene."
    req = urllib.request.Request(_url(cfg, "/api/pull"), json.dumps({"model": model, "stream": True}).encode(),
                                 {"Content-Type": "application/json"})
    lines: queue.Queue = queue.Queue()  # okuma ayrı iş parçacığında: akış dursa da iptal hemen işlesin
    stop = threading.Event()
    sock = []

    def read():
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                sock.append(r.fp.raw._sock)
                if stop.is_set():
                    return
                for line in r:
                    lines.put(line)
            lines.put(None)
        except urllib.error.HTTPError as e:
            lines.put(e.read() or json.dumps({"error": str(e)}).encode())
            lines.put(None)
        except (OSError, ValueError, HTTPException) as e:
            lines.put(e)

    threading.Thread(target=read, daemon=True).start()
    layers: dict[str, tuple[int, int]] = {}
    best = 0.0
    try:
        while not cancelled():
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if isinstance(line, Exception):
                raise RuntimeError(lost) from line
            if line is None:
                raise RuntimeError("Model indirme yarıda kesildi, yeniden dene.")
            try:
                d = json.loads(line)
                if d.get("error"):
                    raise _error(model, str(d["error"]))
                text = str(d.get("status") or "")
                frac = None
                if d.get("digest") and d.get("total"):
                    layers[d["digest"]] = (int(d.get("completed") or 0), int(d["total"]))
                    done, total = map(sum, zip(*layers.values()))
                    frac = best = max(best, min(done / total, 1.0))
            except (ValueError, TypeError, AttributeError):  # bozuk satır
                continue
            if text == "success":
                on_progress("İndirme tamamlandı", 1.0)
                return
            on_progress(next((tr for en, tr in _STATUS if text.startswith(en)), text), frac)
    finally:
        stop.set()
        for s in sock:
            try:
                s.shutdown(socket.SHUT_RDWR)  # sunucu indirmeyi bırakır, okuyan iş parçacığı biter
            except OSError:  # zaten kapalı
                pass
