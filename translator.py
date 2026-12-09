"""
CS2 Real-time Voice Translator
Streaming translation over OpenAI's realtime translation WebSocket
"""

import base64
import json
import logging
import queue
import re
import threading
import time
import urllib.request
from collections import deque

import websocket

logger = logging.getLogger(__name__)

MODEL = "gpt-realtime-translate"
PRICE_PER_MINUTE = 0.034  # USD, billed for all audio sent, silence included
URL = f"wss://api.openai.com/v1/realtime/translations?model={MODEL}"
CONNECT_TIMEOUT = 10.0  # seconds
RECV_TIMEOUT = 1.0      # how often the reader wakes to finish a paused caption
CLOSE_WAIT = 2.0        # seconds to wait for the server to drain on close
RETRY_MIN = 1.0         # seconds before the first reconnect attempt
RETRY_MAX = 30.0
# A session that ends sooner than this counts as a failed attempt, so a server
# that accepts and then drops each session is retried with a growing delay.
HEALTHY_SECONDS = 10.0

# The API has no "sentence finished" event, so captions are cut here.
SENTENCE_END = ".?!。？！"
PAUSE_SECONDS = 2.0     # no new text for this long ends the caption
MAX_CAPTION_CHARS = 200
# Real translations come with source-language transcript text, which arrives
# shortly before or during the caption. Text with no transcript near it is
# invented.
SUPPORT_SECONDS = 8.0
# A caption that ends with no transcript waits this long after its last word,
# or until the next caption starts: a transcript that trails it can still show
# that it was English.
HOLD_SECONDS = 3.0
# The transcript sometimes stops for a minute or more while the translation
# carries on. A caption with no transcript is dropped; a separate one after it,
# within this long, means the transcript has stalled. Captions that start
# within this long of the last one shown that way are shown without it.
STALL_SECONDS = 30.0
# On some audio the transcript comes and goes all session. Once it has stalled,
# a caption with no transcript within this long of the last one is shown from
# the first line, or every new gap would cost a line or two.
STALL_MEMORY_SECONDS = 180.0
# The transcript of a caption shown without one can still turn up this much
# later. It is not sent to the text model, or the line would be captioned twice.
ECHO_SECONDS = 15.0
TAIL_SECONDS = 6.0  # a transcript can trail its caption by this long
# The model sometimes transcribes a short line and never translates it. After
# this long with no translation, the transcript goes to a text model instead.
UNTRANSLATED_SECONDS = 3.0
TEXT_MODEL = "gpt-6-luna"
TEXT_URL = "https://api.openai.com/v1/responses"
TEXT_TIMEOUT = 5.0
TEXT_INSTRUCTIONS = (
    "Translate this line of Counter-Strike 2 team voice chat into English. It is a "
    "speech transcript and may contain errors. Use the game's terms: bomb, site, smoke, "
    "flash, molotov, rush, rotate, eco, save. In Chinese, 包 is the bomb. Reply with the "
    "English translation only. If the line is already English or means nothing, reply "
    "with nothing."
)
# Audio kept while a session is connecting, so the first words are not lost.
PENDING_SLICES = 25  # 5 s


# Lines speech models invent over silence and noise
HALLUCINATIONS = {
    "thank you for watching",
    "thanks for watching",
    "thank you for listening",
    "thanks for listening",
    "please subscribe",
    "like and subscribe",
    "see you next time",
    "see you in the next video",
    "bye bye",
    "you",
    "the end",
}


def is_hallucination(text: str) -> bool:
    """Check if a caption is a known invented line or has no words in it."""
    if not any(ch.isalnum() for ch in text):
        return True
    return text.lower().strip().rstrip(".!,") in HALLUCINATIONS


class InvalidKeyError(Exception):
    """OpenAI refused the API key."""


# Short, common English words. A source transcript made of these is English
# speech, which needs no caption. Words that are also common in Spanish,
# Italian, Portuguese, French or German (a, as, come, do, he, in, me, no, on,
# so, was, will...) are left out, or real lines in those languages would be
# dropped as English.
COMMON_ENGLISH = set("""
about all and are at back be been by can could did don't down for from get go
going good got had has have help here him his how i'm if is it it's just know
let's like look my need nice not now of off ok okay one or our out right see
she some stop take that the them then there they this to up us wait we well
what when where who why with yeah yes you your
""".split())


