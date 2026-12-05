# Evals

Runs a fixed clip set through the app's own pipeline with a real OpenAI API key and scores the output. Use it to get a before and after number for any change to capture, slicing, filtering or the model.

```bash
pip install -r requirements.txt -r evals/requirements.txt
python -m evals.run --set smoke --dry-run                                        # cost estimate only
python -m evals.run --set smoke                                                  # 12 clips, about $0.10
python -m evals.run --set full --max-cost 1 --public-only --compare evals/baseline-full.json   # 52 clips, about $0.45 uncached
```

The key comes from `OPENAI_API_KEY`, or from the key saved in the app (Windows Credential Manager). It is never printed or written to disk.

## What it tests

Each clip is 48 kHz stereo FLAC, the format a WASAPI loopback device delivers. `run.py` puts 1 s of silence before it and 6 s after, feeds it in reads of 1024 frames to `audio_capture.StreamAssembler`, and sends the slices at real-time pace to `translator.RealtimeEngine`, one session per clip, several sessions at a time (`--jobs`). It records each session's transcript events and rebuilds the captions from them with `translator.CaptionBuilder` on the recorded clock. The app runs all three, so the eval covers resampling, the connection, caption cutting, the hallucination and English filters and the transcript fallback. It does not cover the device, threads, overlay, or a long session with reconnects.

The app captions one continuous stream, so its captions can depend on earlier speech. A session per clip keeps the clips independent.

## Clip set

`clips/manifest.jsonl` has one row per clip:

| Field | Meaning |
|---|---|
| `id`, `file` | Clip name and FLAC file in `clips/` |
| `category` | `speech`, `english`, `nonspeech` or `callout` |
| `language` | The spoken language, or null. Not scored |
| `reference` | English reference translation |
| `expect` | `caption`, `suppress`, or `skip_english` (English speech: scored as `suppress`, because English needs no caption) |
| `smoke` | In the `smoke` set |
| `source` | `fleurs`, `synthetic` or `recorded` |
| `note` | Optional. Where the reference came from when nobody checked it by ear |

- **speech** (32): 4 FLEURS test utterances each in Russian, Portuguese, Polish, Spanish, Turkish, German, Ukrainian and Chinese. FLEURS sentences are parallel across languages, so the English reference is the same sentence from the English split.
- **english** (10): FLEURS English utterances.
- **nonspeech** (10): synthetic silence, white, pink and burst noise, hum, a tone and clicks. They stand in for recorded CS2 game audio until that is added.

`python -m evals.build_clips` rebuilds the `fleurs` and `synthetic` rows and keeps every other row. FLEURS audio is 16 kHz, so it has no content above 8 kHz. It exercises the 48 kHz to 24 kHz path but cannot show all of its aliasing.

FLEURS is by Google, licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): Conneau et al., "FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech", 2022. The clips here are resampled to 48 kHz stereo.

### Private clips

Recordings from real matches contain other players' voices. Put them in `clips/private/` with their own `manifest.jsonl` (same fields, `file` relative to that folder). The folder is gitignored and only the `full` set loads it. Never commit these clips. `--public-only` leaves them out: use it with `--compare` and `--save-baseline`, because the committed baseline has no private clips.

### Voice from CS2 demos

A CS2 demo stores team voice chat as Opus packets when the server records voice. Some FACEIT servers do; Valve matchmaking demos have none. `demo_voice.py` extracts it per player, so you can cut real voice-chat clips without recording a match yourself:

```bash
pip install -r evals/requirements-demo.txt
python -m evals.demo_voice evals/clips/private/demos/<match>.dem.zst --lang
```

It writes each player's voice on the match timeline, a mix of all players, `segments.tsv` (one row per burst of speech) and `listen-longest.wav` (the longest bursts back to back) to `clips/private/demos/<match>/`. A `.dem.zst` is unpacked to a temporary file that is deleted afterwards.

`--lang` runs Whisper language detection on each player's longest bursts, offline on the CPU. Use it to find players worth cutting clips from, then listen: short, noisy callouts fool it, and it can name a language from a hallucinated transcript.

Demo voice has no game audio under it. It tests the codec and real speech, not noise robustness.

### Recording a match

`record_loopback.py` records what the PC plays through WASAPI loopback, the same capture the app uses, to 48 kHz stereo FLAC in `clips/private/recordings/`:

