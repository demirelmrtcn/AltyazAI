<div align="center">

<b>English</b> · <a href="README.tr.md">Türkçe</a>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/altyazai-horizontal-dark.svg">
  <img src="assets/logo/altyazai-horizontal-color.svg" alt="AltyazAI" width="380">
</picture>

<h3>Turkish subtitles for English videos</h3>

Drop in a file or paste a link and get the same video back with a Turkish subtitle track.<br>It runs on your own computer, and technical terms stay in English.

<a href="https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI.exe"><img src="https://img.shields.io/badge/Download%20for%20Windows-293%20MB-0d9488?style=for-the-badge" alt="Download for Windows"></a> <a href="https://github.com/demirelmrtcn/AltyazAI/releases/latest"><img src="https://img.shields.io/github/v/release/demirelmrtcn/AltyazAI?style=for-the-badge&color=15181c&label=release" alt="Release"></a> <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-15181c?style=for-the-badge" alt="MIT"></a>

<a href="https://cdn.jsdelivr.net/gh/demirelmrtcn/AltyazAI@v0.2.2/docs/video/altyazai-en.mp4"><img src="docs/images/demo-en.webp" alt="A lecture video is dropped on AltyazAI and comes back with Turkish subtitles" width="860"></a>

<sub>▶ Click the preview to open the video with sound</sub>

<a href="#get-started">Get started</a> · <a href="#what-it-does">What it does</a> · <a href="#how-it-works">How it works</a> · <a href="#guides">Guides</a> · <a href="#troubleshooting">Troubleshooting</a> · <a href="#limits">Limits</a>

</div>

| Original line | What you read |
|---|---|
| Backpropagation is just the chain rule. | **Backpropagation** aslında sadece **chain rule**. |

## Get started

Pick your setup.

<details open>
<summary><b>🪟 Windows, no Python needed</b></summary>