def is_english(source: str, caption: str) -> bool:
    """Check if the source transcript shows the speech was already English."""
    words = re.findall(r"[a-z']+", source.lower())
    if not words or not source.isascii():
        return False
    common = sum(word in COMMON_ENGLISH for word in words)
    # Every word, or the share of small words a full English sentence has.
    # A few of them also exist in other languages, so short lines need all.
    if common == len(words) or (len(words) >= 5 and common >= 0.3 * len(words)):
        return True
    # The "translation" repeats the transcript word for word.
    caption_words = set(re.findall(r"[a-z']+", caption.lower()))
    return sum(word in caption_words for word in words) >= 0.8 * len(words)


def repeats_source(source: str, caption: str) -> bool:
    """Check if a caption so far only repeats words of an ASCII source transcript.

    A caption that is still growing trails its transcript, so is_english's
    word-for-word test cannot see yet that English is being repeated.
    """
    if not source.isascii():
        return False
    source_words = set(re.findall(r"[a-z']+", source.lower()))
    caption_words = re.findall(r"[a-z']+", caption.lower())
    return bool(caption_words) and all(word in source_words for word in caption_words)


def translate_text(api_key: str, text: str) -> str | None:
    """Translate one transcript line to English with a text model.

    Returns "" if the model has nothing to say, and None if the request fails.
    """
    body = json.dumps({
        "model": TEXT_MODEL,
        "instructions": TEXT_INSTRUCTIONS,
        "input": text,
        "max_output_tokens": 64,
        "reasoning": {"effort": "none"},
        "store": False,
    }).encode()
    request = urllib.request.Request(TEXT_URL, data=body, headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=TEXT_TIMEOUT) as response:
            reply = json.load(response)
    except (OSError, ValueError) as e:
        logger.warning("Could not translate a transcript line (%s)", type(e).__name__)
        return None
    parts = [
        part.get("text", "")
        for item in reply.get("output", []) if item.get("type") == "message"
        for part in item.get("content", []) if part.get("type") == "output_text"
    ]
    return "".join(parts).strip()


