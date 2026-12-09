# Contributing

Thanks for helping. This page covers how the code fits together and the rules a change must keep.

## Setup

Windows only: `pyaudiowpatch` (WASAPI loopback) and the keyring Windows backend have no Linux or macOS equivalents here.

```bash
pip install -r requirements.txt
python app.py        # opens the settings window
python build.py      # packages dist/CS2Translator/ with PyInstaller (needs `pip install pyinstaller`)
```

## Architecture

CS2 Translator captures audio from an input device or a WASAPI loopback device, streams it to OpenAI's realtime translation API (`gpt-realtime-translate`) over one WebSocket session, and shows English captions in an always-on-top Tkinter overlay. It does not touch the game process.

- **app.py** — entry point; starts `SettingsWindow`.
- **settings_window.py** — `SettingsWindow`: main Tk window (API key, device picker, log panel). Owns the session lifecycle in `_start`/`_stop`.
- **audio_capture.py** — `list_audio_devices()`, `StreamAssembler` (downmixes and resamples each read to 24 kHz mono and emits a 200 ms slice of PCM `bytes` at a time) and `AudioCaptureThread`, which feeds device reads to it.
- **translator.py** — `RealtimeEngine` keeps a session to `/v1/realtime/translations` open on its own thread and reconnects when it ends. `CaptionBuilder` cuts the stream of translated words into captions, because the API sends no end-of-sentence event, and decides whether to show each one: it drops known invented lines, text with no source transcript near it, and captions whose source transcript is English (`is_english`); a caption still being spoken is hidden as soon as it only repeats words of an ASCII transcript (`repeats_source`). When the model transcribes a line and then sends no translation, it sends the transcript to a text model instead (`translate_text`, `gpt-6-luna`), unless the text is the trailing end of a line captioned in the last `TAIL_SECONDS`. A caption that ends with no transcript waits `HOLD_SECONDS`, or until the next caption starts. A transcript that arrives meanwhile can show it was English, but not that it was real. It is then dropped as invented, and so is the next sentence of the same utterance; a separate caption after that means the transcript has stalled, and captions that start within `STALL_SECONDS` of the last one are shown without it, after the same wait, with their text on screen as the partial line meanwhile. Fresh transcript text ends the stall, but for `STALL_MEMORY_SECONDS` after it the next caption with no transcript is shown from the first line, because on some audio the transcript comes and goes all session. The transcript of a caption shown without one may still arrive up to `ECHO_SECONDS` later and is not sent to the text model. `TranslatorThread` pulls slices from the queue and feeds them to the engine.
- **overlay.py** — `TranslationOverlay`: draggable, semi-transparent `Toplevel` showing the last N timestamped captions, plus the caption still being spoken in a dimmer colour. Lines fade in and out by stepping a text tag's colour with `root.after`. A faint mark shows that speech is being heard (from the engine's `on_event`), even when it gets no caption. `PhrasePanel` is a second window, a child of the overlay's, that lists the phrasebook for the language `LanguageTracker` reports. It is hidden and shown by mouse, from a label in a row above the captions, because the game holds the keyboard.
- **phrasebook.py** — `PHRASES`, the callouts to say back in each language (English, a spelling to read aloud, native script), and `LanguageTracker`, which reads the spoken language from the script of the source transcript, because the API does not report it. It has no Tk or network code. A language needs a script that settles it; Latin-script languages are not told apart, and Russian waits for 50 Cyrillic letters with none that Russian lacks.
- **config_manager.py** — settings in `%APPDATA%\CS2Translator\settings.json` (atomic write; only keys in `DEFAULTS` are loaded or saved). The API key lives in Windows Credential Manager via `keyring`, never in the JSON file.
- **version.py** — `__version__`, bumped by release-please and shown in the window title.
- **evals/** — live evaluation against the real API. See [evals/README.md](evals/README.md).

Data flow: audio device → `AudioCaptureThread` → bounded `queue.Queue` → `TranslatorThread` → `RealtimeEngine` → `root.after` → overlay.

## Threading rules

- Tk runs on the main thread. Worker threads never touch widgets; they post through the `post()` helper in `_start`, which uses `root.after`.
- Each Start creates a new `threading.Event`, queue and overlay. Never reuse or `clear()` a session's stop event: threads from a stopped session may still be closing their connection.
- `post()` runs a callback only while `self.overlay` is still that session's overlay. This drops late results after Stop, yet still shows errors that a worker reports after it sets its own stop event (for example, an auth failure).
- The audio queue holds `AUDIO_QUEUE_SIZE` (10) slices, two seconds of audio. When it is full, the capture thread drops the oldest slice so latency stays bounded.
- `RealtimeEngine.feed()` never waits for a connection. While there is no session it keeps the last few seconds of audio, and the engine's own thread connects, with a delay that doubles after each failed attempt (`RETRY_MIN` to `RETRY_MAX`). Keep reconnecting there; do not add a second retry loop around `feed()`.
- Captions are reported from the engine's thread, not from `TranslatorThread`. They go through `post()` like everything else.

## Constraints

- The translation session accepts only an output language, an optional source transcript and noise reduction. The model detects the source language and takes no prompt or vocabulary; only the text-model fallback has instructions (`TEXT_INSTRUCTIONS`). Do not add a setting unless something consumes it.
- OpenAI bills every second of audio sent, silence included. Send nothing while translation is stopped.
- Keep the app free of game-process access (no injection, no memory reads). The README's anti-cheat statement depends on it.
- Never log or persist the API key.

## Evals

`python -m unittest` runs the offline tests in `tests/`: they replay timed transcript and translation text through `CaptionBuilder` and `LanguageTracker` with a fake clock, with no audio, network or API key. Add a case there for any change to a caption decision. There is no lint configuration yet. Audio capture and the GUI need Windows to run end to end.

`evals/` measures translation quality with a real API key. Keep caption decisions in `CaptionBuilder` and slicing in `StreamAssembler`, so the evals keep covering the code that ships. Run this before and after any change to capture, slicing, filtering or the model:

```bash
pip install -r evals/requirements.txt
python -m evals.run --set full --dry-run                           # cost estimate
python -m evals.run --set full --max-cost 1 --public-only --compare evals/baseline-full.json  # live run
```

A live run costs money: about $0.45 for the full set. Start with `--dry-run`. Each session's transcript events are cached, so a rerun is free unless the audio sent changes; a change to `CaptionBuilder` alone is scored from the cache, apart from a few text-model calls that cost a fraction of a cent.

## Commits and versions

- The project follows [Semantic Versioning](https://semver.org/). The version lives only in `version.py` and `.release-please-manifest.json`; release-please bumps both. Do not edit them or released `CHANGELOG.md` entries by hand.
- Every commit on `main` must follow [Conventional Commits](https://www.conventionalcommits.org/), because release-please reads them to pick the version and write the changelog. `feat:` bumps minor, `fix:` and `perf:` bump patch, and `feat!:` or a `BREAKING CHANGE:` footer bumps major. `docs:`, `refactor:`, `test:`, `ci:`, `build:` and `chore:` do not appear in the changelog.
- Pull requests are merged with a merge commit, so the commit messages decide the changelog. Write the PR title in plain English, not as a conventional commit ("Extract voice chat from CS2 demos", not "feat(evals): ..."): the merge commit's body is the PR title, and release-please would count a conventional title as a second commit and list the change twice.
- Releases: each push to `main` updates a release PR. Merging it tags the version, creates the GitHub release and attaches the Windows build.

## GitHub Actions

The repo is public, so workflows must not let a fork run code with the repo's token or secrets.

- Pin every action to a full commit SHA, with the version in a comment. The repo only allows GitHub-owned actions and `googleapis/release-please-action`; a new third-party action needs a maintainer to allow it.
- Start each workflow with `permissions: {}` and grant permissions per job.
- Set `persist-credentials: false` on `actions/checkout`.
- Pass `workflow_dispatch` inputs to scripts through `env`, never inline with `${{ }}`.
- Never use `pull_request_target`.
