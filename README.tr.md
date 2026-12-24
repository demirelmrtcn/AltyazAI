<div align="center">

<a href="README.md">English</a> · <b>Türkçe</b>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/altyazai-horizontal-dark.svg">
  <img src="assets/logo/altyazai-horizontal-color.svg" alt="AltyazAI" width="380">
</picture>

<h3>İngilizce videolara Türkçe altyazı</h3>

Dosyayı bırak ya da bağlantıyı yapıştır, aynı videoyu Türkçe altyazılı olarak al.<br>Kendi bilgisayarında çalışır, teknik terimler İngilizce kalır.

<a href="https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI.exe"><img src="https://img.shields.io/badge/WINDOWS%20%C4%B0%C3%87%C4%B0N%20%C4%B0ND%C4%B0R-293%20MB-0d9488?style=for-the-badge" alt="WINDOWS İÇİN İNDİR"></a> <a href="https://github.com/demirelmrtcn/AltyazAI/releases/latest"><img src="https://img.shields.io/github/v/release/demirelmrtcn/AltyazAI?style=for-the-badge&color=15181c&label=release" alt="Release"></a> <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-15181c?style=for-the-badge" alt="MIT"></a>

<a href="https://cdn.jsdelivr.net/gh/demirelmrtcn/AltyazAI@v0.2.2/docs/video/altyazai-tr.mp4"><img src="docs/images/demo-tr.webp" alt="Bir ders videosu AltyazAI'a bırakılıyor ve Türkçe altyazılı olarak geri geliyor" width="860"></a>

<sub>▶ Sesli video için önizlemeye tıkla</sub>

<a href="#başla">Başla</a> · <a href="#neler-yapar">Neler yapar</a> · <a href="#nasıl-çalışır">Nasıl çalışır</a> · <a href="#rehberler">Rehberler</a> · <a href="#sorun-giderme">Sorun giderme</a> · <a href="#sınırlar">Sınırlar</a>

</div>

| Videodaki cümle | Okuduğun altyazı |
|---|---|
| Backpropagation is just the chain rule. | **Backpropagation** aslında sadece **chain rule**. |

## Başla

Sana uyan kurulumu seç.

<details open>
<summary><b>🪟 Windows, Python gerekmez</b></summary>