class CaptionBuilder:
    """Turns a stream of translated text deltas into captions.

    on_partial gets the caption so far each time it grows, and "" when it
    is dropped. on_caption gets each finished caption. translate, if given,
    turns a source transcript line into English; it is used for speech the
    model transcribed but did not translate. Not thread-safe: one reader
    thread owns it.
    """

    def __init__(self, on_caption: callable, on_partial: callable, clock=time.monotonic,
                 on_filtered: callable = None, translate: callable = None,
                 run: callable = None):
        self.on_caption = on_caption
        self.on_partial = on_partial
        self.on_filtered = on_filtered  # told each dropped caption; the evals use it
        self.translate = translate
        # Runs the text-model call. The app passes one that starts a thread, so
        # the reader keeps receiving meanwhile; the default runs it in place.
        self.run = run or (lambda work: work())
        self.clock = clock
        self.text = ""
        self.started = 0.0
        self.last_output = float("-inf")
        self.inputs = deque()  # (time, delta) of recent source transcript text
        self.untranslated = ""  # transcript text the model has not answered
        # Time of the last transcript text sent to the text model. Model output
        # with no newer transcript is a late answer to the same line.
        self.answered_at = float("-inf")
        # Captions that ended with no transcript and are waiting for one:
        # (text, time started, time of the last word, time ended).
        self.waiting = deque()
        # (start, last word) of the captions dropped for having no transcript.
        # A separate caption after them is the sign of a stalled transcript.
        self.unbacked = None
        self.stalled_at = float("-inf")  # when a caption was last shown without one
        self.stall_seen = float("-inf")  # the same, but fresh transcript does not clear it
        # Transcript text up to this time belongs to a caption already decided.
        self.tail_until = float("-inf")
        self.echo_until = float("-inf")  # see ECHO_SECONDS
        self.shown = ""

    def _show(self, text: str) -> None:
        if text != self.shown:
            self.shown = text
            self.on_partial(text)

    def _show_partial(self) -> None:
        """Show the caption so far, unless it is already known to be dropped."""
        text = self.text.strip()
        source = self._source()
        dropped = self._answered() or is_english(source, text) or repeats_source(source, text)
        # With the transcript stalled there is nothing to test the caption against.
        if (self._supported() and not dropped) or (not self._supported() and self._stalled()):
            self._show(text)
        elif self.shown:
            self._show("")  # more transcript arrived and it turned out to be English

    def _source(self, started: float = None) -> str:
        """Source transcript text from around a caption (the current one by default)."""
        since = (self.started if started is None else started) - SUPPORT_SECONDS
        return "".join(delta for at, delta in self.inputs if at >= since).strip()

    def _supported(self, started: float = None) -> bool:
        since = (self.started if started is None else started) - SUPPORT_SECONDS
        return bool(self.inputs) and self.inputs[-1][0] >= since

    def _stalled(self, started: float = None) -> bool:
        """The transcript had stopped when this caption began.

        Measured from the caption's start, so a line that begins during a
        stall is not dropped for taking a while to say.
        """
        started = self.started if started is None else started
        return (started - self.stalled_at <= STALL_SECONDS
                or started - self.stall_seen <= STALL_MEMORY_SECONDS)

    def _answered(self) -> bool:
        """The text model already captioned the transcript this caption rests on."""
        return bool(self.inputs) and self.inputs[-1][0] <= self.answered_at

    def _drop(self, why: str, text: str) -> None:
        logger.info("Filtered %s: %s", why, text)
        if self.on_filtered:
            self.on_filtered(text)
        if not self.text:  # a later caption may already be showing
            self._show("")

    def _emit(self, label: str, text: str) -> None:
        logger.info("%s: %s", label, text)
        self.shown = ""  # the caption replaces the partial line
        self.on_caption(text)

    def add_input(self, delta: str = "") -> None:
        """Add source-language transcript text."""
        now = self.clock()
        while self.inputs and self.inputs[0][0] < now - 60:
            self.inputs.popleft()
        # The transcript trails the translation, so text that carries on a
        # sentence already under way is the end of a line that has its caption.
        # Only a recent caption counts: an unfinished line the model never
        # translated must not stop the next line from reaching the text model.
        tail = False
        if now - self.last_output <= TAIL_SECONDS:
            recent = "".join(d for t, d in self.inputs if t >= now - TAIL_SECONDS).rstrip()
            tail = bool(recent) and recent[-1] not in SENTENCE_END
        # So is the late transcript of a caption that ended without one.
        tail = tail or bool(self.waiting) or now <= self.tail_until
        if not tail and delta.strip():
            # Fresh transcript: it is working, so the next caption without one
            # is an invented line again, not a stalled transcript.
            self.unbacked = None
            self.stalled_at = float("-inf")
        self.inputs.append((now, delta))
        # Text that starts while the model is quiet may never be translated.
        quiet = not self.text and now - self.last_output > PAUSE_SECONDS
        if self.untranslated or (quiet and not tail and now > self.echo_until):
            self.untranslated += delta
        if self.text:
            self._show_partial()

    def add_output(self, delta: str) -> None:
        now = self.clock()
        if self.text and now - self.last_output > PAUSE_SECONDS:
            self._cut()
        if not self.text:
            # Decide the captions before this one first: transcript from here
            # on belongs to this one, and captions must come out in order.
            self._settle(flush=True)
            self.started = now
        self.untranslated = ""
        self.text += delta
        self.last_output = now
        self._show_partial()
        stripped = self.text.rstrip()
        ended = stripped and stripped[-1] in SENTENCE_END
        too_long = len(self.text) >= MAX_CAPTION_CHARS and delta.startswith(" ")
        if ended or too_long:
            self._cut()

    def tick(self) -> None:
        """Finish the caption if the speaker has paused. Call it regularly."""
        now = self.clock()
        if self.text and now - self.last_output > PAUSE_SECONDS:
            self._cut()
        self._settle()
        if self.untranslated and now - self.inputs[-1][0] > UNTRANSLATED_SECONDS:
            self._translate_transcript()

    def finish(self) -> None:
        """End the caption being spoken and decide every caption still waiting."""
        self._cut()
        self._settle(flush=True)

    def _cut(self) -> None:
        """End the caption being spoken."""
        text, self.text = self.text.strip(), ""
        if not text:
            return
        now = self.clock()
        if is_hallucination(text):
            self._drop("hallucination", text)
        elif self._supported():
            self._decide(text, self.started)
        else:
            # Even in a stall it waits: a transcript may yet show it was English.
            # Its text stays on screen as the partial line meanwhile.
            self.waiting.append((text, self.started, self.last_output, now))

    def _decide(self, text: str, started: float) -> None:
        """Show or drop a caption that has a transcript."""
        # The transcript is working, so whatever had none before was invented.
        self.unbacked = None
        self.stalled_at = float("-inf")
        if self._answered():
            self._drop("already translated", text)
        elif is_english(self._source(started), text):
            self._drop("English", text)
        else:
            self._emit("Translation", text)

    def _settle(self, flush: bool = False) -> None:
        """Decide the captions that ended with no transcript."""
        now = self.clock()
        while self.waiting:
            text, started, spoken, ended = self.waiting[0]
            # Transcript that came after the caption ended. It can show the
            # speech was English, but not that the caption was real: it may
            # belong to the next line.
            late = "".join(delta for at, delta in self.inputs if at >= ended).strip()
            if not flush:
                ready = spoken + HOLD_SECONDS
                if late:  # give it a moment to finish
                    ready = max(ready, min(self.inputs[-1][0] + 1.0, spoken + 2 * HOLD_SECONDS))
                if now < ready:
                    return
            self.waiting.popleft()
            if late and is_english(late, text):
                self._drop("English", text)
                continue
            if not late and self._answered() and started - self.answered_at <= 2 * SUPPORT_SECONDS:
                # The model's own late answer to a line the text model captioned.
                self._drop("already translated", text)
                continue
            # One caption with no transcript is taken for an invented line,
            # and so is the next sentence of the same utterance. A separate
            # caption after it, or text that keeps coming, is a stalled
            # transcript: real speech.
            first = self.unbacked
            if first and spoken - first[1] > STALL_SECONDS:
                first = None
            separate = first and (
                started - first[1] >= PAUSE_SECONDS or spoken - first[0] >= SUPPORT_SECONDS)
            if separate or self._stalled(started):
                self.unbacked = None
                self.stalled_at = self.stall_seen = now
                self.tail_until = max(self.tail_until, spoken + TAIL_SECONDS)
                self.echo_until = max(self.echo_until, spoken + ECHO_SECONDS)
                self._emit("Translation (no transcript)", text)
                continue
            self._drop("hallucination", text)
            if late:
                # The transcript works. Leave the line to the text model, as
                # for any transcript the model gave no translation for.
                self.unbacked = None
                self.untranslated = late
            else:
                self.unbacked = (first[0] if first else started, spoken)

    def _translate_transcript(self) -> None:
        """Caption speech the model transcribed and then gave no translation for."""
        source, self.untranslated = self.untranslated.strip(), ""
        if not source or not self.translate:
            return
        if is_english(source, ""):
            # The model often sends no translation for English. Say so in the
            # log, or a stretch of English looks like the app has stopped.
            logger.info("Filtered English: %s", source)
            return
        self.answered_at = self.inputs[-1][0]
        translate, on_caption = self.translate, self.on_caption

        def work() -> None:
            text = translate(source)
            if not text or is_hallucination(text) or is_english(source, text):
                return
            logger.info("Translation (from the transcript): %s", text)
            on_caption(text)

        self.run(work)


