"""
CS2 Real-time Voice Translator
Overlay window for displaying captions
"""

import tkinter as tk
import tkinter.font as tkfont
from collections import deque
import time

from phrasebook import PHRASES

FADE_STEPS = 8
FADE_STEP_MS = 30  # a fade takes about a quarter of a second
QUIET_MS = 1500  # how long after the last heard speech the activity mark stays


class TranslationOverlay:
    def __init__(self, parent, settings: dict, on_phrases_toggled: callable = None):
        """Initialize the overlay as a Toplevel window."""
        self.root = tk.Toplevel(parent)
        self.settings = settings
        self.language = None  # phrasebook language being spoken, if any
        self.phrases_visible = settings.get("show_phrases", True)
        self.on_phrases_toggled = on_phrases_toggled  # told when a click changes it
        self.captions = deque(maxlen=settings.get("max_captions", 5))
        self.partial = ""  # caption still being spoken, shown below the others
        self.leaving = ""  # a dropped partial caption while it fades out
        self.settling = False  # the newest caption is fading to its final colours
        self.started = False  # some caption text has been shown
        self._fades = {}  # tag -> id of its scheduled fade step
        self.hearing = False  # speech is being heard; shown when no caption is
        self._quiet_job = None

        max_captions = settings.get("max_captions", 5)
        alpha = settings.get("overlay_alpha", 0.8)
        font_family = settings.get("font_family", "Segoe UI")
        font_size = settings.get("font_size", 11)
        text_color = settings.get("text_color", "#00FF00")
        timestamp_color = settings.get("timestamp_color", "#FFD700")
        bg_color = settings.get("background_color", "black")

        # Window setup
        self.root.title("CS2 Translation Overlay")
        # No title bar: the window is moved by dragging anywhere on it and
        # resized from the corner grip, and it closes with the session.
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg=bg_color)

        # Make window draggable
        self.root.bind("<Button-1>", self._start_move)
        self.root.bind("<B1-Motion>", self._on_move)

        # Caption display
        self.text_widget = tk.Text(
            self.root,
            font=(font_family, font_size, "bold"),
            bg=bg_color,
            fg=text_color,
            wrap=tk.WORD,
            height=max_captions,
            width=70,
            relief=tk.FLAT,
            padx=15,
            pady=10,
            borderwidth=0,
            highlightthickness=0,
        )
        self.text_widget.pack(expand=True, fill=tk.BOTH)
        self.text_widget.config(state=tk.DISABLED, cursor="fleur")
        # Drop the Text class bindings so a drag moves the window instead of
        # selecting caption text.
        self.text_widget.bindtags((self.text_widget, self.root, "all"))

        grip = tk.Label(
            self.root, text="◢", font=(font_family, 9),
            bg=bg_color, fg="#555555", cursor="size_nw_se",
        )
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<Button-1>", self._start_resize)
        grip.bind("<B1-Motion>", self._on_resize)

        self.text_color = text_color
        self.timestamp_color = timestamp_color
        self.bg_color = bg_color
        # A caption still being spoken is dimmer than a finished one.
        self.dim_color = self._blend(text_color, bg_color, 0.4)
        self.text_widget.tag_configure("timestamp", foreground=timestamp_color)
        self.text_widget.tag_configure("text", foreground=text_color)
        self.text_widget.tag_configure("partial", foreground=self.dim_color)
        # The idle line is fainter still, and brightens while speech is heard.
        self.faint_color = self._blend(text_color, bg_color, 0.7)
        self.text_widget.tag_configure("hint", foreground=self.faint_color)
        # The newest caption, while it settles
        self.text_widget.tag_configure("new_timestamp", foreground=timestamp_color)
        self.text_widget.tag_configure("new_text", foreground=text_color)

        self._position_window()
        self._drag_data = {"x": 0, "y": 0}
        self._add_initial_message()
        self.phrases = PhrasePanel(self.root, settings, self.dim_color, self._click_phrases)
        # A row above the captions, there once a language is heard: click its
        # label to hide or show the callouts. The game has the keyboard, so
        # this is done by mouse. It has its own row so it never covers a caption.
        self.phrases_bar = tk.Frame(self.root, bg=bg_color)
        self.phrases_button = tk.Label(
            self.phrases_bar, font=(font_family, 9), bg=bg_color, fg=self.dim_color,
            cursor="hand2",
        )
        self.phrases_button.pack(side=tk.RIGHT, padx=6)
        self.phrases_button.bind("<Button-1>", self._click_phrases)
        # A press that moves a little must not drag the window.
        self.phrases_button.bind("<B1-Motion>", lambda event: "break")

    def _position_window(self):
        """Position the window at bottom center of screen."""
        self.root.update_idletasks()
        w = self.settings.get("window_width", 500)
        h = self.settings.get("window_height", 150)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = (screen_w - w) // 2
        y = screen_h - h - 100
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _add_initial_message(self):
        self.text_widget.config(state=tk.NORMAL)
        self.text_widget.insert(tk.END, "CS2 Translation Overlay Ready\n", "text")
        self.text_widget.insert(tk.END, "Waiting for voice chat...\n", "text")
        self.text_widget.insert(tk.END, "Drag to move, drag the corner to resize", "text")
        self.text_widget.config(state=tk.DISABLED)

    def _start_move(self, event):
        # Screen coordinates: event.x is relative to whichever child was clicked.
        self._drag_data["x"] = event.x_root - self.root.winfo_x()
        self._drag_data["y"] = event.y_root - self.root.winfo_y()

    def _on_move(self, event):
        x = event.x_root - self._drag_data["x"]
        y = event.y_root - self._drag_data["y"]
        self.root.geometry(f"+{x}+{y}")

    def _start_resize(self, event):
        self._resize_data = (
            event.x_root, event.y_root,
            self.root.winfo_width(), self.root.winfo_height(),
        )
        return "break"  # keep the window's move binding from firing too

    def _on_resize(self, event):
        x0, y0, w0, h0 = self._resize_data
        w = max(200, w0 + event.x_root - x0)
        h = max(60, h0 + event.y_root - y0)
        self.root.geometry(f"{w}x{h}")
        return "break"

    def _blend(self, start: str, end: str, amount: float) -> str:
        """The colour that is `amount` of the way from start to end."""
        a, b = self.root.winfo_rgb(start), self.root.winfo_rgb(end)
        return "#" + "".join(f"{int(x + (y - x) * amount) >> 8:02x}" for x, y in zip(a, b))

    def _fade(self, tag: str, start: str, end: str, done: callable = None):
        """Move a tag's colour from start to end in steps, then call done."""
        self._cancel_fade(tag)

        def step(n: int):
            self.text_widget.tag_configure(tag, foreground=self._blend(start, end, n / FADE_STEPS))
            if n < FADE_STEPS:
                self._fades[tag] = self.root.after(FADE_STEP_MS, step, n + 1)
            else:
                self._fades.pop(tag, None)
                if done:
                    done()

        step(0)

    def _cancel_fade(self, tag: str):
        job = self._fades.pop(tag, None)
        if job is not None:
            self.root.after_cancel(job)

    def add_caption(self, text: str):
        """Add a new caption to the display (must be called from main thread)."""
        timestamp = time.strftime("%H:%M:%S")
        was_partial = bool(self.partial)
        self.captions.append({"timestamp": timestamp, "text": text})
        self.partial = ""
        self.leaving = ""
        self.started = True
        self.settling = True
        self._cancel_fade("partial")
        # The line it grew from brightens in place; its timestamp fades in.
        self._fade("new_text", self.dim_color if was_partial else self.bg_color,
                   self.text_color, done=self._settled)
        self._fade("new_timestamp", self.bg_color, self.timestamp_color)
        self._update_display()

    def _settled(self):
        self.settling = False
        self._update_display()

    def set_partial(self, text: str):
        """Show a caption that is still growing; "" removes it (main thread only)."""
        if text == self.partial:
            return
        old, self.partial = self.partial, text
        if text:
            self.started = True
            if not old:
                self.leaving = ""
                self._fade("partial", self.bg_color, self.dim_color)
        else:
            # Dropped: let it fade out instead of vanishing.
            self.leaving = old
            self._fade("partial", self.dim_color, self.bg_color, done=self._left)
        self._update_display()

    def _left(self):
        self.leaving = ""
        self._update_display()

    def heard(self):
        """Mark that speech is being heard, captioned or not (main thread only).

        Speech that gets no caption, such as English, would otherwise leave
        the overlay looking frozen.
        """
        self.started = True
        # The mark is fading out after a pause; speech resumed, so bring it back.
        quieting = self.hearing and self._quiet_job is None
        if self._quiet_job is not None:
            self.root.after_cancel(self._quiet_job)
        self._quiet_job = self.root.after(QUIET_MS, self._quiet)
        if not self.hearing:
            self.hearing = True
            self._fade("hint", self._rest_color(), self.dim_color)
            self._update_display()
        elif quieting or "hint" not in self._fades:
            # Each new piece of speech makes the mark glow, then settle.
            self._fade("hint", self.text_color, self.dim_color)

    def _rest_color(self) -> str:
        # With captions on screen the mark disappears between lines.
        return self.bg_color if self.captions else self.faint_color

    def _quiet(self):
        self._quiet_job = None
        self._fade("hint", self.dim_color, self._rest_color(), done=self._rested)

    def _rested(self):
        self.hearing = False
        self.text_widget.tag_configure("hint", foreground=self.faint_color)
        self._update_display()

    def _update_display(self):
        self.text_widget.config(state=tk.NORMAL)
        self.text_widget.delete(1.0, tk.END)
        newest = len(self.captions) - 1 if self.settling else -1
        for i, caption in enumerate(self.captions):
            new = "new_" if i == newest else ""
            self.text_widget.insert(tk.END, f"[{caption['timestamp']}] ", new + "timestamp")
            self.text_widget.insert(tk.END, f"{caption['text']}\n", new + "text")
        line = self.partial or self.leaving
        if line:
            self.text_widget.insert(tk.END, f"{line} …", "partial")
        self.text_widget.config(state=tk.DISABLED)
        if not line:
            self.text_widget.config(state=tk.NORMAL)
            if self.captions:
                if self.hearing:
                    self.text_widget.insert(tk.END, "…", "hint")
            elif self.started:
                # Keep the box calm between lines instead of the start-up text.
                self.text_widget.insert(tk.END, "Listening…", "hint")
            self.text_widget.config(state=tk.DISABLED)
            if not self.captions and not self.started:
                self._add_initial_message()
        self.text_widget.see(tk.END)

    def set_language(self, language: str | None):
        """Offer callouts to say back in this language; None means none is known."""
        self.language = language
        self._refresh_phrases()

    def set_phrases_visible(self, visible: bool):
        self.phrases_visible = visible
        self._refresh_phrases()

    def _click_phrases(self, event=None):
        self.set_phrases_visible(not self.phrases_visible)
        if self.on_phrases_toggled:
            self.on_phrases_toggled(self.phrases_visible)
        return "break"  # a click here is not the start of a drag

    def _refresh_phrases(self):
        if not self.language:
            self.phrases_bar.pack_forget()
            self.phrases.show(None)
            return
        self.phrases_button.config(
            text="Callouts ▾" if self.phrases_visible else "Callouts ▸")
        self.phrases_bar.pack(side=tk.TOP, fill=tk.X, before=self.text_widget)
        self.phrases.show(self.language if self.phrases_visible else None)

    def show(self):
        self.root.deiconify()

    def hide(self):
        self.root.withdraw()

    def destroy(self):
        for tag in list(self._fades):
            self._cancel_fade(tag)
        if self._quiet_job is not None:
            self.root.after_cancel(self._quiet_job)
        self.root.destroy()