```bash
pythonw -m evals.record_loopback                    # window with Start / Stop
python -m evals.record_loopback --cli --minutes 60  # terminal
```

It records every app's sound, so pause browsers and chat apps first. Your microphone is not included. Loopback delivers nothing while nothing plays, so silent stretches are dropped and timestamps run ahead of the match clock.

Much of the English in a match is the game's own radio voice ("Roger that", "Need help"), not players. Label both: neither needs a caption.

### Finding and labelling the speech

Player voice sits under game audio, so an offline voice detector finds little of it. A whisper-1 draft finds far more, then you listen and label:

```bash
python -m evals.draft_transcript evals/clips/private/recordings/<name>.flac --dry-run  # cost
python -m evals.draft_transcript evals/clips/private/recordings/<name>.flac            # about $0.36 per hour
python -m evals.review_server                                                         # http://127.0.0.1:5005
```

The draft (`<name>-api.tsv`) has one row per line whisper-1 heard, with its time and detected language. The review page plays each row's snippet and saves your labels to `<name>-review.json` as you type: player, radio, junk or unsure, plus the language, the words and their English meaning. **Boost quiet clips** normalizes each snippet, and **Add segment** covers speech the draft missed.

Treat the draft as a pointer, not a label. whisper-1 invents text over game audio (a whole run of "five… of… death"), and names the wrong language for short lines: real Chinese came back as Spanish, Swedish and Portuguese. When nobody can check a language by ear, note in the manifest row that the reference comes from the draft.

## Metrics

- **false_caption_rate**: share of `suppress` clips that produced any caption (invented lines, English that was captioned). The report also splits it by category.
- **missed_caption_rate**: share of `caption` clips that produced no caption at all.
- **chrf**: corpus chrF of each `caption` clip's joined captions against its reference. It is character-based, so it works for any language pair and needs no judge model. A caption dropped mid-clip lowers it.
- **first_text_p50 / p95**: seconds from the clip's first sound to the first caption text on screen.
- **caption_done_p50 / p95**: seconds from the clip's last sound to its last finished caption. It includes the 2 s pause that ends a caption with no sentence punctuation.

Each run writes `results/<timestamp>-<set>.json` (per clip captions, filtered captions, lines translated from the transcript, the source transcript and timings) and a `.md` summary. `results/` is gitignored.

## Cost control

- OpenAI bills the audio sent, silence included, so a clip costs its length plus 7 s. Sessions run at real-time pace: the full set takes about three minutes at the default `--jobs 6`.
- Each session's transcript events are cached in `.cache/`, keyed by SHA-256 of the model name and the audio sent. A rerun makes no calls unless capture or slicing changed the audio. A change to `CaptionBuilder` or the filter is scored from the cache. The replies of the text model that translates untranslated transcript lines are cached too, by model, instructions and line; a new line costs a fraction of a cent. `--no-cache` forces live sessions; use it after a model update, or to measure run-to-run noise.
- The estimate is printed before the first session. The run aborts if it exceeds `--max-cost` (default $0.25), so the full set needs `--max-cost 1` when nothing is cached.
- `PRICE_PER_MINUTE` in `translator.py` is the list price at the time of writing. Check current pricing.

## Baseline and regressions

`evals/baseline-full.json` is the committed reference. `--compare <file>` exits 1 when a metric moves the wrong way by more than its limit in `thresholds.json`. The limits were set for the previous model and have not been recalibrated: measure the spread of 3 `--no-cache` runs before trusting a small failure. After an intended change, rerun with `--save-baseline` and commit the new baseline with the change.

## CI

`.github/workflows/eval.yml` runs the eval by hand from the Actions tab (**Eval**, then **Run workflow**). It needs an `OPENAI_API_KEY` repository secret. It never runs on pull requests: fork PRs cannot read secrets, and each run spends money.

- The `full` set is compared against `baseline-full.json` and the job fails on a regression. The `smoke` set only reports, because its thresholds are not calibrated: one clip changes a rate by 0.1 or more.
- The session cache is kept between runs with `actions/cache`, so a rerun that sends the same audio is free. Tick **no_cache** to measure run-to-run noise.
- The summary appears on the run page, and the full JSON is uploaded as the `eval-results` artifact.
- The timings come from the run that recorded each session, on whatever machine that was. Compare them only between `--no-cache` runs on the same machine.