class RealtimeEngine:
    """Streams audio to gpt-realtime-translate for the whole session.

    feed() never waits for the network to connect: while there is no open
    session it keeps the last few seconds of audio and a background thread
    connects. A session that
    ends early (the server closes each one after an hour) is replaced the
    same way, with a growing delay between failed attempts.

    The model detects the spoken language itself and takes no prompt, so
    there is no source-language or vocabulary setting to pass.
    """

    def __init__(self, api_key: str, on_caption: callable, on_partial: callable,
                 on_event: callable = None):
        self._api_key = api_key
        # Told ("in" | "out", delta) for each transcript delta. The evals record
        # them, and the app shows that speech is being heard.
        self._on_event = on_event
        self._on_caption = on_caption
        self._on_partial = on_partial
        self._lock = threading.Lock()
        self._ws = None
        self._pending = deque(maxlen=PENDING_SLICES)
        self._thread = None
        self._error = None
        self._closing = False
        self._closed = threading.Event()
        self._retry_delay = RETRY_MIN
        self._next_attempt = 0.0

    def feed(self, pcm: bytes) -> None:
        """Send one slice of 24 kHz mono PCM16. Raises what the session reported."""
        self._pending.append(pcm)
        with self._lock:
            error, self._error = self._error, None
            ws = self._ws
        if error:
            raise error
        if ws is None:
            self._start_session()
            return
        try:
            while self._pending:
                ws.send(json.dumps({
                    "type": "session.input_audio_buffer.append",
                    "audio": base64.b64encode(self._pending[0]).decode("ascii"),
                }))
                self._pending.popleft()
        except websocket.WebSocketTimeoutException:
            # Part of a frame may be on the wire, so the stream is broken. Drop
            # the connection; the reader reconnects and the slice is sent again.
            try:
                ws.shutdown()
            except (websocket.WebSocketException, OSError):
                pass
        except (websocket.WebSocketException, OSError):
            # The reader thread sees the same failure and ends the session.
            pass

    def close(self) -> None:
        """Ask the server to finish, wait briefly for its last output, then close."""
        with self._lock:
            self._closing = True
            ws = self._ws
        if ws is None:
            return
        try:
            ws.send(json.dumps({"type": "session.close"}))
            self._closed.wait(CLOSE_WAIT)
        except (websocket.WebSocketException, OSError):
            pass
        try:
            ws.close()
        except (websocket.WebSocketException, OSError):
            pass
        thread = self._thread
        if thread is not None:
            thread.join(CLOSE_WAIT)

    # ── Session thread ───────────────────────────────────────────────

    def _start_session(self) -> None:
        with self._lock:
            busy = self._thread is not None and self._thread.is_alive()
            if busy or self._closing or time.monotonic() < self._next_attempt:
                return
            self._thread = threading.Thread(target=self._run_session, daemon=True)
            self._thread.start()

    def _run_session(self) -> None:
        try:
            ws = self._connect()
        except Exception as e:
            with self._lock:
                self._error = e
                self._next_attempt = time.monotonic() + self._retry_delay
                self._retry_delay = min(self._retry_delay * 2, RETRY_MAX)
            return

        builder = CaptionBuilder(
            self._on_caption, self._on_partial,
            translate=lambda text: translate_text(self._api_key, text),
            run=lambda work: threading.Thread(target=work, daemon=True).start(),
        )
        with self._lock:
            self._closed.clear()
            self._ws = ws
            closing = self._closing
        opened = time.monotonic()
        if closing:
            ws.close()
            return
        logger.info("Realtime translation session started")
        try:
            self._read(ws, builder)
        except (websocket.WebSocketException, OSError, ValueError) as e:
            if not self._closing:
                logger.warning("Realtime session ended (%s); reconnecting", type(e).__name__)
        finally:
            builder.finish()
            with self._lock:
                self._ws = None
                now = time.monotonic()
                if now - opened >= HEALTHY_SECONDS:
                    self._retry_delay = RETRY_MIN
                self._next_attempt = now + self._retry_delay
                self._retry_delay = min(self._retry_delay * 2, RETRY_MAX)
            self._closed.set()
            try:
                ws.close()
            except (websocket.WebSocketException, OSError):
                pass

    def _connect(self):
        try:
            ws = websocket.create_connection(
                URL,
                header=[f"Authorization: Bearer {self._api_key}"],
                timeout=CONNECT_TIMEOUT,
            )
        except websocket.WebSocketBadStatusException as e:
            if e.status_code == 401:
                raise InvalidKeyError() from None
            # Keep only the status: the exception text can echo response headers.
            raise ConnectionError(f"OpenAI refused the realtime session (HTTP {e.status_code})") from None
        except (websocket.WebSocketException, OSError) as e:
            raise ConnectionError(f"Could not reach OpenAI: {type(e).__name__}") from None
        ws.settimeout(RECV_TIMEOUT)
        ws.send(json.dumps({"type": "session.update", "session": {"audio": {
            # The source transcript is what tells real captions from invented ones.
            "input": {"transcription": {"model": "gpt-realtime-whisper"}},
            "output": {"language": "en"},
        }}}))
        return ws

    def _read(self, ws, builder: CaptionBuilder) -> None:
        while True:
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                builder.tick()
                continue
            if not raw:
                raise websocket.WebSocketConnectionClosedException("closed by server")
            event = json.loads(raw)
            kind = event.get("type")
            if kind == "session.output_transcript.delta":
                builder.add_output(event.get("delta", ""))
                if self._on_event:
                    self._on_event("out", event.get("delta", ""))
            elif kind == "session.input_transcript.delta":
                builder.add_input(event.get("delta", ""))
                if self._on_event:
                    self._on_event("in", event.get("delta", ""))
            elif kind == "session.closed":
                return
            elif kind == "error":
                message = (event.get("error") or {}).get("message", "unknown error")
                with self._lock:
                    self._error = RuntimeError(f"OpenAI realtime error: {message}")
            # The translated speech (session.output_audio.delta) is not used.
            builder.tick()


class TranslatorThread(threading.Thread):
    """Daemon thread that feeds audio slices from the queue to the engine."""

    def __init__(
        self,
        engine: RealtimeEngine,
        input_queue: queue.Queue,
        on_error: callable,
        stop_event: threading.Event,
    ):
        super().__init__(daemon=True)
        self.engine = engine
        self.input_queue = input_queue
        self.on_error = on_error
        self.stop_event = stop_event

    def run(self):
        try:
            self._run()
        finally:
            self.engine.close()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                audio = self.input_queue.get(timeout=1)
            except queue.Empty:
                continue

            try:
                self.engine.feed(audio)
            except InvalidKeyError:
                self.on_error("Invalid API key. Please check your OpenAI API key.")
                self.stop_event.set()
                return
            except Exception as e:
                self.on_error(f"Translation error: {e}")