1. [`AltyazAI.exe`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI.exe) dosyasını indir ve çift tıkla. Tek dosyadır, kurulumu yoktur.
2. Çeviri için [Ollama](https://ollama.com) kur. Uygulama modeli (gemma4:e4b, yaklaşık 9,5 GB) indirmeyi önerir: "İndir"e bas.
3. NVIDIA ekran kartın varsa [`AltyazAI-CUDA.zip`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI-CUDA.zip) dosyasını da indir (541 MB) ve exe'nin yanına aç; `AltyazAI.exe` ile aynı yerde bir `cuda` klasörü olmalı. GPU kendiliğinden kullanılır. Bu klasör yoksa uygulama CPU ile, daha yavaş çalışır.

İlk çalıştırmada Whisper modeli indirilir; birkaç dakika sürebilir.

</details>

<details>
<summary><b>🍎 macOS, Python gerekmez</b></summary>

Apple Silicon (M1 ve üstü) ve macOS 13+ gerekir.

1. [`AltyazAI-macOS.zip`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI-macOS.zip) dosyasını indir (291 MB), aç ve `AltyazAI.app`'i Uygulamalar klasörüne sürükle.
2. Uygulama Apple onaylı (notarized) olmadığı için ilk açılış engellenir. Bir kez açmayı dene, sonra Sistem Ayarları → Gizlilik ve Güvenlik'te **Yine de Aç**'a tıkla.
3. Çeviri için [Ollama](https://ollama.com) kur. Uygulama modeli (gemma4:e4b, yaklaşık 9,5 GB) indirmeyi önerir: "İndir"e bas.

Ses çözümü MLX ile Apple GPU'sunda çalışır. İlk çalıştırmada Whisper modeli indirilir; birkaç dakika sürebilir.

Canlı mod için ayrıca [BlackHole](https://existential.audio/blackhole/) sanal ses aygıtı gerekir:

1. `brew install blackhole-2ch`, ardından BlackHole'un görünmesi için Mac'i yeniden başlat (ya da `sudo killall coreaudiod` çalıştır).
2. Audio MIDI Setup'ta (Ses MIDI Ayarları) bir Multi-Output Device (Çoklu Çıkış Aygıtı) oluştur; hoparlörünü ve BlackHole'u işaretle.
3. Sistemin ses çıkışını bu aygıta çevir. Canlı mod ilk açıldığında mikrofon iznini ver: macOS BlackHole'u bir giriş aygıtı sayar.

</details>

<details>
<summary><b>🐍 Kaynaktan (Windows, macOS, Linux)</b></summary>

Python 3.11+, [uv](https://docs.astral.sh/uv/) ve [Ollama](https://ollama.com) (ya da Claude API anahtarı) gerekir.

```bash
git clone https://github.com/demirelmrtcn/AltyazAI
cd AltyazAI
uv sync
ollama pull gemma4:e4b
uv run altyazai gui
```

Windows'ta `.venv\Scripts\altyazai-gui.exe` uygulamayı konsol penceresi olmadan açar; masaüstüne bunun kısayolunu koyabilirsin.

</details>

## Neler yapar

<table>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/drop-dark.png"><img src="docs/images/drop-light.png" alt="Bırakma ekranı: giriş kartı video ekranına dönüşür" width="400"></picture></td>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/queue-dark.png"><img src="docs/images/queue-light.png" alt="Kuyrukta üç video" width="400"></picture></td>
</tr>
<tr>
<td valign="top"><b>Dosyayı bırak ya da bağlantıyı yapıştır</b><br>Yerel video, tek bağlantı, oynatma listesi ve kanal kabul eder. Asıl dosyan hiç değişmez.</td>
<td valign="top"><b>Birden çok videoyu sıraya koy</b><br>Sırayla işlenirler. Biri hata verirse diğerleri sürer.</td>
</tr>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/summary-dark.png"><img src="docs/images/summary-light.png" alt="Özet ekranı: bölüm zaman çizgisi, bölüm listesi ve seçili bölümün ana noktaları" width="400"></picture></td>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/library-dark.png"><img src="docs/images/library-light.png" alt="Videolarım: işlenen her video ve bölüm şeridi" width="400"></picture></td>
</tr>
<tr>
<td valign="top"><b>Bölümler ve özet al</b><br>Uzun videolara bölümler, kısa bir özet ve her bölümün ana noktaları çıkarılır. Okumak için zaman çizgisinden ya da listeden bir bölüm seç.</td>
<td valign="top"><b>Videolarını yeniden bul</b><br>"Videolarım", işlediğin her videoyu listeler. Özetini aç, videoyu izle ya da kaydı sil.</td>
</tr>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/live-dark.png"><img src="docs/images/live-light.png" alt="Canlı mod" width="400"></picture></td>
<td width="50%" align="center"><img src="docs/images/overlay.png" alt="Canlı altyazı şeridi" width="400"></td>
</tr>
<tr>
<td valign="top"><b>O an oynayan videoya altyazı</b><br>Canlı mod bilgisayarın sesini dinler ve video oynarken çevirir.</td>
<td valign="top"><b>Ekranın altından oku</b><br>Canlı çeviri, pencerelerin üstünde bir şeritte görünür.</td>
</tr>
</table>

- **Tek temiz dosya.** Türkçe altyazısı açılıp kapatılabilen tek bir `.mkv` alırsın. Video ve ses yeniden kodlanmaz. Bölümler aynı dosyanın içine yazılır, özet uygulamanın kendi kütüphanesinde durur: videonun yanına başka dosya konmaz.
- **Uygulamada izle.** Yanında tıklanabilir altyazı listesi, istersen altında İngilizcesi. Özetteki ve yanıtlardaki dakikalar videoyu o andan açar.
- **Altyazıyı düzelt.** Yanlış satırı izlerken düzelt, "Videoya yaz" de; video yeniden kodlanmaz.
- **Canlı altyazıyı sakla.** Canlı modu durdurunca konuşulanların yazısı "Videolarım"a eklenir; özetini çıkarabilir, soru sorabilirsin. Ses hiç kaydedilmez.
- **Tüm videolarında ara.** "Videolarım"da bir sözcük yaz, söylendiği dakikayı bul; ya da tek soruyu bütün videolarına birden sor.
- **Videoya soru sor.** Özetin altındaki kutuya sorunu yaz. Dayandığı dakikalarla birlikte kısa bir Türkçe yanıt alırsın; dakikaya tıklayınca video o andan oynar.
- **Kaldığı yerden sürer.** İş yarıda kesilirse aynı kaynağı yeniden çalıştır; biten son adımdan devam eder.
- **Şarkılar.** Konuşma bulunamazsa uygulama şarkı sözlerini ayrıca arar.

## Nasıl çalışır

```mermaid
flowchart LR
  A["Bağlantı ya da dosya"] --> B["Whisper<br/>sesi yazıya döker"]
  B --> C["Ollama ya da Claude<br/>çevirir"]
  G[("glossary.txt")] -. İngilizce kalan terimler .-> C
  C --> I["Bölümler ve<br/>özet"]
  I --> D["Türkçe altyazılı ve<br/>bölümlü .mkv"]
```

Ollama ile hem ses çözme hem çeviri kendi bilgisayarında yapılır. Claude API isteğe bağlıdır; onu seçersen altyazı metni ile bölüm, özet ve sorular için kullanılan metin Anthropic'e gönderilir.

## Rehberler

<details>
<summary><b>⌨️ Komut satırı</b></summary>

```bash
uv run altyazai gui                             # arayüzü aç
uv run altyazai indir "VIDEO_URL"               # tek video
uv run altyazai indir "LISTE_URL" ./ders.mp4    # bağlantı ve dosya karışık
uv run altyazai canli                           # canlı altyazı
```

| `indir` seçeneği | Ne yapar |
|---|---|
| `--out KLASÖR` | Çıktı klasörü |
| `--provider ollama` ya da `anthropic` | Çeviriyi kim yapar |
| `--model AD` | Çeviri modeli |
| `--cookies-browser firefox` | YouTube çerezlerini tarayıcıdan okur |
| `--cookies-file cookies.txt` | Dışa aktarılmış çerez dosyasını kullanır |
| `--ozetsiz` | Bölüm ve özet çıkarmaz |

Bir kaynak hata verirse diğerleri yine işlenir ve çıkış kodu 1 olur.

</details>

<details>
<summary><b>🗂️ Bölümler, özet ve "Videolarım"</b></summary>

- **Videodaki bölümler.** `.mkv` dosyasının içine yazılır; VLC ve mpv bunları bölüm menüsünde gösterir. Videonun kendi bölümleri varsa (örneğin bölümlü bir YouTube videosu) onlar kullanılır ve başlıkları Türkçeye çevrilir. Yerel dosyanın içindeki bölümler yeni videoda olduğu gibi kalır; çevrilmiş başlıklar uygulamada görünür.
- **Atlananlar.** 3 dakikadan kısa videolara ve şarkılara bölüm ya da özet çıkarılmaz.
- **Özet başarısız olursa.** Video altyazısıyla yine teslim edilir. "Videolarım"ı aç ve özeti yeniden denemek için "Yeniden dene"ye bas.
- **Kapatmak.** Ayarlar'da "Bölüm ve özet çıkar"ı "Kapalı" yap ya da komut satırında `--ozetsiz` ekle. Böyle atlanan videoda "Videolarım"da "Özet çıkar" düğmesi çıkar.
- **Soru sormak.** Her soru ayrı yanıtlanır, model önceki soruları görmez. Soruların ve yanıtların, programı kapatana kadar her videoda listelenir. Altyazı kuyruğu, özet ya da canlı mod çalışırken soru sorulamaz. Yaklaşık 40 dakikadan uzun videolarda Ollama'ya bir model daha gerekir (embeddinggemma); uygulama bunu soru kutusunun altında önerir. Claude API'de gerekmez.
- **Kayıtlar nerede.** Her video için küçük bir JSON kaydı tutulur (özet, bölümler, çevrilen satırlar). "Kaydı sil" yalnız o kaydı siler, videoyu hiç silmez.

| Sistem | Kütüphane klasörü |
|---|---|
| Windows | `%LOCALAPPDATA%\AltyazAI\kutuphane` |
| macOS | `~/Library/Application Support/AltyazAI/kutuphane` |
| Linux | `$XDG_DATA_HOME/AltyazAI/kutuphane` (varsayılan `~/.local/share/AltyazAI/kutuphane`) |

</details>

<details>
<summary><b>🔎 Canlı kayıtlar ve tüm videolarda arama</b></summary>

- **Ne saklanır.** Yalnız yazı ve zamanları, kendi bilgisayarında. Hiçbir şey kalmasın istersen canlı modun altındaki "Kaydetme"yi seç. 30 saniyeden kısa oturum saklanmaz.
- **Canlı moddan sonra.** Bölümler ve özet için "Özetle"ye, yazıyı okumak için "Kaydı aç"a bas. Uygulama beklenmedik biçimde kapanırsa yazı sonraki açılışta kurtarılır.
- **Aramak.** "Videolarım"ın üstündeki kutuya yaz. Aksan ve büyük/küçük harf fark etmez; Türkçe ve İngilizce satırların ikisinde de aranır. Sonuca tıklayınca video o andan oynar.
- **Bütün videolara sormak.** Soruyu yazıp "Sor"a bas ya da sonuna "?" koyup Enter'a bas. Yanıt, dayandığı videoları ve dakikaları gösterir. Yerel model ayrıntıları karıştırabilir; önemli bir bilgiyi kaynağından kontrol et. `embeddinggemma` kuruluysa başka sözcüklerle anlatılan yerleri de bulur.

</details>

<details>
<summary><b>▶️ İzleme ve düzeltme</b></summary>

- **Açmak.** "Videolarım"da ya da özette "İzle"ye bas.
- **Altyazı.** Türkçe, iki dil ya da kapalı. Listeden bir satıra tıklayınca video oraya gider.
- **Düzeltmek.** "Düzelt"e bas, Türkçeyi değiştir, kaydet. Düzeltme hemen kayda geçer; "Videoya yaz" deyince `.mkv` içindeki altyazı da yenilenir. Aynı video yeniden işlenirse düzeltmelerin korunur.
- **Kısayollar.** Boşluk oynat/durdur, ←/→ 5 sn, ↑/↓ ses, F tam ekran, E düzelt, Esc geri.
- **Görüntü gelmiyorsa.** AV1 videolar yalnız ekran kartı destekliyorsa oynar. Uygulama bunu söyler; "Sistem oynatıcısında aç"ı kullan. Yeni indirmelerde, varsa AV1 dışındaki biçim seçilir.

</details>

<details>
<summary><b>📁 Dosyalar nereye yazılır</b></summary>

- **Klasör:** Varsayılan `~/Videos/AltyazAI`, macOS'ta `~/Movies/AltyazAI`.
- **Bağlantıdan:** `<başlık> [<id>].mkv` adıyla kaydedilir. Aynı bağlantı yeniden çalıştırılırsa bu dosyanın üstüne yazılır.
- **Yerel dosyadan:** `<ad>.mkv` adıyla kaydedilir. O ad doluysa `<ad> (Türkçe).mkv` kullanılır, hiçbir dosyanın üstüne yazılmaz.
- **Videonun kendi altyazıları:** Korunur. Türkçe, ilk ve varsayılan altyazı olur.
- **Liste ve kanal:** Özel ve silinmiş videolar atlanır. `watch?v=...&list=...` bağlantısı yalnız o tek videodur.

</details>

<details>
<summary><b>⏯️ Yarım kalan işe devam</b></summary>

Her iş; indirilen videoyu, ses dökümünü ve çevrilen satırları bir çalışma klasöründe tutar. Hata ya da kapanmadan sonra aynı kaynağı yeniden çalıştır: biten adımlar atlanır, çeviri kaldığı gruptan sürer. Whisper ya da çeviri modelini değiştirirsen yalnız ilgili adım yenilenir.

Klasör iş başarıyla bitince silinir; 7 günden eski kalıntılar bir sonraki çalıştırmada temizlenir.

| Sistem | Çalışma klasörü |
|---|---|
| Windows | `%LOCALAPPDATA%\AltyazAI\isler` |
| macOS | `~/Library/Caches/AltyazAI/isler` |
| Linux | `~/.cache/AltyazAI/isler` |

Çalışma ve çıktı klasörleri farklı disklerdeyse sonuç kopyalanırken kısa süre bir `.altyazai-*.part` dosyası görünür.

</details>

<details>
<summary><b>📖 Hangi terimler İngilizce kalsın</b></summary>

Uygulamada Ayarlar'ı aç, "Sözlüğü düzenle"ye bas. Her satıra bir kayıt yaz; büyük/küçük harf fark etmez:

- `C#` İngilizce kalır.
- `workshop = atölye` hep öyle çevrilir.
- `#` ile başlayan satır nottur.

Senin kayıtların hazır listeden (`src/altyazai/glossary.txt`) önce gelir ve bundan sonra işlenen videolarda geçerli olur. Uygulama uzun videolarda sık geçen terimleri de kendisi bulur ve baştan sona İngilizce bırakır.

</details>

<details>
<summary><b>☁️ Claude API ile çeviri</b></summary>

Ayarlar'da sağlayıcıyı "Claude API" yap ve anahtarını gir ya da `ANTHROPIC_API_KEY` ortam değişkenini kullan. Komut satırında `--provider anthropic` ekle. Bölümleri ve özeti de Claude yazar; bu metin de Anthropic'e gider. 1 saatlik video Haiku 5.5 ile yaklaşık 0,02 $ tutar (tahmin).

</details>

<details>
<summary><b>⚙️ Ayar dosyası</b></summary>

Ollama modeli, Whisper modeli, çıktı klasörü, çeviri sağlayıcısı ve "Bölüm ve özet çıkar" anahtarı Ayarlar sayfasından değişir. Ayarlar `config.json` dosyasında durur:

| Sistem | Klasör |
|---|---|
| Windows | `%APPDATA%\AltyazAI` |
| macOS | `~/Library/Application Support/AltyazAI` |
| Linux | `~/.config/AltyazAI` |

</details>

## Sorun giderme

<details>
<summary><b>YouTube “Sign in to confirm you're not a bot” diyor</b></summary>

Uygulamaya YouTube oturumunun çerezlerini ver:

- **Firefox, Safari:** Ayarlar'da "Tarayıcı çerezleri" altında tarayıcını seç ya da `--cookies-browser firefox` kullan.
- **Windows'ta Chrome, Edge, Opera:** Çerezlerini şifreledikleri için "Failed to decrypt with DPAPI" hatası çıkar. youtube.com açıkken [Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY) eklentisiyle dışa aktar, sonra "Çerez dosyası" olarak seç ya da `--cookies-file cookies.txt` kullan.

Çerezler yalnızca yt-dlp'ye verilir. `cookies.txt` oturumunu taşır; kimseyle paylaşma, repoya koyma.

</details>

<details>
<summary><b>Uygulama Ollama'nın ya da modelin eksik olduğunu söylüyor</b></summary>

Uygulama işe başlamadan çeviriyi denetler. Ollama'nın çalıştığından emin ol. Model eksikse ana ekranda "İndir"e bas ya da `ollama pull gemma4:e4b` komutunu çalıştır.

</details>

<details>
<summary><b>Uygulamayla birlikte boş bir terminal açılıyor (Windows, kaynaktan)</b></summary>

uv, `pythonw.exe` dosyasını konsollu başlatıcıyla oluşturmuştur. Python kurulumundaki pencereli başlatıcıyı üstüne kopyala:

```powershell
$home_ = (Select-String .venv\pyvenv.cfg -Pattern '^home = (.*)').Matches.Groups[1].Value
Copy-Item "$home_\Lib\venv\scripts\nt\venvwlauncher.exe" .venv\Scripts\pythonw.exe -Force
```

</details>

<details>
<summary><b>Canlı şerit tam ekran videonun üstünde görünmüyor</b></summary>

Bazı oynatıcılar tam ekranda diğer pencereleri gizler. Pencereli ya da kenarlıksız tam ekran kullan.

</details>

## Sınırlar

- Çeviri kalitesi modele bağlıdır. Küçük yerel modeller ara sıra hata yapar.
- Özetleri, bölüm başlıklarını ve soru yanıtlarını küçük bir yerel model yazar; hata içerebilir. Önemli bir bilgiyi videodan kontrol et.
- Şarkı sözleri yoğun müzik altında yanlış duyulabilir.

## Klasör yapısı

<details>
<summary><b>Klasörleri göster</b></summary>

```
src/altyazai/
  cli.py          komut satırı girişi
  gui.py          PySide6 ana pencere (ana ekran, ayarlar, kuyruk, sürükle-bırak, özeti yeniden deneme, soru)
  gui_setup.py    model indirme kartı ve sözlük sayfası
  gui_summary.py  özet ve "Videolarım" ekranları (bölüm zaman çizgisi, liste, kayıtlar)
  gui_player.py   uygulama içi oynatıcı (çift altyazı, satır listesi, düzeltme)
  gui_theme.py    açık/koyu tema renkleri, simgeler, yazı tipleri
  gui_widgets.py  sekme düğmesi, ilerleme çubuğu, kuyruk listesi, bırakma ekranı
  config.py       kullanıcı ayarları (JSON), çalışma klasörünün yeri
  pipeline.py     kaynak çözme -> ön kontrol -> indirme -> ses çözme -> çeviri -> bölüm ve özet -> gömme, devam kaydı, özeti yeniden deneme
  insights.py     döküm metninden bölümler, özet ve ana noktalar
  ask.py          videoya soru: dökümden yanıt ve dayandığı cümleler
  search.py       bütün kayıtlarda arama ve soru
  edits.py        elle altyazı düzeltme: kayda, istenince videoya yazar
  library.py      her video için bir JSON kaydı (özet, bölümler, satırlar)
  transcribe.py   Whisper (Windows/Linux: faster-whisper, macOS: mlx-whisper), şarkı geçişi
  translate.py    çeviri (Ollama / Claude) ve terim koruma
  terms.py        videoda sık geçen terimler, baştan sona aynı kalır
  ollama.py       model denetimi ve indirme
  subtitles.py    srt/vtt okuma-yazma, satır bölme, mkv'ye gömme
  live.py         canlı mod: ses -> konuşma bölütleme -> çeviri
  capture.py      sistem sesi yakalama (WASAPI / BlackHole)
  overlay.py      ekranın altındaki saydam altyazı şeridi
  check.py        exe öz denetimi (AltyazAI.exe --check)
  glossary.txt    İngilizce kalacak terimler
  assets/         uygulama ikonu, logo, yazı tipleri (OFL)
assets/logo/      logo kaynakları (SVG)
packaging/        Windows exe, CUDA zip ve macOS uygulaması derleme betikleri (PyInstaller)
tests/            pytest testleri
docs/             plan, images/ (README görselleri), video/ (tanıtım videoları)
README.md         İngilizce, README.tr.md Türkçe
```

</details>

## Yasal not

Videolar [yt-dlp](https://github.com/yt-dlp/yt-dlp) ile indirilir. Bir videoyu indirme hakkı ve sitenin kullanım koşullarına uymak senin sorumluluğundadır.

[MIT lisansı](LICENSE) ile yayınlanır.