class PhrasePanel:
    """A small window above the captions: callouts to say back to a teammate.

    It is a child of the caption window, so it closes with it.
    """

    def __init__(self, overlay_root, settings: dict, dim_color: str, on_close: callable):
        self.overlay_root = overlay_root
        self.root = tk.Toplevel(overlay_root)
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", settings.get("overlay_alpha", 0.8))
        bg_color = settings.get("background_color", "black")
        self.root.configure(bg=bg_color)
        family = settings.get("font_family", "Segoe UI")
        size = settings.get("font_size", 11)
        self.font = tkfont.Font(family=family, size=size)
        self.bold = tkfont.Font(family=family, size=size, weight="bold")
        self.text_widget = tk.Text(
            self.root, font=self.font, bg=bg_color, wrap=tk.NONE, relief=tk.FLAT,
            padx=15, pady=10, borderwidth=0, highlightthickness=0,
        )
        self.text_widget.pack(expand=True, fill=tk.BOTH)
        self.text_widget.config(state=tk.DISABLED, cursor="fleur")
        self.text_widget.bindtags((self.text_widget, self.root, "all"))
        self.text_widget.tag_configure("title", foreground=dim_color)
        self.text_widget.tag_configure(
            "english", foreground=settings.get("timestamp_color", "#FFD700"))
        self.text_widget.tag_configure(
            "say", foreground=settings.get("text_color", "#00FF00"), font=self.bold)
        self.text_widget.tag_configure("native", foreground=dim_color)
        self.root.bind("<Button-1>", self._start_move)
        self.root.bind("<B1-Motion>", self._on_move)
        close = tk.Label(
            self.root, text="✕", font=(family, 9), bg=bg_color, fg=dim_color, cursor="hand2",
        )
        close.place(relx=1.0, rely=0.0, anchor="ne", x=-6, y=2)
        close.bind("<Button-1>", on_close)
        close.bind("<B1-Motion>", lambda event: "break")  # not the start of a drag
        self._drag = (0, 0)
        self._placed = False  # the user may have dragged it; do not move it back

    def show(self, language: str | None):
        if language not in PHRASES:
            self.root.withdraw()
            return
        name, phrases = PHRASES[language]
        gap = 24
        say_at = max(self.font.measure(english) for english, _, _ in phrases) + gap
        native_at = say_at + max(self.bold.measure(say) for _, say, _ in phrases) + gap
        width = native_at + max(self.font.measure(native) for _, _, native in phrases) + 30
        height = (len(phrases) + 1) * self.font.metrics("linespace") + 24
        self.text_widget.config(state=tk.NORMAL, tabs=(say_at, native_at))
        self.text_widget.delete(1.0, tk.END)
        self.text_widget.insert(tk.END, f"Say it in {name}", "title")
        for english, say, native in phrases:
            self.text_widget.insert(tk.END, f"\n{english}\t", "english")
            self.text_widget.insert(tk.END, f"{say}\t", "say")
            self.text_widget.insert(tk.END, native, "native")
        self.text_widget.config(state=tk.DISABLED)
        if self._placed:
            self.root.geometry(f"{width}x{height}")
        else:
            # Just above the captions, or below them when there is no room.
            x = self.overlay_root.winfo_x()
            y = self.overlay_root.winfo_y() - height - 8
            if y < 0:
                y = self.overlay_root.winfo_y() + self.overlay_root.winfo_height() + 8
            self.root.geometry(f"{width}x{height}+{x}+{y}")
            self._placed = True
        self.root.deiconify()

    def _start_move(self, event):
        self._drag = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_move(self, event):
        self.root.geometry(f"+{event.x_root - self._drag[0]}+{event.y_root - self._drag[1]}")
