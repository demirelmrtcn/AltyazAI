<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/altyazai-horizontal-dark.svg">
    <img src="assets/logo/altyazai-horizontal-color.svg" alt="AltyazAI" width="360">
  </picture>
</p>

# AltyazAI

https://github.com/user-attachments/assets/545702ec-c5e9-4a37-95f6-fac399f48a70

İngilizce videolara Türkçe altyazı. İki modu var:

- **İndirme modu:** Video bağlantısı, oynatma listesi/kanal bağlantısı ya da bilgisayarındaki bir video dosyasını ver, Türkçe altyazılı `.mkv` dosyası al. Altyazı videoya gömülür; oynatıcıdan açılıp kapatılabilir.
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

## İndir (Windows)

Python kurmadan kullanmak için [Releases](../../releases) sayfasından:

1. `AltyazAI.exe` dosyasını indir ve çift tıkla (tek dosya, kurulum yok).
2. NVIDIA ekran kartın varsa ayrıca `AltyazAI-CUDA.zip` dosyasını indir ve exe'nin yanına aç; `AltyazAI.exe` ile aynı yerde bir `cuda` klasörü olmalı. Bu klasör varsa GPU kendiliğinden kullanılır, yoksa CPU ile çalışır.
3. Çeviri için [Ollama](https://ollama.com) ayrıca kurulmalı: `ollama pull gemma4:e4b`
4. İlk çalıştırmada Whisper modeli indirilir; birkaç dakika sürebilir.

## Kurulum (kaynaktan)

```
git clone https://github.com/demirelmrtcn/AltyazAI
cd AltyazAI
uv sync
ollama pull gemma4:e4b
```

## Kullanım

```
uv run altyazai gui                      # arayüz (indirme, canlı mod, ayarlar)
uv run altyazai indir "VIDEO_URL"        # Türkçe altyazılı mkv indir
uv run altyazai indir "LISTE_URL" C:\Videolar\ders.mp4   # liste ve dosya karışık, sırayla işlenir
uv run altyazai canli                    # ekrandaki videoya canlı altyazı
```

Windows'ta `uv sync` sonrası arayüz konsol penceresi açmadan `.venv\Scripts\altyazai-gui.exe` ile de açılır; masaüstüne bu dosyanın kısayolunu koyabilirsin. Kısayola simge olarak `src\altyazai\assets\altyazai.ico` verilebilir.

Açılışta boş bir terminal penceresi de beliriyorsa uv, `.venv\Scripts\pythonw.exe` dosyasını konsollu başlatıcıyla oluşturmuştur (`python.exe` ile bayt bayt aynıdır). Python kurulumundaki pencereli başlatıcıyı üstüne kopyala:

```powershell
$home_ = (Select-String .venv\pyvenv.cfg -Pattern '^home = (.*)').Matches.Groups[1].Value
Copy-Item "$home_\Lib\venv\scripts\nt\venvwlauncher.exe" .venv\Scripts\pythonw.exe -Force
```

İndirme modu çıktıyı varsayılan olarak `~/Videos/AltyazAI` (macOS: `~/Movies/AltyazAI`) klasörüne yazar: yalnız tek dosya, Türkçe altyazısı gömülü mkv (altyazı kanalı açılıp kapatılabilir). Bağlantıdan gelen videolar `<başlık> [<id>].mkv` adıyla kaydedilir.

### Yerel dosya, liste ve kuyruk

- **Yerel dosya:** Kaynak dosyaya dokunulmaz (değişmez, taşınmaz, kopyalanmaz). Çıktı `<ad>.mkv` olarak çıktı klasörüne yazılır; o ad doluysa (kaynak dosya çıktı klasöründeyse de) `<ad> (Türkçe).mkv`, sonra `<ad> (Türkçe 2).mkv` gibi boş bir ad seçilir, hiçbir dosyanın üstüne yazılmaz. (Bağlantıdan gelen videoda aynı adlı çıktı varsa üstüne yazılır.) Kaynağın kendi altyazıları korunur; Türkçe altyazı ilk ve varsayılan kanal olur. Video ve ses yeniden kodlanmaz.
- **Oynatma listesi / kanal:** Bağlantıdaki videolar sırayla işlenir (özel ve silinmiş olanlar atlanır). `watch?v=...&list=...` bağlantısı yalnız o tek videodur.
- **Kuyruk:** CLI'da birden çok kaynak verilebilir. Biri hata verirse diğerleri sürer; sonda kaç başarılı/başarısız olduğu yazılır, hata varsa çıkış kodu 1 olur.
- **Arayüz:** Video ve ses dosyalarını pencereye sürükleyip bırakabilirsin; sürüklerken pencere bırakma ekranına dönüşür.
- **Müzik videoları:** Konuşma algılanmayan videolarda şarkı sözleri ayrıca aranır. Sözler yoğun müzik altında yanlış duyulabilir.
- **Ön kontrol:** İş başlamadan çeviri sağlayıcısı denetlenir (Ollama çalışıyor mu, model kurulu mu; Claude için anahtar var mı) ve eksikse ne yapılacağı söylenir.

### Kaldığı yerden devam

Her iş, ara dosyalarını kalıcı bir çalışma klasöründe tutar: indirilen video, Whisper çıktısı ve çevrilen satırlar (grup grup). Bir hata ya da kapanmadan sonra aynı kaynağı yeniden çalıştırınca biten adımlar atlanır; çeviri kaldığı gruptan sürer, yarım indirme devam eder. Bir ayarı değiştirirsen (Whisper modeli, çeviri modeli) yalnız ilgili adım yenilenir. İş başarıyla bitince çalışma klasörü silinir; hata olursa kalır. 7 günden eski çalışma klasörleri bir sonraki çalıştırmada temizlenir.

Çalışma klasörü: Windows `%LOCALAPPDATA%\AltyazAI\isler`, macOS `~/Library/Caches/AltyazAI/isler`, Linux `~/.cache/AltyazAI/isler`. Çıktı mkv önce çalışma klasöründe hazırlanır, bitince çıktı klasörüne taşınır; çıktı klasöründe yalnız sonuç mkv bulunur. Yalnız çalışma klasörü ile çıktı klasörü farklı disklerdeyse kopyalama sürerken kısa süre bir `.altyazai-*.part` dosyası görünür; program tam o sırada kapanırsa bu dosya bir sonraki çalıştırmada silinir.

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
  gui_widgets.py  sekme düğmesi, ilerleme çubuğu, kuyruk listesi
  config.py       kullanıcı ayarları (JSON), çalışma klasörünün yeri
  pipeline.py     indirme modu: kaynak çözme (dosya/liste), ön kontrol, indir -> ses çöz -> çevir -> göm, devam kaydı
  transcribe.py   Whisper (Windows/Linux: faster-whisper, macOS: mlx-whisper)
  translate.py    çeviri (Ollama / Claude) ve terim koruma
  subtitles.py    srt/vtt okuma-yazma, satır bölme, mkv'ye gömme
  live.py         canlı mod: ses -> konuşma bölütleme -> çeviri
  capture.py      sistem sesi yakalama (WASAPI / BlackHole)
  overlay.py      ekranın altındaki saydam altyazı şeridi
  check.py        exe öz denetimi (AltyazAI.exe --check)
  glossary.txt    İngilizce kalacak terimler
  assets/         uygulama ikonu, logo, yazı tipleri (OFL)
assets/logo/      logo kaynakları (SVG): işaret, 16 px kesim, yazı, yatay kilit
packaging/        Windows exe ve CUDA zip derleme betikleri (PyInstaller)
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

AltyazAI adds Turkish subtitles to English videos. **Download mode:** paste a video link, a playlist/channel link or a local video file (drag and drop in the GUI, several sources at once on the CLI) and get an `.mkv` with a toggleable embedded Turkish subtitle track; the source file is never modified, for local files an existing output is never overwritten (`name (Türkçe).mkv` is used instead; link downloads reuse the same `title [id].mkv` name), and the source's own subtitle tracks are kept. Interrupted jobs resume from a per-job working folder (download, transcription and translation groups are saved), which is deleted on success and after 7 days of inactivity. **Live mode:** captions whatever video is playing on screen via an overlay. Technical AI terms (LLM, RAG, fine-tuning, ...) are deliberately kept in English; the list is editable in `src/altyazai/glossary.txt`. Transcription uses Whisper (faster-whisper on Windows/Linux, mlx-whisper on Apple Silicon); translation uses a local Ollama model (`gemma4:e4b`) or, optionally, the Claude API. Setup: `uv sync`, `ollama pull gemma4:e4b`, then `uv run altyazai gui`. Live mode on macOS needs BlackHole and is untested. Downloading is subject to the source site's terms and your local law.
