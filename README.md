# Vorbix Clipper

<img src="static/logo.svg" width="72" alt="Vorbix Clipper logo: a play button cut in half by scissors">

Turns a long video into ranked, captioned, reframed short clips, then lets you edit, export and post them.
Built by Vorbix Studios.

Flow: paste a link or upload a file → watch it process → ranked clips with a Virality Score → open a clip in
the editor (transcript cutting, captions, layout, B-roll, brand) → export HD or post/schedule.

## Download

Get the installer from the [latest release](https://github.com/DaVarnison/vorbix-clipper/releases/latest):

- **Windows:** `Vorbix.Clipper_x.y.z_x64-setup.exe`
- **Mac (Apple silicon):** `Vorbix.Clipper_x.y.z_aarch64.dmg`

That's all you need. The app comes with everything it uses built in (its engine, ffmpeg and the video
downloader), so there's nothing else to install: no Python, no command line. The speech-to-text model downloads
itself the first time you process a video, and optional extras (free local AI, the NVIDIA GPU pack) are one
click in the app. The app updates itself when a new version is out.

## Run from source (developers only)

Only needed if you want to work on the code. Requires Python 3.10+ and ffmpeg (with libass, which standard
builds include).

```bash
pip install -r requirements.txt          # flask, opencv, scikit-image, faster-whisper, yt-dlp ...
python3 app.py                           # http://localhost:8080
```

Or with Docker: `docker build -t vorbix-clipper . && docker run -p 8080:8080 -v $PWD/data:/app/data vorbix-clipper`

### First run with a Twitch VOD
Start the app, paste `https://www.twitch.tv/videos/2933235539` into the link box, pick the language, and click
**Get clips in 1 click**. Twitch and the other link sources are downloaded with yt-dlp (installed by
requirements.txt). Subscriber-only VODs can't be fetched. Long streams use 1 credit per minute, so set a
**Processing timeframe** to clip only part of the stream; only that section is downloaded.

With an NVIDIA GPU, `pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"` lets faster-whisper transcribe on
the GPU. Without them, it falls back to the CPU.

## Desktop app (Windows installer)

