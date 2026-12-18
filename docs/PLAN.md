# AltyazAI: Plan (taslak, 2026-12-18)

Amaç: İngilizce videoya Türkçe altyazı. Teknik terimler (LLM, RAG, fine-tuning, embedding…) İngilizce kalır. Windows + macOS, ileride public GitHub.

## İki mod
- **İndirme modu:** link → video + `.srt` → `.mkv` (ya da `.mp4`) içinde gömülü Türkçe altyazı kanalı, oynatıcıda açılıp kapatılabilir. Yakma yok (MD kararı, 2026-12-18).
- **Canlı mod:** düğmeye basınca sistem sesini dinler, ekranın altında her zaman üstte duran saydam bir altyazı şeridi gösterir.

## Donanım (Beyin: md-pc, md-mac)
- PC: Ryzen 5 7500F + RTX 4070 12 GB. Whisper turbo (~2 GB) ve 12B'lik Q4 LLM (~8 GB) GPU'ya birlikte sığar, canlı mod burada rahat çalışır.
- Mac: MacBook Pro M4, 16 GB birleşik bellek. Whisper turbo (mlx) + 7-8B Q4 LLM (~5 GB) sığar; 12B üstü sıkışık. Mac'te Ollama henüz kurulu değil.
- Yerel model önerisi: PC'de `gemma3:12b` / `qwen3:14b`, Mac'te `qwen3:8b`. Uygulama belleğe göre seçer, kullanıcı değiştirebilir.

## Seçilen bileşenler (gerekçesiyle)
- Dil ve arayüz: Python 3.11 + PySide6. Tek kütüphane, iki platformda çalışır ve canlı moddaki saydam pencereyi de destekler.
- Video indirme: `yt-dlp`. Videonun kendi İngilizce altyazısı varsa önce onu alır, böylece ses tanıma adımı atlanır (hızlı ve daha doğru).
- Konuşmayı yazıya dökme: Windows'ta (NVIDIA) `faster-whisper` + `large-v3-turbo`, Mac'te (Apple Silicon) `mlx-whisper` + aynı model. MIT lisanslı, kelime zaman damgası verir.
  - İzlenecek alternatifler: Parakeet TDT v3 (çok hızlı, İngilizcede daha doğru; CPU'da sherpa-onnx ile çalışır), Qwen3-ASR. Gerekirse kendi seslerimizle karşılaştırıp geçeriz.
- Çeviri: varsayılan yerel Ollama (`qwen3` ya da `gemma3:12b`, en az Q4). MD zaten Ollama kullanıyor. İsteğe bağlı API sağlayıcısı (Claude), en iyi kalite için.
- Terimleri koruma: `glossary.txt` (İngilizce kalacak terimler) + çeviri promptunda kural. Çeviriden sonra kontrol: kaynakta geçen sözlük terimi çeviride yoksa o satır bir kez daha çevrilir.
- Altyazı ve video: `ffmpeg` ile yalnız gömme (`-c copy`, video yeniden kodlanmaz, saniyeler sürer), dil etiketi `tur`. Satır bölme ve süre ayarı bizde, birkaç satırlık kod.
- Canlı ses yakalama: Windows'ta `pyaudiowpatch` (WASAPI loopback), Mac'te ScreenCaptureKit (`macloop` ya da küçük bir Swift yardımcısı). Sesin parçalanması için Silero VAD.

## Aşamalar
1. İskelet: klasör yapısı, README, MIT lisansı, `pyproject.toml`.
2. İndirme modu, komut satırından: link → altyazı (hazırsa al, yoksa Whisper) → çeviri + sözlük → `.srt` → ffmpeg. 3 gerçek videoyla (ML dersi, podcast, konferans) test.
3. Arayüz: link kutusu, mod seçimi, model/sağlayıcı ayarları, ilerleme çubuğu.
4. Canlı mod (Windows): loopback → VAD → Whisper → cümle cümle çeviri → saydam şerit. Gecikme hedefi 2-4 sn.
5. Canlı mod (Mac): ScreenCaptureKit + izin akışı, Mac'te uçtan uca test.
6. Paketleme ve yayın: PyInstaller ile `.exe` / `.app`, README'de kurulum, GIF'ler, ilk public sürüm.

## Klasör yapısı
- `src/altyazai/`: `download.py`, `transcribe.py`, `translate.py`, `subtitles.py`, `live.py`, `gui.py`
- `glossary.txt`, `tests/`, `docs/`, `README.md`

## Riskler
- En riskli kısım canlı modun Mac tarafı: Python'dan ScreenCaptureKit'e erişim olgun değil.
- Yerel LLM'in Türkçesi API modellerinden zayıf olabilir. Aşama 2'de iki modeli birkaç örnek üzerinde puanlayıp seçeriz.
- yt-dlp kullanımının yasal sorumluluğu README'de kullanıcıya bırakılır.

## Açık sorular
- Yok. Kararlar (2026-12-18): API çevirisi isteğe bağlı (Claude Haiku 5.5 varsayılan API modeli; 1 saatlik video ~0,02 $). Yerel varsayılan PC'de kurulu `gemma4:e4b`. Mac canlı modu v1'de BlackHole sanal ses aygıtıyla; ScreenCaptureKit sonraki adım. Kodlama: Opus orkestratör, Sonnet alt ajanlar.
