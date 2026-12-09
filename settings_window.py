"""
CS2 Real-time Voice Translator
Settings and control window — main GUI
"""

import tkinter as tk
from tkinter import ttk, messagebox
import queue
import threading
import logging
import time

from config_manager import load_settings, save_settings, load_api_key, save_api_key
from audio_capture import list_audio_devices, AudioCaptureThread
from translator import PRICE_PER_MINUTE, RealtimeEngine, TranslatorThread
from overlay import TranslationOverlay
from phrasebook import PHRASES, LanguageTracker
from version import __version__

# Audio slices (200 ms each) waiting to be sent. Kept small so captions stay
# current: when sending falls behind, the capture thread drops the oldest.
AUDIO_QUEUE_SIZE = 10


class _TkLogHandler(logging.Handler):
    """Logging handler that forwards records to a callback."""

    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def emit(self, record):
        try:
            self._callback(self.format(record))
        except Exception:
            pass


class SettingsWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f"CS2 Voice Translator v{__version__}")
        self.root.geometry("460x590")
        self.root.resizable(False, True)

        self.settings = load_settings()
        self.devices = []
        self.overlay = None
        self.capture_thread = None
        self.translator_thread = None
        self.stop_event = threading.Event()
        self.is_running = False

        self._build_ui()
        self._refresh_devices()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ─────────────────────────────────────────────

    def _build_ui(self):
        pad = {"padx": 12, "pady": 4}

        # ─ API Key ─
        ttk.Label(self.root, text="OpenAI API Key").pack(anchor="w", **pad)
        self.api_key_var = tk.StringVar(value=load_api_key())
        key_frame = ttk.Frame(self.root)
        key_frame.pack(fill="x", padx=12)
        self.api_key_entry = ttk.Entry(key_frame, textvariable=self.api_key_var, show="*")
        self.api_key_entry.pack(side="left", fill="x", expand=True)
        self.show_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            key_frame, text="Show", variable=self.show_key_var,
            command=self._toggle_key_visibility,
        ).pack(side="right", padx=(6, 0))

        # ─ Audio device ─
        ttk.Label(self.root, text="Audio Input Device").pack(anchor="w", **pad)
        device_frame = ttk.Frame(self.root)
        device_frame.pack(fill="x", padx=12)
        self.device_var = tk.StringVar()
        self.device_combo = ttk.Combobox(
            device_frame, textvariable=self.device_var, state="readonly", width=40,
        )
        self.device_combo.pack(side="left", fill="x", expand=True)
        ttk.Button(device_frame, text="Refresh", command=self._refresh_devices, width=8).pack(
            side="right", padx=(6, 0),
        )

        # ─ Cost ─
        ttk.Label(
            self.root,
            text=f"Costs about ${PRICE_PER_MINUTE * 60:.2f} per hour while translating, silence included.",
            foreground="gray",
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=12, pady=(8, 0))

        # ─ Callout phrases ─
        self.show_phrases_var = tk.BooleanVar(value=self.settings.get("show_phrases", True))
        ttk.Checkbutton(
            self.root, text="Show callouts to say back in a teammate's language",
            variable=self.show_phrases_var, command=self._toggle_phrases,
        ).pack(anchor="w", padx=12, pady=(8, 0))

        # ─ Start / Stop ─
        ttk.Separator(self.root).pack(fill="x", padx=12, pady=10)
        self.start_btn = ttk.Button(
            self.root, text="Start Translating", command=self._toggle,
        )
        self.start_btn.pack(pady=4)

        # ─ Status ─
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(
            self.root, textvariable=self.status_var, foreground="gray",
        )
        self.status_label.pack(pady=(0, 4))

        # ─ Log panel ─
        ttk.Label(self.root, text="Log").pack(anchor="w", padx=12)
        log_frame = ttk.Frame(self.root)
        log_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.log_text = tk.Text(
            log_frame,
            height=10,
            font=("Consolas", 9),
            bg="#1e1e1e",
            fg="#cccccc",
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#555",
        )
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.config(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.config(state=tk.DISABLED)

        # Color tags for log
        self.log_text.tag_configure("translation", foreground="#4ec9b0")
        self.log_text.tag_configure("filtered", foreground="#666666")
        self.log_text.tag_configure("error", foreground="#f44747")
        self.log_text.tag_configure("info", foreground="#cccccc")
        self.log_text.tag_configure("timestamp", foreground="#888888")

        # Set up logging to route into this panel
        self._setup_logging()

    # ── Logging ───────────────────────────────────────────────────────

    def _setup_logging(self):
        """Route Python logging into the log panel."""
        handler = _TkLogHandler(self._append_log)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

        # Keep the WebSocket library's own messages out of the panel
        logging.getLogger("websocket").setLevel(logging.WARNING)

    def _append_log(self, message: str):
        """Thread-safe: schedule log append on main thread."""
        self.root.after(0, self._write_log, message)

    def _write_log(self, message: str):
        """Write a log line to the panel with color coding."""
        self.log_text.config(state=tk.NORMAL)

        ts = time.strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{ts}] ", "timestamp")

        msg_lower = message.lower()
        if "translation:" in msg_lower:
            tag = "translation"
        elif "filtered" in msg_lower:
            tag = "filtered"
        elif "error" in msg_lower:
            tag = "error"
        else:
            tag = "info"

        self.log_text.insert(tk.END, message + "\n", tag)
        self.log_text.config(state=tk.DISABLED)
        self.log_text.see(tk.END)

    # ── Helpers ──────────────────────────────────────────────────────

    def _toggle_key_visibility(self):
        self.api_key_entry.config(show="" if self.show_key_var.get() else "*")

    def _refresh_devices(self):
        self.devices = list_audio_devices()
        names = [d["name"] for d in self.devices]
        self.device_combo["values"] = names if names else ["No input devices found"]

        saved_idx = self.settings.get("audio_device_index")
        saved_loopback = self.settings.get("audio_loopback", False)
        selected = False
        if saved_idx is not None:
            for i, d in enumerate(self.devices):
                if d["index"] == saved_idx and d["loopback"] == saved_loopback:
                    self.device_combo.current(i)
                    selected = True
                    break
        if not selected and self.devices:
            self.device_combo.current(0)

    def _selected_device(self) -> dict | None:
        idx = self.device_combo.current()
        if idx < 0 or idx >= len(self.devices):
            return None
        return self.devices[idx]

    # ── Start / Stop ─────────────────────────────────────────────────

    def _toggle(self):
        if self.is_running:
            self._stop()
        else:
            self._start()

    def _toggle_phrases(self):
        self.settings["show_phrases"] = self.show_phrases_var.get()
        try:
            save_settings(self.settings)
        except OSError as e:
            logging.error("Could not save settings: %s", e)
        if self.overlay:
            self.overlay.set_phrases_visible(self.show_phrases_var.get())

    def _phrases_clicked(self, visible: bool):
        """The callouts were hidden or shown by a click on the overlay."""
        self.show_phrases_var.set(visible)
        self.settings["show_phrases"] = visible
        try:
            save_settings(self.settings)
        except OSError as e:
            logging.error("Could not save settings: %s", e)

    def _start(self):
        api_key = self.api_key_var.get().strip()
        if not api_key:
            messagebox.showwarning("Missing API Key", "Please enter your OpenAI API key.")
            return

        device = self._selected_device()
        if not device:
            messagebox.showwarning("No Audio Device", "No audio input devices found.")
            return

        # Persist settings. A failure here must not block translation.
        save_api_key(api_key)
        self.settings["audio_device_index"] = device["index"]
        self.settings["audio_loopback"] = device["loopback"]
        try:
            save_settings(self.settings)
        except OSError as e:
            logging.error("Could not save settings: %s", e)

        # Each session gets its own stop event, queue and overlay. Threads from
        # a stopped session may still be closing their connection; they hold the
        # old, set event, so they exit and cannot feed the new session.
        stop_event = threading.Event()
        audio_queue = queue.Queue(maxsize=AUDIO_QUEUE_SIZE)
        overlay = TranslationOverlay(self.root, self.settings, self._phrases_clicked)
        self.stop_event = stop_event
        self.overlay = overlay

        def post(callback, *args):
            """Run callback on the Tk thread while this session is current.

            self.overlay changes only on the Tk thread, so the check inside
            run_if_current is exact. The early check skips root.after() once
            the session is over, when the window may already be destroyed.
            """
            def run_if_current():
                if self.overlay is overlay:
                    callback(*args)

            if self.overlay is overlay:
                self.root.after(0, run_if_current)

        def on_error(message):
            post(self._show_error, message)

        tracker = LanguageTracker()

        def show_language(language):
            if language:
                logging.info("Heard %s", PHRASES[language][0])
            overlay.set_language(language)  # None: what was heard turned out not to be it

        def on_event(kind, delta):
            if kind != "in":
                return
            # Transcript text means speech was heard, even if it gets no caption.
            post(overlay.heard)
            if tracker.add(delta):  # only this, the engine's thread, uses the tracker
                post(show_language, tracker.language)

        self.capture_thread = AudioCaptureThread(
            device_index=device["index"],
            output_queue=audio_queue,
            stop_event=stop_event,
            on_error=on_error,
            loopback=device["loopback"],
            device_channels=device["channels"],
            device_rate=device["default_rate"],
        )
        self.translator_thread = TranslatorThread(
            engine=RealtimeEngine(
                api_key,
                on_caption=lambda text: post(overlay.add_caption, text),
                on_partial=lambda text: post(overlay.set_partial, text),
                on_event=on_event,
            ),
            input_queue=audio_queue,
            on_error=on_error,
            stop_event=stop_event,
        )

        self.capture_thread.start()
        self.translator_thread.start()

        self.is_running = True
        self.start_btn.config(text="Stop Translating")
        self.status_var.set("Translating...")
        self.status_label.config(foreground="green")

    def _stop(self):
        self.stop_event.set()
        if self.overlay:
            self.overlay.destroy()
            self.overlay = None
        self.is_running = False
        self.start_btn.config(text="Start Translating")
        self.status_var.set("Stopped")
        self.status_label.config(foreground="gray")

    def _show_error(self, message: str):
        self.status_var.set(f"Error: {message}")
        self.status_label.config(foreground="red")
        logging.error(message)

    def _on_close(self):
        if self.is_running:
            self._stop()
        self.root.destroy()

    # ── Main loop ────────────────────────────────────────────────────

    def run(self):
        self.root.mainloop()