1. Download [`AltyazAI.exe`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI.exe) and double-click it. It is a single file with nothing to install.
2. Install [Ollama](https://ollama.com) for the translation. The app then offers to download the model (gemma4:e4b, about 9.5 GB): press "İndir".
3. Have an NVIDIA card? Also download [`AltyazAI-CUDA.zip`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI-CUDA.zip) (541 MB) and unzip it next to the exe, so that a `cuda` folder sits beside `AltyazAI.exe`. The GPU is then used automatically. Without it, the app runs on the CPU, more slowly.

The first run downloads the Whisper model, which can take a few minutes.

</details>

<details>
<summary><b>🍎 macOS, no Python needed</b></summary>

You need Apple Silicon (M1 or newer) and macOS 13+.

1. Download [`AltyazAI-macOS.zip`](https://github.com/demirelmrtcn/AltyazAI/releases/latest/download/AltyazAI-macOS.zip) (291 MB), open it and drag `AltyazAI.app` into Applications.
2. The app is not notarized by Apple, so the first launch is blocked. Open it once, then go to System Settings → Privacy & Security and click **Open Anyway**.
3. Install [Ollama](https://ollama.com) for the translation. The app then offers to download the model (gemma4:e4b, about 9.5 GB): press "İndir".

Transcription runs on the Apple GPU through MLX. The first run downloads the Whisper model, which can take a few minutes.

Live mode also needs the [BlackHole](https://existential.audio/blackhole/) virtual audio device:

1. `brew install blackhole-2ch`, then restart the Mac (or run `sudo killall coreaudiod`) so that BlackHole shows up.
2. In Audio MIDI Setup, create a Multi-Output Device and tick both your speakers and BlackHole.
3. Set that device as the system sound output. The first time live mode starts, allow microphone access: macOS treats BlackHole as an input.

</details>

<details>
<summary><b>🐍 From source (Windows, macOS, Linux)</b></summary>

You need Python 3.11+, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com) (or a Claude API key).

```bash
git clone https://github.com/demirelmrtcn/AltyazAI
cd AltyazAI
uv sync
ollama pull gemma4:e4b
uv run altyazai gui
```

On Windows, `.venv\Scripts\altyazai-gui.exe` opens the app without a console window, so you can point a desktop shortcut at it.

</details>

## What it does

<table>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/drop-dark.png"><img src="docs/images/drop-light.png" alt="The drop screen: the input card turns into a video screen" width="400"></picture></td>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/queue-dark.png"><img src="docs/images/queue-light.png" alt="Three videos in the queue" width="400"></picture></td>
</tr>
<tr>
<td valign="top"><b>Drop files or paste a link</b><br>Takes local videos, single links, playlists and channels. Your original file is never changed.</td>
<td valign="top"><b>Queue several videos</b><br>They run one after another. If one fails, the rest continue.</td>
</tr>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/summary-dark.png"><img src="docs/images/summary-light.png" alt="The summary screen: a chapter timeline, a chapter list and the key points of the chosen chapter" width="400"></picture></td>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/library-dark.png"><img src="docs/images/library-light.png" alt="My videos: every processed video with its chapter strip" width="400"></picture></td>
</tr>
<tr>
<td valign="top"><b>Get chapters and a summary</b><br>Long videos get chapters, a short summary and the key points of each chapter. Click a chapter on the timeline or in the list to read it.</td>
<td valign="top"><b>Find your videos again</b><br>"Videolarım" lists every video you processed. Open its summary, watch the video, or delete the record.</td>
</tr>
<tr>
<td width="50%" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/live-dark.png"><img src="docs/images/live-light.png" alt="Live mode" width="400"></picture></td>
<td width="50%" align="center"><img src="docs/images/overlay.png" alt="Live subtitle strip" width="400"></td>
</tr>
<tr>
<td valign="top"><b>Subtitle whatever is playing</b><br>Live mode listens to the sound of your computer and translates it as it plays.</td>
<td valign="top"><b>Read it at the bottom of the screen</b><br>The live translation appears in a strip over any window.</td>
</tr>
</table>

- **One clean file.** You get a single `.mkv` whose Turkish track can be switched on and off. Video and audio are not re-encoded. The chapters are written into the same file, and the summary stays in the app's own library: nothing else is placed next to your video.
- **Watch in the app.** With a clickable subtitle list beside the video and, if you like, the English line underneath. Minutes in summaries and answers open the video at that second.
- **Fix a subtitle.** Correct a wrong line while watching, then press "Videoya yaz" (Write to video); the video is not re-encoded.
- **Keep live subtitles.** When you stop live mode, the text of what was said is added to "Videolarım"; you can summarise it and ask questions about it. Sound is never saved.
- **Search all your videos.** Type a word in "Videolarım" to find the minute it was said, or ask one question of all your videos at once.
- **Ask the video.** Type a question under the summary. You get a short Turkish answer with the minutes it is based on; click a minute to play the video from there.
- **Resumes.** If a job is interrupted, run the same source again and it continues from the last finished step.
- **Songs.** When no speech is found, the app searches again for lyrics.

The app's interface is in Turkish. The main labels are:

| Label | Meaning | Label | Meaning |
|---|---|---|---|
| Videoyu indir | Download or add a video | Canlı altyazı | Live subtitles |
| İndir | Start | Başlat / Durdur | Start / Stop |
| Bekliyor | Waiting | İşleniyor | Working |
| Bitti | Done | Kaldır | Remove |
| Özet | Summary | Videolarım | My videos |
| Yeniden dene | Retry | Kaydı sil | Delete the record |
| Sor | Ask | Sorular | Questions asked so far |
| İzle | Watch | Düzelt | Correct this line |
| Kaydet / Kaydetme | Save / Don't save | Özetle | Summarise |
| İki dil | Both languages | Videoya yaz | Write to video |

## How it works

```mermaid
flowchart LR
  A["Link or file"] --> B["Whisper<br/>speech to text"]
  B --> C["Ollama or Claude<br/>translation"]
  G[("glossary.txt")] -. terms kept in English .-> C
  C --> I["Chapters and<br/>summary"]
  I --> D[".mkv with a Turkish track<br/>and chapters"]
```

With Ollama, both transcription and translation run on your machine. The Claude API is optional; if you choose it, the subtitle text, and the text used for the chapters, the summary and your questions, is sent to Anthropic.

## Guides

<details>
<summary><b>⌨️ Command line</b></summary>

```bash
uv run altyazai gui                                  # open the app
uv run altyazai indir "VIDEO_URL"                    # one video
uv run altyazai indir "PLAYLIST_URL" ./lecture.mp4   # mix links and files
uv run altyazai canli                                # live subtitles
```

`indir` means "download" and `canli` means "live".

| Option for `indir` | What it does |
|---|---|
| `--out FOLDER` | Output folder |
| `--provider ollama` or `anthropic` | Who translates |
| `--model NAME` | Translation model |
| `--cookies-browser firefox` | Read YouTube cookies from a browser |
| `--cookies-file cookies.txt` | Use an exported cookie file |
| `--ozetsiz` | Skip chapters and summary |

If any source fails, the others still run and the exit code is 1.

</details>

<details>
<summary><b>🗂️ Chapters, summary and "Videolarım"</b></summary>

- **Chapters in the video.** They are written into the `.mkv`, so VLC and mpv list them in their chapter menu. If the video already has its own chapters (for example a YouTube video with chapters), those are used and their titles are translated to Turkish. Chapters already inside a local file stay as they are in the new video; the app shows the translated titles.
- **What is skipped.** Videos shorter than 3 minutes and songs get no chapters or summary.
- **If the summary fails.** The video is still delivered with its subtitles. Open "Videolarım" and press "Yeniden dene" to try the summary again.
- **Turning it off.** Set "Bölüm ve özet çıkar" to "Kapalı" in the settings, or add `--ozetsiz` on the command line. A video skipped this way gets an "Özet çıkar" button in "Videolarım".
- **Asking questions.** Each question is answered on its own; the model does not see earlier ones. Your questions and answers stay listed per video until you close the app. You can't ask while the subtitle queue, a summary or live mode is running. For videos longer than about 40 minutes, Ollama needs one more model (embeddinggemma); the app offers it under the question box. The Claude API does not need it.
- **Where the records are.** Each video has a small JSON record (summary, chapters, translated lines). "Kaydı sil" deletes only that record, never the video.

| System | Library folder |
|---|---|
| Windows | `%LOCALAPPDATA%\AltyazAI\kutuphane` |
| macOS | `~/Library/Application Support/AltyazAI/kutuphane` |
| Linux | `$XDG_DATA_HOME/AltyazAI/kutuphane` (`~/.local/share/AltyazAI/kutuphane` by default) |

</details>

<details>
<summary><b>🔎 Live recordings and searching all videos</b></summary>

- **What is kept.** Only the text with its times, on your computer. Choose "Kaydetme" (Don't save) under the live controls to keep nothing. Sessions under 30 seconds are not kept.
- **After a live session.** Press "Özetle" (Summarise) for chapters and a summary, or "Kaydı aç" (Open record) to read the text. If the app closes unexpectedly, the text is recovered the next time you open it.
- **Searching.** Type in the box at the top of "Videolarım". Accents and upper or lower case do not matter, and both the Turkish and the English lines are searched. Click a result to play the video from there.
- **Asking all videos.** Type a question and press "Sor" (Ask), or end it with "?" and press Enter. The answer lists the videos and minutes it is based on. The local model can mix up details, so check the source for anything important. With `embeddinggemma` installed it also finds lines that use different words.

</details>

<details>
<summary><b>▶️ Watching and correcting</b></summary>

- **Opening.** Press "İzle" (Watch) in "Videolarım" or in a summary.
- **Subtitles.** Turkish, both languages, or off. Click a line in the list to jump to it.
- **Correcting.** Press "Düzelt", change the Turkish, save. The correction is stored at once; "Videoya yaz" also updates the subtitle inside the `.mkv`. Your corrections are kept if the same video is processed again.
- **Shortcuts.** Space play/pause, ←/→ 5 s, ↑/↓ volume, F full screen, E correct, Esc back.
- **No picture?** AV1 videos play only if your graphics card supports them. The app tells you; use "Sistem oynatıcısında aç" (Open in system player). New downloads choose a format other than AV1 when there is one.

</details>

<details>
<summary><b>📁 Where the files go</b></summary>

- **Folder:** `~/Videos/AltyazAI` by default, `~/Movies/AltyazAI` on macOS.
- **From a link:** saved as `<title> [<id>].mkv`. Running the same link again replaces that file.
- **From a local file:** saved as `<name>.mkv`. If that name is taken, `<name> (Türkçe).mkv` is used, so nothing is overwritten.
- **Existing subtitles:** kept. Turkish becomes the first and default track.
- **Playlists and channels:** private and deleted videos are skipped. A `watch?v=...&list=...` link means only that one video.

</details>

<details>
<summary><b>⏯️ Resuming a job</b></summary>

Each job keeps its download, transcript and translated lines in a working folder. After an error or a shutdown, run the same source again: finished steps are skipped and translation continues from the group it reached. If you change the Whisper or translation model, only the affected step is redone.

The folder is deleted when the job succeeds, and leftovers older than 7 days are cleaned up on the next run.

| System | Working folder |
|---|---|
| Windows | `%LOCALAPPDATA%\AltyazAI\isler` |
| macOS | `~/Library/Caches/AltyazAI/isler` |
| Linux | `~/.cache/AltyazAI/isler` |

If the working and output folders are on different disks, a `.altyazai-*.part` file is visible briefly while the result is copied.

</details>

<details>
<summary><b>📖 Choosing which terms stay in English</b></summary>

In the app, open Settings and press "Sözlüğü düzenle" (Edit glossary). One entry per line; upper and lower case do not matter:

- `C#` stays in English.
- `workshop = atölye` is always translated that way.
- A line that starts with `#` is a note.

Your entries win over the built-in list (`src/altyazai/glossary.txt`) and apply to videos you process from then on. For longer videos the app also finds the terms that keep coming up and keeps them in English from start to finish.

</details>

<details>
<summary><b>☁️ Translating with the Claude API</b></summary>

In the settings, set the provider to "Claude API" and enter your key, or set the `ANTHROPIC_API_KEY` environment variable. On the command line, add `--provider anthropic`. The chapters and the summary are then written by Claude too, so their text is also sent to Anthropic. A one-hour video costs roughly $0.02 with Haiku 5.5 (estimate).

</details>

<details>
<summary><b>⚙️ Settings file</b></summary>

The settings page covers the Ollama model, Whisper model, output folder, translation provider and the "Bölüm ve özet çıkar" switch. They are stored in `config.json`:

| System | Folder |
|---|---|
| Windows | `%APPDATA%\AltyazAI` |
| macOS | `~/Library/Application Support/AltyazAI` |
| Linux | `~/.config/AltyazAI` |

</details>

## Troubleshooting

<details>
<summary><b>YouTube says “Sign in to confirm you're not a bot”</b></summary>

Give the app the cookies of your YouTube session:

- **Firefox, Safari:** choose the browser under "Tarayıcı çerezleri" in the settings, or use `--cookies-browser firefox`.
- **Chrome, Edge, Opera on Windows:** these encrypt their cookies, which causes "Failed to decrypt with DPAPI". With youtube.com open, export them using [Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY), then choose the file under "Çerez dosyası" or use `--cookies-file cookies.txt`.

The cookies are only passed to yt-dlp. `cookies.txt` carries your login, so never share or commit it.

</details>

<details>
<summary><b>The app says Ollama or the model is missing</b></summary>

The app checks the translator before it starts. Make sure Ollama is running. If the model is missing, press "İndir" on the main screen, or run `ollama pull gemma4:e4b`.

</details>

<details>
<summary><b>An empty terminal window opens with the app (Windows, from source)</b></summary>

uv created `pythonw.exe` with the console launcher. Replace it with the windowed one from your Python install:

```powershell
$home_ = (Select-String .venv\pyvenv.cfg -Pattern '^home = (.*)').Matches.Groups[1].Value
Copy-Item "$home_\Lib\venv\scripts\nt\venvwlauncher.exe" .venv\Scripts\pythonw.exe -Force
```

</details>

<details>
<summary><b>The live strip does not show over a full-screen video</b></summary>

Some players in exclusive full screen hide other windows. Use windowed or borderless full screen.

</details>

## Limits

- Translation quality depends on the model. Small local models make mistakes now and then.
- Summaries, chapter titles and answers are written by a small local model and can contain mistakes. Check anything important against the video.
- Lyrics can be misheard under loud music.

## Project structure

<details>
<summary><b>Show the folders</b></summary>

```
src/altyazai/
  cli.py          command line entry point
  gui.py          PySide6 main window (home, settings, queue, drag and drop, summary retry, questions)
  gui_setup.py    model download card and glossary page
  gui_summary.py  summary and "Videolarım" screens (chapter timeline, list, records)
  gui_player.py   in-app player (dual subtitles, line list, corrections)
  gui_theme.py    light/dark colours, icons, fonts
  gui_widgets.py  segmented switch, progress bar, queue list, drop screen
  config.py       user settings (JSON), job folder location
  pipeline.py     resolve source -> preflight -> download -> transcribe -> translate -> chapters and summary -> embed, resume, summary retry
  insights.py     chapters, summary and key points from the transcript
  ask.py          questions about a video: answer from the transcript and the sentences it is based on
  search.py       search and questions across all records
  edits.py        manual corrections: to the record, then on request to the video
  library.py      one JSON record per video (summary, chapters, lines)
  transcribe.py   Whisper (Windows/Linux: faster-whisper, macOS: mlx-whisper), song pass
  translate.py    translation (Ollama / Claude) and term protection
  terms.py        recurring terms of one video, kept the same throughout
  ollama.py       model check and download
  subtitles.py    srt/vtt read and write, line splitting, embedding into mkv
  live.py         live mode: audio -> speech segments -> translation
  capture.py      system audio capture (WASAPI / BlackHole)
  overlay.py      transparent subtitle strip at the bottom of the screen
  check.py        self-check for the exe (AltyazAI.exe --check)
  glossary.txt    terms that stay in English
  assets/         app icon, logo, fonts (OFL)
assets/logo/      logo sources (SVG)
packaging/        build scripts for the Windows exe, CUDA zip and macOS app (PyInstaller)
tests/            pytest tests
docs/             plan, images/ (README images), video/ (launch videos)
README.md         English, README.tr.md Turkish
```

</details>

## Legal

Videos are downloaded with [yt-dlp](https://github.com/yt-dlp/yt-dlp). You are responsible for having the right to download a video and for following the site's terms.

Released under the [MIT license](LICENSE).
