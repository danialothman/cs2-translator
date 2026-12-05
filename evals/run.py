"""
Run the eval clip set through the app's translation pipeline with a real API key.

    python -m evals.run --set smoke --dry-run
    python -m evals.run --set full --max-cost 1 --public-only --compare evals/baseline-full.json

Each clip is streamed through audio_capture.StreamAssembler and
translator.RealtimeEngine, the same code the app runs, in its own session.
The transcript events of each session are cached in evals/.cache/, and
captions are rebuilt from them with translator.CaptionBuilder. A rerun
with no change to the audio sent makes no API calls. See evals/README.md.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf
from sacrebleu.metrics import CHRF

from audio_capture import CHUNK, SLICE_SECONDS, StreamAssembler
from config_manager import load_api_key
from translator import (
    MODEL, PRICE_PER_MINUTE, RECV_TIMEOUT, TEXT_INSTRUCTIONS, TEXT_MODEL, CaptionBuilder,
    InvalidKeyError, RealtimeEngine, translate_text,
)

EVALS_DIR = Path(__file__).parent
CLIPS_DIR = EVALS_DIR / "clips"
CACHE_DIR = EVALS_DIR / ".cache"
RESULTS_DIR = EVALS_DIR / "results"
THRESHOLDS = EVALS_DIR / "thresholds.json"

PIPELINE = "realtime"
LEAD_SECONDS = 1.0  # silence before the clip, while the session connects
TAIL_SECONDS = 6.0  # silence after it, so the model finishes the last caption
TICK_SECONDS = RECV_TIMEOUT  # how often the app's reader thread wakes in silence


# --- audio -----------------------------------------------------------------

def clip_slices(path: Path) -> tuple[list[bytes], float]:
    """Cut a clip into the PCM slices live capture would send.

    The clip is fed in device reads of CHUNK frames, with silence before and
    after it. Returns the slices and the clip's own length in seconds.
    """
    audio, rate = sf.read(path, dtype="int16", always_2d=True)
    channels = audio.shape[1]

    def silence(seconds: float) -> np.ndarray:
        return np.zeros((int(rate * seconds), channels), dtype=np.int16)

    padded = np.concatenate([silence(LEAD_SECONDS), audio, silence(TAIL_SECONDS)])
    assembler = StreamAssembler(channels, rate)
    slices = []
    for i in range(0, len(padded) - CHUNK + 1, CHUNK):
        piece = assembler.feed(padded[i:i + CHUNK].tobytes())
        if piece is not None:
            slices.append(piece)
    return slices, len(audio) / rate


# --- sessions --------------------------------------------------------------

def cache_path(slices: list[bytes]) -> Path:
    h = hashlib.sha256(MODEL.encode())
    for piece in slices:
        h.update(piece)
    return CACHE_DIR / f"{h.hexdigest()}.json"


def record_session(api_key: str, slices: list[bytes]) -> dict:
    """Stream the slices at real-time pace and record the transcript events."""
    events, errors = [], []
    lock = threading.Lock()
    start = time.perf_counter()

    def on_event(kind: str, delta: str) -> None:
        with lock:
            events.append([round(time.perf_counter() - start, 3), kind, delta])

    engine = RealtimeEngine(api_key, lambda text: None, lambda text: None, on_event=on_event)
    try:
        for n, piece in enumerate(slices):
            try:
                engine.feed(piece)
            except InvalidKeyError:
                sys.exit("Invalid API key.")
            except Exception as e:
                errors.append(str(e))
            delay = start + (n + 1) * SLICE_SECONDS - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
    finally:
        engine.close()
    with lock:
        return {"events": list(events), "errors": errors}


def cached_translate(api_key: str | None, use_cache: bool, source: str) -> str | None:
    """translator.translate_text with its replies cached by model, prompt and line."""
    key = hashlib.sha256(json.dumps([TEXT_MODEL, TEXT_INSTRUCTIONS, source]).encode()).hexdigest()
    path = CACHE_DIR / f"text-{key}.json"
    if use_cache and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["text"]
    if not api_key:
        return None
    text = translate_text(api_key, source)
    if text is None:
        return None  # a failed request; leave it out of the cache so a rerun retries it
    CACHE_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps({"source": source, "text": text}, ensure_ascii=False), encoding="utf-8")
    return text


def rebuild_captions(session: dict, duration: float, translate: callable) -> tuple:
    """Replay recorded events through CaptionBuilder on the recorded clock.

    Returns the captions with the time each was finished, the filtered
    captions, the transcript lines sent to the text model, and the time the
    first caption text was shown.
    """
    now = [0.0]
    captions, filtered, first_shown, from_transcript = [], [], [], []

    def translate_and_note(source: str) -> str | None:
        text = translate(source)
        from_transcript.append({"source": source, "text": text})
        return text

    def on_partial(text: str) -> None:
        if text and not first_shown:
            first_shown.append(now[0])

    builder = CaptionBuilder(
        lambda text: captions.append({"text": text, "at": round(now[0], 2)}),
        on_partial, clock=lambda: now[0], on_filtered=filtered.append,
        translate=translate_and_note,
    )
    events = list(session["events"])
    t = 0.0
    while t <= duration + 3.0:
        while events and events[0][0] <= t:
            at, kind, delta = events.pop(0)
            now[0] = at
            if kind == "out":
                builder.add_output(delta)
            else:
                builder.add_input(delta)
        now[0] = t
        builder.tick()
        t += TICK_SECONDS
    builder.finish()
    if captions and not first_shown:
        first_shown.append(captions[0]["at"])
    return captions, filtered, from_transcript, (first_shown[0] if first_shown else None)


# --- running ---------------------------------------------------------------

def load_manifest(set_name: str, public_only: bool = False) -> list[dict]:
    rows = []
    for line in (CLIPS_DIR / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if set_name == "full" or row.get("smoke"):
                rows.append(row)
    private = CLIPS_DIR / "private" / "manifest.jsonl"
    if set_name == "full" and private.exists() and not public_only:
        for line in private.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                row["file"] = f"private/{row['file']}"
                rows.append(row)
    return rows


def resolve_expect(expect: str) -> str:
    # The app has no Skip English setting: English needs no caption.
    return "suppress" if expect == "skip_english" else expect


def run_clips(api_key: str | None, clips: list[dict], use_cache: bool, jobs: int) -> dict:
    counts = {"live": 0, "cached": 0, "billed_seconds": 0.0, "errors": 0}
    lock = threading.Lock()

    def run_one(clip: dict) -> dict:
        slices = clip["slices"]
        path = cache_path(slices)
        if use_cache and path.exists():
            session = json.loads(path.read_text(encoding="utf-8"))
            with lock:
                counts["cached"] += 1
        else:
            session = record_session(api_key, slices)
            with lock:
                counts["live"] += 1
                counts["billed_seconds"] += len(slices) * SLICE_SECONDS
                counts["errors"] += bool(session["errors"])
            if not session["errors"]:
                CACHE_DIR.mkdir(exist_ok=True)
                path.write_text(json.dumps(session, ensure_ascii=False), encoding="utf-8")
        duration = len(slices) * SLICE_SECONDS
        captions, filtered, from_transcript, first_shown = rebuild_captions(
            session, duration, lambda source: cached_translate(api_key, use_cache, source))
        clip_start, clip_end = LEAD_SECONDS, LEAD_SECONDS + clip["seconds"]
        print(".", end="", flush=True)
        return {
            "id": clip["id"],
            "category": clip["category"],
            "expect": resolve_expect(clip["expect"]),
            "language": clip.get("language"),
            "reference": clip.get("reference", ""),
            "captions": captions,
            "filtered": filtered,
            "from_transcript": from_transcript,
            "caption": " ".join(c["text"] for c in captions),
            # Seconds from the clip's first sound to the first caption text,
            # and from its last sound to the last finished caption.
            "first_text": None if first_shown is None else round(first_shown - clip_start, 2),
            "caption_done": round(captions[-1]["at"] - clip_end, 2) if captions else None,
            "source_transcript": "".join(d for _, kind, d in session["events"] if kind == "in").strip(),
            "errors": session["errors"],
        }

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(run_one, clips))
    print()
    return {"clips": rows, **counts}


# --- scoring ---------------------------------------------------------------

def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    return round(float(np.percentile(values, q)), 2)


def score(run: dict) -> dict:
    clips = run["clips"]
    suppress = [c for c in clips if c["expect"] == "suppress"]
    caption = [c for c in clips if c["expect"] == "caption"]
    first = [c["first_text"] for c in caption if c["first_text"] is not None]
    done = [c["caption_done"] for c in caption if c["caption_done"] is not None]

    summary = {
        "clips": len(clips),
        "false_caption_rate": _rate(sum(bool(c["caption"]) for c in suppress), len(suppress)),
        "false_caption_by_category": {
            cat: _rate(sum(bool(c["caption"]) for c in suppress if c["category"] == cat),
                       sum(c["category"] == cat for c in suppress))
            for cat in sorted({c["category"] for c in suppress})
        },
        "missed_caption_rate": _rate(sum(not c["caption"] for c in caption), len(caption)),
        "chrf": None,
        "first_text_p50": _pct(first, 50),
        "first_text_p95": _pct(first, 95),
        "caption_done_p50": _pct(done, 50),
        "caption_done_p95": _pct(done, 95),
        "errors": run["errors"],
    }
    if caption:
        chrf = CHRF()
        summary["chrf"] = round(chrf.corpus_score(
            [c["caption"] for c in caption], [[c["reference"] for c in caption]]).score, 2)
        for c in caption:
            c["chrf"] = round(chrf.sentence_score(c["caption"], [c["reference"]]).score, 2)
    return summary


# --- comparing and reporting -----------------------------------------------

def compare(results: dict, baseline_path: Path) -> list[str]:
    """Return a failure message for each metric that regressed past its threshold."""
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    thresholds = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
    failures = []
    for name, cur in results["pipelines"].items():
        base = baseline["pipelines"].get(name)
        if not base:
            continue
        cur, base = cur["summary"], base["summary"]
        for metric, limit in thresholds.items():
            if cur.get(metric) is None or base.get(metric) is None:
                continue
            higher_is_better = metric == "chrf"
            delta = cur[metric] - base[metric]
            if (-delta if higher_is_better else delta) > limit:
                failures.append(f"{name}: {metric} {base[metric]} -> {cur[metric]} (limit {limit})")
    return failures


def _fmt(v) -> str:
    return "n/a" if v is None else str(v)


def report_markdown(results: dict) -> str:
    cfg = results["config"]
    summary = results["pipelines"][PIPELINE]["summary"]
    lines = [
        f"# Eval run {cfg['timestamp']}",
        "",
        f"Set `{cfg['set']}`, model `{cfg['model']}`, commit `{cfg['commit']}`.",
        f"Live sessions {results['live_sessions']}, cached {results['cached_sessions']}, "
        f"billed audio {results['billed_seconds']:.0f} s, cost about ${results['cost_usd']:.3f}.",
        "",
        f"| Metric | {PIPELINE} |",
        "|---|---|",
    ]
    for m in ["false_caption_rate", "missed_caption_rate", "chrf", "first_text_p50",
              "first_text_p95", "caption_done_p50", "caption_done_p95", "errors"]:
        lines.append(f"| {m} | {_fmt(summary[m])} |")
    by_cat = summary["false_caption_by_category"]
    if by_cat:
        lines += ["", "False captions by category: "
                  + ", ".join(f"{cat} {_fmt(rate)}" for cat, rate in by_cat.items()) + "."]
    lines.append("")
    bad = [c for c in results["pipelines"][PIPELINE]["clips"]
           if (c["expect"] == "suppress") == bool(c["caption"])]
    if bad:
        lines += ["## Wrong outcomes", ""]
        for c in bad:
            what = f"captioned: {c['caption']!r}" if c["caption"] else "missed"
            if c["filtered"]:
                what += f" (filtered: {'; '.join(c['filtered'])!r})"
            lines.append(f"- `{c['id']}` ({c['expect']}) {what}")
        lines.append("")
    return "\n".join(lines)


def git_commit() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
        dirty = subprocess.run(["git", "diff", "--quiet", "HEAD"]).returncode != 0
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=["smoke", "full"], default="smoke")
    ap.add_argument("--max-cost", type=float, default=0.25, help="abort if the estimate exceeds this, in USD")
    ap.add_argument("--jobs", type=int, default=6, help="sessions to run at the same time")
    ap.add_argument("--dry-run", action="store_true", help="print the cost estimate and exit")
    ap.add_argument("--no-cache", action="store_true", help="open a live session for every clip")
    ap.add_argument("--public-only", action="store_true",
                    help="leave out clips/private/, as the committed baseline does")
    ap.add_argument("--compare", type=Path, help="baseline JSON; exit 1 on regression")
    ap.add_argument("--save-baseline", action="store_true",
                    help="also write evals/baseline-<set>.json")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    clips = load_manifest(args.set, args.public_only)
    for clip in clips:
        clip["slices"], clip["seconds"] = clip_slices(CLIPS_DIR / clip["file"])

    use_cache = not args.no_cache
    live = [c for c in clips if not (use_cache and cache_path(c["slices"]).exists())]
    seconds = sum(len(c["slices"]) * SLICE_SECONDS for c in live)
    cost = seconds / 60 * PRICE_PER_MINUTE
    print(f"{len(clips)} clips, {len(live)} need a live session")
    print(f"Estimate: {seconds:.0f} s of audio, about ${cost:.3f}")
    if args.dry_run:
        return
    if cost > args.max_cost:
        sys.exit(f"Estimate ${cost:.3f} exceeds --max-cost ${args.max_cost:.2f}")
    api_key = os.environ.get("OPENAI_API_KEY") or load_api_key()
    if live and not api_key:
        sys.exit("No API key: set OPENAI_API_KEY or save a key in the app")

    started = datetime.now()
    print(f"Running {PIPELINE} ", end="", flush=True)
    run = run_clips(api_key, clips, use_cache, args.jobs)
    for clip in run["clips"]:
        for message in clip["errors"]:
            print(f"error in {clip['id']}: {message}")
    results = {
        "config": {
            "timestamp": started.isoformat(timespec="seconds"),
            "set": args.set,
            "model": MODEL,
            "lead_seconds": LEAD_SECONDS,
            "tail_seconds": TAIL_SECONDS,
            "commit": git_commit(),
            "cache": use_cache,
        },
        "pipelines": {PIPELINE: {"summary": score(run), "clips": run["clips"]}},
        "live_sessions": run["live"],
        "cached_sessions": run["cached"],
        "billed_seconds": round(run["billed_seconds"], 1),
        "cost_usd": round(run["billed_seconds"] / 60 * PRICE_PER_MINUTE, 4),
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    stem = f"{started:%Y%m%d-%H%M%S}-{args.set}"
    json_text = json.dumps(results, ensure_ascii=False, indent=2)
    (RESULTS_DIR / f"{stem}.json").write_text(json_text, encoding="utf-8")
    md = report_markdown(results)
    (RESULTS_DIR / f"{stem}.md").write_text(md, encoding="utf-8")
    if args.save_baseline:
        (EVALS_DIR / f"baseline-{args.set}.json").write_text(json_text, encoding="utf-8")
        (EVALS_DIR / f"baseline-{args.set}.md").write_text(md, encoding="utf-8")
    print()
    print(md)
    print(f"Saved {RESULTS_DIR / stem}.json")

    if args.compare:
        failures = compare(results, args.compare)
        if failures:
            print("\nREGRESSIONS:")
            for f in failures:
                print(f"- {f}")
            sys.exit(1)
        print(f"\nNo regressions against {args.compare}")


if __name__ == "__main__":
    main()
