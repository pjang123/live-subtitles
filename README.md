# Live Subtitles

Live subtitles for streamers that run on your own PC. Talk, and your words show up as captions in OBS a moment later. Nothing goes to the cloud: speech recognition (OpenAI's Whisper) runs on your CPU.

- **Overlay**: an OBS Browser Source with styled captions (font, size, colours, outline, background, number of lines, fade-out).
- **Stream captions (CC)**: optionally also sent to your stream's closed-caption track, which viewers can switch on and off on Twitch and YouTube.
- **Live words**: words appear while you're still talking, then firm up when you finish the sentence.
- **Languages**: English by default, or any of Whisper's 99 languages (or detect the language per sentence).
- **Light**: no PyTorch and no GPU needed. About 140 MB of Python packages plus a 155-295 MB model; the whole app uses about 430 MB of RAM with the default model and about 2% of one CPU core while you're quiet.

> [!NOTE]
> Tested on Windows 11. It should also work on macOS and Linux (everything it uses is cross-platform), but that hasn't been tried yet.

## Getting started (Windows)

1. Download this folder and double-click **`run.bat`**.
   The first start installs [uv](https://docs.astral.sh/uv/) (a Python package manager) if needed, then the app's packages, then downloads the speech model (about 295 MB, once). Later starts take a few seconds.
2. The setup page opens in your browser (http://127.0.0.1:8766/setup). Pick your microphone.
3. In OBS: **Sources > + > Browser**, URL `http://127.0.0.1:8766/overlay`, width 1600, height 300. Drag it where the subtitles should go.
4. Talk. The preview on the setup page shows what OBS shows.

Close the black window to quit. Your settings are saved in `config.yaml` next to `run.bat`. The app's packages are installed in `%LOCALAPPDATA%\live-subtitles\venv` (outside this folder, so OneDrive doesn't sync them); delete that folder to uninstall them.

<details>
<summary>macOS / Linux</summary>

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then in this folder:

```sh
uv run python -m live_subtitles
```

On Linux the microphone needs PortAudio (`sudo apt install libportaudio2` on Debian/Ubuntu).
</details>

## Stream captions (CC) on Twitch and YouTube

OBS can put text into your stream as closed captions (CEA-608), which viewers turn on with the CC button. To use it:

1. In OBS, **Tools > WebSocket Server Settings**: tick **Enable WebSocket server**. Click **Show Connect Info** for the port and password.
2. On the setup page, under **Stream captions (CC)**: tick **Connect to OBS** and enter the port and password.

Captions only go out while OBS is streaming. Finished sentences are sent in pieces of up to two 32-character rows (the most this caption format shows comfortably), one after another with time to read each. If you talk faster than people can read, older pieces are skipped so the captions stay current. The format is limited to basic Latin letters, so other scripts may not show.

> [!IMPORTANT]
> This part is tested against a stand-in for OBS's WebSocket server, not yet on a real stream.

## With Emotion Overlay

[Emotion Overlay](https://github.com/pjang123/speech-emotion-overlay) (the reaction-image app) has a subtitles source that shows these captions: `http://127.0.0.1:8765/subtitles`. It's a Browser source of its own, apart from the image, and it waits for this app to start instead of showing an error, so you can open OBS and start the two apps in any order. Neither app needs the other; this is only for people who want both.

The look (font, size, colours) and the language still come from this app's setup page. This app never receives anything from Emotion Overlay. Each app turns your speech into text on its own, so running both uses more CPU than either alone; Tiny or Base keeps it light.

## Settings

Everything is on the setup page and takes effect immediately.

| Card | What you can change |
|---|---|
| Microphone | Which input to use (remembered by name, so it survives replugging). |
| Speech to text | Language; model size (Tiny / Base / Small); CPU threads; live words on/off and how often they update. |
| Look | Font, size, weight, text and outline colour, outline width, shadow, background colour and opacity, lines shown, alignment, ALL CAPS, how faint live words are. |
| Timing | How many earlier sentences stay up, when captions hide after you stop talking, one sentence per line or flowing text. |
| Stream captions | OBS connection, and whether to send captions. |
| Speech detection | How sure the detector must be that it hears speech, how long a pause ends a sentence, and when long talk gets split. |

**Which model?** Base is the default. If captions lag behind or your game stutters, try Tiny or fewer CPU threads. If you have CPU to spare and want fewer mistakes, try Small, but expect captions about 1.5 s later.

## Accuracy and speed

Measured on a desktop CPU (16 threads, Whisper limited to 4), English models.

| Model | Word errors | Time per sentence | RAM (Whisper only) | Download |
|---|---|---|---|---|
| Tiny | 16.3% | 0.27 s | 205 MB | 155 MB |
| **Base** (default) | 11.6% | 0.5 s | 345 MB | 295 MB |
| Small | 9.5% | 1.6 s | 410 MB | 255 MB |

- **Word errors**: 300 clips of Indian-accented English read aloud ([Svarah](https://huggingface.co/datasets/ai4bharat/Svarah)), scored with Whisper's own text normaliser. faster-whisper, the usual way to run Whisper on a CPU, got 11.5% and 8.7% on the same clips with Base and Small.
- **Time per sentence**: speech-to-text of one 2-3 s sentence, median. A sentence shows up as final about 0.85 s after you stop talking with Base (0.5 s of that is the pause that ends a sentence, see **Speech detection**); live words show while you talk.
- **CPU threads**: Base takes 0.76 s per sentence with 2 threads, 0.5 s with 4, 0.48 s with 8.
- Small runs in 8-bit (int8): that version is faster and uses less than half the memory of the full one, for slightly more mistakes (9.5% instead of 8.8%).

## Privacy

- Audio never leaves your PC and is never saved. Transcripts are shown and then forgotten; they're only written to the log if you start with `--log-level DEBUG`.
- The only network use is downloading the speech model from Hugging Face the first time (and installing packages). After that the app works offline.
- The setup page and overlay are only reachable from this PC (127.0.0.1), and they refuse requests from other websites. Other apps on this PC (like Emotion Overlay) may show the overlay page inside theirs; they can't read its text or change anything.

## Troubleshooting

<details>
<summary>The status says "Microphone problem"</summary>

Check that the mic is plugged in and not used exclusively by another app, then pick it again under **Microphone** (use **Refresh** after plugging something in). On Windows, also check **Settings > Privacy > Microphone** allows desktop apps.
</details>

<details>
<summary>Captions appear for background noise, music or game sound</summary>

Use a mic input that only picks up your voice (not your desktop audio). Then raise **Speech detection > Sensitivity**.
</details>

<details>
<summary>Captions come late, or "sentences waiting" shows up</summary>

Your CPU is too slow for the chosen model while the game runs. Pick a smaller model, or turn off live words (that saves the most work).
</details>

<details>
<summary>The overlay shows nothing in OBS</summary>

Check the URL is exactly `http://127.0.0.1:8766/overlay` and that the app is running. Click **Show test caption** on the setup page. Right-click the source > **Refresh** after updating the app.
</details>

## Command line

```
uv run python -m live_subtitles [--config FILE] [--no-audio] [--no-open-browser] [--self-test] [--log-level DEBUG]
```

- `--self-test` loads the speech detector and Whisper, runs them without a mic, and exits (non-zero if something's wrong).
- `--no-audio` serves the pages only, to try styles.

## How it works

Microphone > Silero speech detector (cuts your speech into sentences) > Whisper (speech to text) > the overlay over a local WebSocket, and OBS's caption track.

Whisper runs on [ONNX Runtime](https://onnxruntime.ai/) using the exports in Hugging Face's [onnx-community](https://huggingface.co/onnx-community) Whisper repos, with a small decoder written for this app (`src/live_subtitles/whisper/`). That avoids PyTorch (about 1 GB) and CTranslate2 (which Windows Smart App Control blocks), and gives the same accuracy as faster-whisper.

## Credits and licence

MIT licence (see LICENSE). Uses [Whisper](https://github.com/openai/whisper) by OpenAI (MIT) and the [Silero VAD](https://github.com/snakers4/silero-vad) model (MIT, included in `src/live_subtitles/assets/`).
