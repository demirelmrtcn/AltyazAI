<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/altyazai-horizontal-dark.svg">
    <img src="assets/logo/altyazai-horizontal-color.svg" alt="AltyazAI" width="360">
  </picture>
</p>

# AltyazAI

<p align="center"><img src="docs/images/tanitim.gif" alt="AltyazAI tanıtım" width="720"></p>
<p align="center"><a href="docs/tanitim.mp4">Sesli tanıtım videosu (21 sn, mp4)</a></p>

İngilizce videolara Türkçe altyazı. İki modu var:

- **İndirme modu:** Video bağlantısını ver, Türkçe altyazılı `.mkv` dosyası al. Altyazı videoya gömülür; oynatıcıdan açılıp kapatılabilir.
- **Canlı mod:** Ekranda oynayan herhangi bir videoyu dinler, Türkçe altyazıyı ekranın altında şerit olarak gösterir.

Çeviri sırasında yapay zeka terimleri (machine learning, LLM, RAG, fine-tuning, embedding, prompt...) Türkçeleştirilmez, olduğu gibi İngilizce kalır.

![İndirme penceresi](docs/images/gui_indir.png)
![Canlı altyazı şeridi](docs/images/overlay.png)

## Gereksinimler

- Python 3.11+ ve [uv](https://docs.astral.sh/uv/)
- Çeviri için biri: yerel [Ollama](https://ollama.com) ya da Claude API anahtarı
- **Windows:** NVIDIA GPU önerilir; yoksa CPU ile de çalışır (daha yavaş).
- **macOS:** Apple Silicon (M1+) gerekir. Canlı mod için [BlackHole](https://existential.audio/blackhole/) sanal ses aygıtı:
  1. `brew install blackhole-2ch`
  2. Audio MIDI Setup'ta "Multi-Output Device" (Çoklu Çıkış Aygıtı) oluştur; BlackHole ve hoparlörünü işaretle.
  3. Sistem ses çıkışını bu aygıta çevir.

## Kurulum

```
git clone <bu-deponun-adresi>
cd AltyazAI
uv sync
ollama pull gemma4:e4b
```

## Kullanım

```
uv run altyazai gui                      # arayüz (indirme, canlı mod, ayarlar)
uv run altyazai indir "VIDEO_URL"        # Türkçe altyazılı mkv indir
uv run altyazai canli                    # ekrandaki videoya canlı altyazı
```

Windows'ta `uv sync` sonrası arayüz konsol penceresi açmadan `.venv\Scripts\altyazai-gui.exe` ile de açılır; masaüstüne bu dosyanın kısayolunu koyabilirsin. Kısayola simge olarak `src\altyazai\assets\altyazai.ico` verilebilir.

Açılışta boş bir terminal penceresi de beliriyorsa uv, `.venv\Scripts\pythonw.exe` dosyasını konsollu başlatıcıyla oluşturmuştur (`python.exe` ile bayt bayt aynıdır). Python kurulumundaki pencereli başlatıcıyı üstüne kopyala:

```powershell
$home_ = (Select-String .venv\pyvenv.cfg -Pattern '^home = (.*)').Matches.Groups[1].Value
Copy-Item "$home_\Lib\venv\scripts\nt\venvwlauncher.exe" .venv\Scripts\pythonw.exe -Force
```

İndirme modu çıktıyı varsayılan olarak `~/Videos/AltyazAI` (macOS: `~/Movies/AltyazAI`) klasörüne yazar: yalnız tek dosya, Türkçe altyazısı gömülü `<başlık> [<id>].mkv` (altyazı kanalı açılıp kapatılabilir). Ara dosyalar geçici alt klasörde tutulur ve iş bitince silinir.

**Ayarlar** arayüzdeki "Ayarlar" sekmesinden ya da yapılandırma klasöründeki `config.json` dosyasından yapılır (Windows: `%APPDATA%\AltyazAI`, macOS: `~/Library/Application Support/AltyazAI`, Linux: `~/.config/AltyazAI`). Ollama modeli, Whisper modeli, çıktı klasörü ve çeviri sağlayıcı buradan değişir.

### Claude API (isteğe bağlı)

Ollama yerine Claude ile çeviri: Ayarlar'da sağlayıcıyı "Claude API" yap, anahtarı gir ya da `ANTHROPIC_API_KEY` ortam değişkenini kullan. CLI'da `--provider anthropic`. Tahmini maliyet: 1 saatlik video Haiku 5.5 ile yaklaşık 0,02 $.

### Sözlüğü özelleştirme

Çevrilmeyecek terimler `src/altyazai/glossary.txt` içinde, satır başına bir terim. İstediğini ekle ya da çıkar; büyük/küçük harf fark etmez.

### YouTube bot engeli

YouTube bazen "Sign in to confirm you're not a bot" hatası verir. Çözüm, YouTube oturumunun çerezlerini yt-dlp'ye vermek:

- **Firefox / Safari:** Ayarlar'da "Tarayıcı çerezleri" olarak seç (CLI: `--cookies-browser firefox`).
- **Chrome / Edge / Opera (Windows):** Bu tarayıcılar çerezleri yt-dlp'nin açamayacağı şekilde şifreliyor ("Failed to decrypt with DPAPI" hatası). Çerezleri [Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY) eklentisiyle youtube.com açıkken `cookies.txt` olarak dışa aktar, Ayarlar'da "Çerez dosyası" olarak seç (CLI: `--cookies-file cookies.txt`).

Çerezler yalnızca yt-dlp'ye verilir; `cookies.txt` dosyası oturumunu taşır, kimseyle paylaşma ve repoya koyma.

## Klasör yapısı

```
src/altyazai/
  cli.py          komut satırı girişi
  gui.py          PySide6 ana pencere (ana ekran, ayarlar)
  gui_theme.py    açık/koyu tema renkleri, simgeler, yazı tipleri
  gui_widgets.py  sekme düğmesi, ilerleme çubuğu
  config.py       kullanıcı ayarları (JSON)
  pipeline.py     indirme modu: indir -> ses çöz -> çevir -> altyazıyı göm
  transcribe.py   Whisper (Windows/Linux: faster-whisper, macOS: mlx-whisper)
  translate.py    çeviri (Ollama / Claude) ve terim koruma
  subtitles.py    srt/vtt okuma-yazma, satır bölme, mkv'ye gömme
  live.py         canlı mod: ses -> konuşma bölütleme -> çeviri
  capture.py      sistem sesi yakalama (WASAPI / BlackHole)
  overlay.py      ekranın altındaki saydam altyazı şeridi
  glossary.txt    İngilizce kalacak terimler
  assets/         uygulama ikonu, logo, yazı tipleri (OFL)
assets/logo/      logo kaynakları (SVG): işaret, 16 px kesim, yazı, yatay kilit
tests/            pytest testleri
docs/             plan ve görseller
```

## Bilinen sınırlar

- macOS'ta canlı mod henüz test edilmedi.
- Tam ekran çalışan oynatıcılarda altyazı şeridi görünmeyebilir (pencereli/kenarlıksız tam ekran kullan).
- Çeviri kalitesi seçilen modele bağlıdır; küçük yerel modeller ara sıra hata yapabilir.

## Yasal not

Videoları indirmek için [yt-dlp](https://github.com/yt-dlp/yt-dlp) kullanılır. Bir içeriği indirme hakkı ve ilgili sitenin kullanım koşullarına uyum kullanıcının sorumluluğundadır.

## Lisans

MIT

---

## English summary

AltyazAI adds Turkish subtitles to English videos. **Download mode:** paste a link and get an `.mkv` with a toggleable embedded Turkish subtitle track. **Live mode:** captions whatever video is playing on screen via an overlay. Technical AI terms (LLM, RAG, fine-tuning, ...) are deliberately kept in English; the list is editable in `src/altyazai/glossary.txt`. Transcription uses Whisper (faster-whisper on Windows/Linux, mlx-whisper on Apple Silicon); translation uses a local Ollama model (`gemma4:e4b`) or, optionally, the Claude API. Setup: `uv sync`, `ollama pull gemma4:e4b`, then `uv run altyazai gui`. Live mode on macOS needs BlackHole and is untested. Downloading is subject to the source site's terms and your local law.
