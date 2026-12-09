# CS2 Real-time Voice Translation

Real-time voice translation overlay for CS2 (Counter-Strike 2) that translates foreign-language teammates to English using OpenAI's realtime translation API.

![Translation overlay showing an English caption during a CS2 round](docs/gameplay.jpg)

## Features

- **Non-intrusive overlay** — transparent, draggable window that sits on top of CS2
- **Cloud-powered** — uses OpenAI's `gpt-realtime-translate` model, no GPU required
- **VAC-safe** — no game process injection, just a display overlay
- **Real-time** — audio is streamed as it plays, and each caption appears word by word a second or two behind the speaker
- **Multi-language** — the model detects the spoken language automatically (Chinese, Japanese, Korean, Russian, Spanish, French, German, and more)
- **Filtering** — drops lines the model invents over silence and noise, and most speech that is already English
- **Callouts to say back** — when a teammate speaks Mandarin, Russian, Korean or Japanese, a small panel shows how to say common callouts in that language
- **Desktop app with GUI** — settings window with audio device picker and live log panel
- **Secure** — API key stored in Windows Credential Manager, not in files
- **WASAPI loopback** — capture speaker/headphone output directly, no virtual cable needed

## Requirements

- Windows 10/11
- Python 3.10+
- OpenAI API key ([get one here](https://platform.openai.com/api-keys))
- Internet connection

## Installation

```bash
# Clone the project
git clone https://github.com/danialothman/cs2-translator.git
cd cs2-translator

# Create virtual environment
python -m venv .venv
.venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

## Usage

```bash
python app.py
```

The settings window opens where you can:

<p align="center">
  <img src="docs/settings-window.png" alt="CS2 Voice Translator settings window" width="400">
</p>

1. **Enter your OpenAI API key** (stored securely in Windows Credential Manager)
2. **Select an audio device** — pick your speakers/headphones as a loopback device to capture game audio, or a microphone for direct input
3. Click **Start Translating**

You do not need to pick a source language. The model detects it as people speak.

The overlay appears on top of your game showing timestamped translations. Drag it to reposition.

### Callouts to say back

Once the app has heard a few lines of Mandarin, Russian, Korean or Japanese, a second panel appears above the captions. It lists callouts in that language: the five player colours, "drop me a gun", "drop me a smoke", "smoke window", "rotate", "watch behind" and "save". Each has a spelling to read aloud and the native script. Drag the panel to move it. Click its **✕**, or **Callouts** above the captions, to hide it; click **Callouts** again to bring it back. The **Show callouts to say back in a teammate's language** checkbox does the same.

The app tells these four languages apart by their script. It shows no panel for languages written in Latin letters, such as Spanish or Turkish. Russian is recognised after a couple of sentences, so that Ukrainian, Serbian and other languages with their own Cyrillic letters are not taken for it; Bulgarian uses the same letters as Russian and gets the Russian panel. The phrases are a starting set and have not been checked by native speakers; corrections are welcome in `phrasebook.py`.

## API Costs

The app uses OpenAI's `gpt-realtime-translate` model, which costs **$0.034 per minute** of audio sent. That is about **$2 per hour**.

The audio is streamed for as long as translation is running, and OpenAI bills silence the same as speech. Click **Stop Translating** between matches. A loopback device sends nothing while your PC plays no sound at all.

Now and then the model hears a short line and does not translate it. The app then translates the transcript with a small text model (`gpt-6-luna`). That adds well under a cent per hour.

## Configuration

All settings are configured through the GUI and persisted in `%APPDATA%\CS2Translator\settings.json`. The API key is never written to this file. Available options:

- **Audio device** — any input device or speaker loopback
- **Callouts** — show or hide the panel of callouts to say back
- **Overlay** — colours, font, size and caption count, by editing the file

## Troubleshooting

### No audio devices in dropdown
- Click **Refresh** to re-scan devices
- Make sure your audio device is connected and enabled in Windows Sound Settings

### "Invalid API key" error
- Verify your key at [platform.openai.com/api-keys](https://platform.openai.com/api-keys)
- Make sure you have credits loaded on your account

### Overlay doesn't stay on top
- Run Python as administrator
- Use **borderless windowed** mode in CS2 (not exclusive fullscreen)

### Translations are slow or stop
- Check your internet connection
- If the log shows "Translation is falling behind; dropped stale audio", your connection cannot send audio as fast as it plays. The app drops old audio to keep captions current.
- If the log shows "Realtime session ended", OpenAI closed the connection. The app reconnects by itself; OpenAI ends every session after an hour.

### "OpenAI refused the realtime session" error
- The number in the message is the HTTP status. 429 means a rate limit or an empty balance: add credits to your OpenAI account. 403 or 404 means your key or project has no access to `gpt-realtime-translate`.

### English teammates get captions
- The app drops a caption when the model's transcript of the speech is English. Short or noisy English lines can be misheard as another language and still get a caption

### Hallucinated translations (e.g. "Thank you for watching")
- Speech models invent lines over silence and noise. The app drops a caption that has no transcript of speech behind it, and a list of common invented lines
- OpenAI's transcript sometimes stops for a minute while the translation carries on. The first line without a transcript is dropped ("Filtered hallucination" in the log), once: if the transcript returns and stops again within three minutes, nothing more is dropped. The lines after it are shown, marked "no transcript" in the log: each stays dim for up to three seconds, or until the next line starts, in case a late transcript shows it was English. English whose transcript never arrives is captioned during such a stretch

## Privacy

The app sends captured audio, including your teammates' voices, to OpenAI for translation. It sends nothing while translation is stopped. OpenAI's API data usage policy governs how it handles that audio.

## Is This Bannable?

**No.** This tool:

- Does not inject code into CS2
- Does not modify game files
- Does not access game memory
- Only displays a window overlay (same as Discord overlay, MSI Afterburner, etc.)

## File Structure

```
cs2-translator/
├── app.py              # Entry point
├── settings_window.py  # GUI settings and control window
├── overlay.py          # Translation overlay display
├── translator.py       # OpenAI realtime translation session and caption filter
├── phrasebook.py       # Callouts to say back, and which language is being spoken
├── audio_capture.py    # Audio device enumeration and capture
├── config_manager.py   # Settings persistence (JSON + keyring)
├── tests/              # Offline tests for caption decisions and language detection
├── docs/               # README screenshots
├── requirements.txt    # Python dependencies
├── build.py            # PyInstaller build script
├── CONTRIBUTING.md     # Architecture, rules and workflow for contributors
├── version.py          # App version (bumped by release-please)
├── CHANGELOG.md        # Release notes, written by release-please
└── .github/workflows/  # Release PR, .exe build, manual eval
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the architecture, threading rules, commit conventions and how to run the evals.

## Credits

- [OpenAI realtime translation](https://developers.openai.com/api/docs/guides/realtime-translation) for speech translation
- [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch) for WASAPI loopback support

## License

MIT License. See [LICENSE](LICENSE).