`desktop/` wraps the app in a small Rust ([Tauri 2](https://tauri.app)) window. The Python engine is packaged with
PyInstaller and bundled together with ffmpeg; the window starts it on a free localhost port, shows a loading screen
until it answers, and stops it (and any ffmpeg it started) on close. Nothing is reachable from other computers.

```powershell
# once: Rust (rustup), the MSVC C++ Build Tools, and the Tauri CLI
cargo install tauri-cli --version "^2" --locked
pip install pyinstaller
# every build (big build files go to -Stage; default X:\VorbixBuild)
powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -Stage D:\VorbixBuild
```

The installer lands in `<Stage>\target\release\bundle\nsis\`. It installs per user (no admin prompt).
The installer asks where to keep videos, clips and the AI model (default
`%LOCALAPPDATA%\com.vorbixstudios.clipper\data`), and **Settings → Storage** can move them later, copying
everything to the new folder and then offering to delete the old one. The choice is stored in
`%APPDATA%\com.vorbixstudios.clipper\data_dir.txt`; `VORBIX_DATA` overrides it.
Installing a newer version installs over the old one and keeps all data; the app also offers updates itself.
NVIDIA's CUDA libraries (~2 GB) aren't in the installer: on an NVIDIA PC, Settings offers a one-time
**GPU pack** download that makes transcription several times faster.

## Speed and storage

- **Hardware video encoding:** previews, exports and kept footage are encoded on the GPU when one is available:
  NVIDIA NVENC (with GPU decoding too), AMD AMF, Intel Quick Sync, or Apple VideoToolbox on a Mac. Anything else
  uses libx264 on the CPU. `VORBIX_GPU_ENCODE=0` forces the CPU.
- **Save space** (Settings, on by default): when a video is done, only the footage within a minute of each clip
  is kept (re-encoded, HEVC on a GPU), and the full download and preview are deleted. A 6-hour stream went from
  23 GB to 3 GB. Clips can still be edited and extended within that minute.

## Local AI and notifications (Settings)

- **Local AI (free, no key):** the Windows installer asks "Also set up free local AI?", and the Mac app asks on
  first launch (or click **Set up local AI** in Settings). On yes, the app downloads Ollama's official standalone
  build (checked against its published SHA-256) and the `qwen2.5:3b` model (about 3.6 GB in total, less without
  an NVIDIA card) into its data folder, and runs it on 127.0.0.1:11435 only while the app is open
  (`engine/localai.py`). An [Ollama](https://ollama.com) you installed yourself is used instead when it's running,
  and Settings → Local AI lets you pick another model. The built-in engine still finds the clips,
  since it hears the audio and reads chat, and a small model can't read a 6-hour transcript at once. The model
  then grades each clip's hook, value and trend from its transcript (averaged with the built-in grades) and writes
  its title, caption and hashtags. About 5 seconds per clip on a GPU. If Ollama isn't running, clips use the
  built-in engine. `VORBIX_OLLAMA_URL` points at Ollama on another machine.
- **Notifications:** get a message when a video's clips are ready (or it fails) through
  [Apprise](https://github.com/caronc/apprise): paste a Discord webhook, an `ntfy://<random-topic>` for the
  [ntfy](https://ntfy.sh) phone app, Telegram (`tgram://…`) or any of its 90+ services in Settings → Notifications.

## Engines and keys (environment variables)

| Feature | Default (no keys) | Better with |
|---|---|---|
| Transcription (word timestamps) | `faster-whisper` locally (model `small`, downloaded on first use) | `VORBIX_WHISPER_MODEL=medium` or `large-v3`, a GPU, `OPENAI_API_KEY`, or `DEEPGRAM_API_KEY` |
| Clip picking + Virality Score | built-in heuristic engine | a local Ollama model (Settings), `ANTHROPIC_API_KEY` (Claude) or `OPENAI_API_KEY` |
| AI B-roll | generated keyword motion cards | `PEXELS_API_KEY` (free) for stock footage |
| Colour emoji in exports | needs `fonts-noto-color-emoji` | |
| Instagram posting | | `PUBLIC_BASE_URL` (Instagram fetches the video from a URL) |

`VORBIX_UNLIMITED=1` turns off plans and credits: every feature is on and nothing is limited (the Docker image
sets it). Without it, the app runs the demo plan and credit system described below.

Other: `PORT`, `VORBIX_DATA` (data folder), `VORBIX_ASR` (force a transcription backend),
`VORBIX_RENDER_WORKERS`, `VORBIX_SECRET`.

You can also upload an `.srt`, `.vtt` or `.txt` transcript with a video; it's used instead of speech recognition.

## How each feature works

- **Intake:** YouTube, Twitch, Vimeo, Google Drive, Dropbox, Zoom, Rumble, Facebook, LinkedIn, X, Loom, Riverside,
  Frame.io, StreamYard, Kick, public .mp4 links, and uploads up to 10 GB. Google Drive and Dropbox share links are
  rewritten to direct downloads; the rest go through yt-dlp. 29 languages, or auto-detect.
- **AI clipping:** the transcript is split into sentences. Every sentence-aligned window in the chosen length
  range (Auto 30–90 s, `<30s` … `10m-15m`) is scored, and the best non-overlapping set is kept. An optional prompt
  ("the part about pricing") boosts matching windows. With an LLM key, the model proposes the clips and grades
  them, and the app snaps them to word boundaries.
- **Virality Score (0–99):** 0.35·Hook + 0.25·Flow + 0.25·Value + 0.15·Trend.
  - Hook: the first ~3 s (questions, numbers, "you", strong words; penalises opening on "and/so/um").
  - Flow: clean sentence start/end, filler ratio, pauses, speaking pace, dangling pronouns.
  - Value: insight and emotion vocabulary, specifics, and TF-IDF distinctiveness against the rest of the video.
  - Trend: overlap with a trending-topics list you can edit in Settings, or, when chat replay is available, how
    hard chat reacted (message rate against its rolling 2-minute baseline, read up to 12 s after the clip,
    since chat lags the moment; hype tokens like KEKW, LUL, Pog or "clip it" count extra).
  Streams also use audio: voice-band loudness against the speaker's usual talking level over the last minute,
  and laughter (trains of short voiced bursts that the transcript doesn't cover as words).
  After Auto Reframe, stream clips are re-ranked with two visual checks, since the transcript can't tell the
  streamer from a game character: the facecam's mouth motion (clips where the streamer is talking move up a
  little, clips where only the game talks move down) and cinematic letterbox bars (game cutscenes move down).
  Chat replay comes from an optional upload (TwitchDownloader JSON, yt-dlp `rechat`/`live_chat` JSON, or text
  lines like `[1:02:03] name: message`) or, for links, from chat subtitles yt-dlp can fetch (YouTube stream VODs).
  yt-dlp currently gets no chat for Twitch VODs, so export it with TwitchDownloader and upload it.
  Each part also shows as a letter grade, with a one-line reason and a tip.
- **Auto Reframe:** faces are detected with OpenCV (or scikit-image's cascade on OpenCV 5). The active speaker is
  estimated from motion in the mouth region. The camera holds steady and cuts between speakers. Layouts are Fill,
  Fit (blurred background), Split (two speakers stacked) and Auto (picks per scene). Aspect ratios are 9:16, 1:1
  and 16:9. For streams, Auto detects a facecam (a small face that stays put near an edge) and the moving gameplay
  region, and stacks the facecam window above the gameplay.
  Gameplay (the Gaming genre, or footage where most of the frame keeps moving) is framed the way creators frame
  shorts: the facecam stacked on top of the middle of the game, or the middle of the game held steady, never
  following in-game faces.
- **Framing (editor):** switch a clip to your own framing to hold one steady shot. Drag the picture to move it,
  scroll or use the sliders to zoom, pick one picture or two stacked (each half moved and zoomed on its own, with
  an adjustable split), and cut the clip into sections to change the framing partway through. It's stored as crop
  centre and zoom, so it survives aspect-ratio changes and trims; "Back to Auto Reframe" undoes it.
- **Captions:** word-by-word animated captions rendered by libass. Seven styles: Karaoke, Bold Pop, Highlight Box,
  Neon, Bounce, Minimal and Classic Subtitle. You can change the font, colours, size and position, turn on keyword
  highlighting and auto emoji, and fix individual words.
- **Editing:** cut by deleting transcript words, remove filler words, remove silences, extend or trim by whole
  sentences, use an auto headline (hook text), regenerate title/description/hashtags, and normalise loudness.
- **Brand templates:** logo (position, size), caption style, colours, fonts, headline style, default layout and
  aspect ratio, and default filler/silence/B-roll settings.
- **Export:** 1080p or 720p H.264 MP4, captions `.srt`, and Premiere Pro / DaVinci Resolve XML.
- **Posting:** YouTube Shorts, TikTok, Instagram Reels, Facebook Reels, LinkedIn and X through their official APIs,
  plus a Webhook for Zapier, Make or n8n. Connect accounts with the **Connect** buttons on the Social scheduler
  page: you sign in on the platform's own page and the app keeps the tokens on your computer (see
  [Social sign-in](auth-worker/README.md)). Tokens can also be pasted by hand. Scheduled posts are rendered and
  sent by a background scheduler.
- **Plans & credits:** Free, Starter, Pro and Business framing, with a Pro trial for new accounts and
  1 credit = 1 minute. Plan rules apply: watermark on Free, B-roll on Pro, posting from Starter, and brand
  template limits. Switching plans is a demo; no payments are taken.

## License

MIT (see `LICENSE`). The caption fonts in `fonts/` are under the SIL Open Font License (see `fonts/README.md`).
The desktop installer bundles an ffmpeg build, which is GPL-licensed; its license ships next to it.

## Social sign-in
The Connect buttons go through a small sign-in helper on Cloudflare (`auth-worker/`) that holds the developer-app
keys. Setting up each platform's developer app is covered in [auth-worker/README.md](auth-worker/README.md).

To paste tokens by hand instead (Social scheduler → "Paste tokens by hand"):
- YouTube: Google Cloud project → YouTube Data API v3 → OAuth client → get a refresh token with scope `youtube.upload`.
- TikTok: TikTok for Developers app with Content Posting API → user access token (`video.publish`). Until TikTok
  audits your app, posts are private (`SELF_ONLY`).
- Instagram / Facebook: Meta app → Instagram Graph API (`instagram_content_publish`) / Page token with `pages_manage_posts`.
- LinkedIn: app with `w_member_social`; `author_urn` is `urn:li:person:...` or `urn:li:organization:...`.
- X: OAuth 2.0 user token with `tweet.write` and `media.write`.
