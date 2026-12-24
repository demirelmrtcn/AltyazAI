"""Kullanıcı ayarları: platformun yapılandırma klasöründe tek bir JSON dosyası."""
import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

GLOSSARY_PATH = Path(__file__).with_name("glossary.txt")


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "AltyazAI"


def cache_dir() -> Path:
    """Yarım kalan işlerin çalışma klasörleri (kaldığı yerden devam için)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "AltyazAI" / "isler"


def library_dir() -> Path:
    """Video kayıtları (özet, bölümler, çeviri): kullanıcı verisi, önbellek gibi silinmez."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "AltyazAI" / "kutuphane"


def user_glossary_path() -> Path:
    """Kişisel sözlük: satır başına `terim` (İngilizce kalır) ya da `terim = karşılık`; # ile başlayan satır nottur."""
    return config_dir() / "sozluk.txt"


def read_user_glossary() -> str:
    """Dosya yoksa "". Okunamayan dosyada hata verir (boş sanılıp üstüne yazılmasın)."""
    try:
        return user_glossary_path().read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def write_user_glossary(text: str) -> None:
    p = user_glossary_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)  # atomik


@dataclass
class Config:
    provider: str = "ollama"  # "ollama" | "anthropic"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:e4b"
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_api_key: str = field(default="", repr=False)  # boşsa ANTHROPIC_API_KEY ortam değişkeni
    cookies_browser: str = ""  # YouTube bot engeli için: "chrome" | "edge" | "firefox" | "safari" | "brave"
    cookies_file: str = ""  # tarayıcıdan dışa aktarılmış cookies.txt (Netscape biçimi); doluysa cookies_browser yerine
    whisper_model: str = "large-v3-turbo"
    insights: bool = True  # bölümler + özet (3 dakikadan kısa videolarda ve şarkılarda yapılmaz)
    live_save: bool = True  # canlı modun dökümü (yalnız metin) kütüphaneye kaydedilir
    theme: str = "system"  # "light" | "dark" | "system"
    out_dir: str = str(Path.home() / ("Movies" if sys.platform == "darwin" else "Videos") / "AltyazAI")

    def api_key(self) -> str:
        return self.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")

    @classmethod
    def load(cls) -> "Config":
        p = config_dir() / "config.json"
        if not p.exists():
            return cls()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in data.items() if k in known})
        except (ValueError, TypeError, AttributeError):  # bozuk dosya: varsayılana dön
            return cls()

    def save(self) -> None:
        d = config_dir()
        d.mkdir(parents=True, exist_ok=True)
        p = d / "config.json"
        p.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        if os.name == "posix":  # API anahtarı içerebilir
            os.chmod(p, 0o600)
