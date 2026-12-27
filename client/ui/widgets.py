"""Modern, DPI-crisp Tkinter widgets for the Bandori Chess console.

Everything is drawn with stock Tk primitives (Canvas + flat tk widgets) so the
PyInstaller EXE needs no extra GUI toolkit or image library.
"""
from __future__ import annotations

from tkinter import messagebox, ttk
from tkinter import (BooleanVar, Canvas, DoubleVar, Entry, Frame, Listbox, Menu,
                     StringVar, Text, Toplevel)
from typing import Any, Callable

from client import theme
from client.runner import AsyncRunner  # re-exported for backwards compatibility


_mix = theme.mix


def _rounded(canvas: Canvas, x1: float, y1: float, x2: float, y2: float,
             radius: float, fill: str = "", outline: str = "",
             width: int = 1) -> int:
    """Draw a smooth rounded rectangle, returning the canvas item id."""
    r = max(1.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(
        pts, smooth=True, splinesteps=10, fill=fill,
        outline=outline, width=width if outline else 0,
    )


def _text_width(widget, text: str, fontspec) -> int:
    return int(widget.tk.call("font", "measure", fontspec, text))


class Card(Frame):
    """Rounded surface container; pack children into `card.body`."""

    def __init__(self, master, *, pad: int = 16, radius: int = 14,
                 bg: str = theme.SURFACE, border: str = theme.LINE_SOFT,
                 **kwargs):
        super().__init__(master, bg=theme.BG, bd=0, highlightthickness=0, **kwargs)
        self._pad = theme.s(pad)
        self._radius = theme.s(radius)
        self._bg = bg
        self._border = border
        # Canvas sits behind body; body drives geometry propagation so cards
        # always report their natural height to the parent grid/pack manager.
        self.canvas = Canvas(self, width=1, height=1, bg=theme.BG,
                             highlightthickness=0, bd=0)
        self.canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.body = Frame(self, bg=bg, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 2 or h < 2:
            return
        self.canvas.delete("bg")
        _rounded(self.canvas, 1, 1, w - 2, h - 2, self._radius,
                 fill=self._bg, outline=self._border, width=1)
        self.canvas.tag_lower("bg")


class CardHeader(Frame):
    """Section title with optional right-side hint."""

    def __init__(self, master, title: str, subtitle: str = "", *, right=None):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self.columnconfigure(0, weight=1)
        left = Frame(self, bg=self["bg"], bd=0)
        left.grid(row=0, column=0, sticky="w")
        self.title_label = self._label(left, title, theme.font(12, True), theme.TEXT)
        self.title_label.pack(side="left")
        if subtitle:
            self._label(left, "   " + subtitle, theme.font(9), theme.MUTED).pack(side="left")
        if right is not None:
            right(self, self["bg"]).grid(row=0, column=1, sticky="e")

    @staticmethod
    def _label(master, text: str, fontspec, color: str):
        from tkinter import Label
        return Label(master, text=text, bg=master["bg"], fg=color,
                     font=fontspec, anchor="w", bd=0, highlightthickness=0)


class Button(Canvas):
    """Rounded, hover-aware flat button."""

    VARIANTS = {
        "primary": (theme.ACCENT, "#1c1507", "#ffca68", ""),
        "secondary": (theme.SURFACE_2, theme.TEXT, theme.SURFACE_3, theme.LINE),
        "accent": (theme.GIRL_DIM, "#f7e3ff", "#5b4370", ""),
        "ghost": ("", theme.TEXT_SOFT, theme.SURFACE_2, ""),
        "danger": ("#5b2b29", "#ffdad6", "#7b3835", ""),
    }

    def __init__(self, master, text: str = "", *, command=None,
                 variant: str = "secondary", height: int = 34,
                 padx: int = 16, radius: int = 9, size: int = 10,
                 bold: bool = False, min_width: int = 0, state: str = "normal"):
        self._font = theme.font(size, bold)
        padx = theme.s(padx)
        est = max(theme.s(min_width), _text_width(master, text, self._font) + 2 * padx)
        height = theme.s(height)
        super().__init__(master, width=est, height=height, bg=master["bg"]
                         if "bg" in master.keys() else theme.BG,
                         highlightthickness=0, bd=0, takefocus=1)
        self._text = text
        self._command = command
        self._variant = variant
        self._height = height
        self._padx = padx
        self._radius = theme.s(radius)
        self._state = state
        self._hover = False
        self._pressed = False
        self._focused = False
        self._item = None
        self._label = None
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Return>", self._on_key)
        self.bind("<space>", self._on_key)
        self._draw()

    def _colors(self):
        bg, fg, hover, border = self.VARIANTS.get(self._variant, self.VARIANTS["secondary"])
        if self._state == "disabled":
            return (theme.SURFACE, theme.MUTED, theme.SURFACE, theme.LINE_SOFT)
        if self._hover:
            bg = hover or _mix(theme.SURFACE_2, theme.ACCENT, 0.18)
        if self._pressed:
            bg = _mix(bg or theme.SURFACE_2, "#000000", 0.12)
        return bg, fg, hover, border

    def _draw(self, _event=None) -> None:
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        bg, fg, _, border = self._colors()
        self.delete("all")
        _rounded(self, 1, 1, w - 2, h - 2, self._radius,
                 fill=bg, outline=border, width=1)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg,
                         font=self._font, anchor="center")
        if self._focused and self._state != "disabled":
            _rounded(self, 1, 1, w - 2, h - 2, self._radius,
                     fill="", outline=theme.ACCENT, width=2)
        Canvas.configure(self, cursor="hand2" if self._state != "disabled" else "")

    def configure(self, **kwargs) -> None:
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
        if "state" in kwargs:
            self._state = kwargs.pop("state")
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "variant" in kwargs:
            self._variant = kwargs.pop("variant")
        if kwargs:
            super().configure(**kwargs)
        self._draw()

    def _on_enter(self, _event=None) -> None:
        if self._state != "disabled":
            self._hover = True
            self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._draw()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._pressed = False
        self._draw()

    def _on_key(self, _event=None):
        if self._state != "disabled" and self._command:
            self._command()
        return "break"

    def _on_press(self, _event=None) -> None:
        if self._state != "disabled":
            try:
                self.focus_set()
            except Exception:
                pass
            self._pressed = True
            self._draw()

    def _on_release(self, _event=None) -> None:
        if self._state == "disabled":
            return
        self._pressed = False
        self._draw()
        if self._command:
            self._command()


class StatusPill(Canvas):
    """Colored status badge with a live indicator dot."""

    def __init__(self, master, status: str = "stopped", text: str = "未启动"):
        self._font = theme.font(10, True)
        super().__init__(master, height=theme.s(32), width=theme.s(200), bg=theme.BG,
                         highlightthickness=0, bd=0)
        self.status = ""
        self.text = ""
        self.bind("<Configure>", lambda _e: self._draw())
        self.set_status(status, text)

    def set_status(self, status: str, text: str) -> None:
        if status == self.status and text == self.text:
            return
        self.status = status
        self.text = text
        self.configure(width=max(theme.s(120), _text_width(self, text, self._font) + theme.s(44)))
        self._draw()

    def _draw(self) -> None:
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        color = theme.STATUS_COLORS.get(self.status, theme.TEXT)
        bg = _mix(theme.SURFACE, color, 0.15)
        border = _mix(theme.LINE_SOFT, color, 0.35)
        self.delete("all")
        _rounded(self, 1, 1, w - 2, h - 2, h / 2,
                 fill=bg, outline=border, width=1)
        self.create_oval(theme.s(12), h / 2 - theme.s(4),
                         theme.s(20), h / 2 + theme.s(4), fill=color, outline="")
        self.create_text(theme.s(28), h / 2, text=self.text, fill=color,
                         font=self._font, anchor="w")


class Field(Frame):
    """Labeled flat input; secret fields use bullets and never echo values."""

    def __init__(self, master, label: str, *, secret: bool = False, width: int = 44,
                 placeholder: str = "", label_width: int = 0):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self.secret = secret
        self._placeholder = placeholder
        self._placeholder_active = False
        self.var = StringVar()
        from tkinter import Label
        head = Frame(self, bg=self["bg"], bd=0)
        head.pack(fill="x", pady=(0, theme.s(5)))
        Label(head, text=label, bg=self["bg"], fg=theme.MUTED,
              font=theme.font(9), anchor="w", bd=0,
              **({"width": label_width} if label_width else {})).pack(side="left")
        self.entry = Entry(self, textvariable=self.var, width=width,
                           show="•" if secret else None,
                           bg=theme.SURFACE_2, fg=theme.TEXT,
                           insertbackground=theme.ACCENT,
                           highlightthickness=1, highlightbackground=theme.LINE,
                           highlightcolor=theme.ACCENT,
                           relief="flat", bd=0, font=theme.font(10))
        self.entry.pack(fill="x", ipady=theme.s(6))
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        if placeholder:
            self.set_placeholder(placeholder)

    def _on_focus_in(self, _event=None) -> None:
        self.entry.configure(highlightbackground=theme.ACCENT)
        if self._placeholder_active:
            self.var.set("")
            self.entry.configure(fg=theme.TEXT)
            self._placeholder_active = False

    def _on_focus_out(self, _event=None) -> None:
        self.entry.configure(highlightbackground=theme.LINE)
        if not self.var.get() and self._placeholder:
            self.set_placeholder(self._placeholder)

    def get(self) -> str:
        return "" if self._placeholder_active else self.var.get()

    def set(self, value: str) -> None:
        self._placeholder_active = False
        self.entry.configure(fg=theme.TEXT)
        self.var.set(str(value or ""))

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self._placeholder_active = True
        self.entry.configure(fg=theme.MUTED)
        self.var.set(text)


class Toggle(Frame):
    """Custom rounded checkbox with check glyph."""

    def __init__(self, master, label: str, initial: bool = False,
                 command: Callable[[], None] | None = None, size: int = 10):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self.var = BooleanVar(value=bool(initial))
        self._command = command
        box = theme.s(20)
        self._canvas = Canvas(self, width=box, height=box, bg=self["bg"],
                              highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self._canvas.pack(side="left", padx=(0, theme.s(8)))
        from tkinter import Label
        self._label = Label(self, text=label, bg=self["bg"], fg=theme.TEXT_SOFT,
                            font=theme.font(size), anchor="w", bd=0, cursor="hand2")
        self._label.pack(side="left")
        for widget in (self._canvas, self._label):
            widget.bind("<Button-1>", self._click)
            widget.bind("<Enter>", lambda _e: self._hover(True))
            widget.bind("<Leave>", lambda _e: self._hover(False))
        self._hovered = False
        self._focused = False
        self._canvas.bind("<FocusIn>", self._on_focus_in)
        self._canvas.bind("<FocusOut>", self._on_focus_out)
        self._canvas.bind("<Return>", self._click)
        self._canvas.bind("<space>", self._click)
        self._draw()

    def _hover(self, on: bool) -> None:
        self._hovered = on
        self._draw()

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._draw()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._draw()

    def _draw(self) -> None:
        c = self._canvas
        c.delete("all")
        on = bool(self.var.get())
        fill = theme.ACCENT if on else (theme.SURFACE_3 if self._hovered else theme.SURFACE_2)
        border = theme.ACCENT if on else theme.LINE
        box = theme.s(20)
        _rounded(c, 1, 1, box - 1, box - 1, theme.s(5),
                 fill=fill, outline=border, width=1)
        if on:
            c.create_text(box / 2, box / 2, text="✓", fill="#1c1507",
                          font=theme.font(10, True), anchor="center")
        if self._focused:
            _rounded(c, 0, 0, box, box, theme.s(6), fill="", outline=theme.ACCENT, width=2)

    def _click(self, _event=None) -> None:
        try:
            self._canvas.focus_set()
        except Exception:
            pass
        self.set(not self.var.get())
        if self._command:
            self._command()

    def get(self) -> bool:
        return bool(self.var.get())

    def set(self, value: bool) -> None:
        self.var.set(bool(value))
        self._draw()


class Choice(Frame):
    """Custom dropdown styled to match the rest of the console."""

    def __init__(self, master, label: str, values: list[tuple[str, str]],
                 current: str = "", on_change: Callable[[str], None] | None = None,
                 width: int = 42):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self._values = list(values)
        self.labels = [text for text, _ in values]
        self.var = StringVar()
        self._on_change = on_change
        self._hovered = False
        self._focused = False
        self._state = "normal"
        from tkinter import Label
        Label(self, text=label, bg=self["bg"], fg=theme.MUTED,
              font=theme.font(9), anchor="w", bd=0).pack(fill="x", pady=(0, theme.s(5)))
        self.canvas = Canvas(self, width=theme.s(width * 9), height=theme.s(34),
                             bg=self["bg"], highlightthickness=0, bd=0, cursor="hand2",
                             takefocus=1)
        self.canvas.pack(fill="x")
        self.menu = Menu(self, tearoff=0, bg=theme.SURFACE_2, fg=theme.TEXT,
                         activebackground=theme.GIRL_DIM, activeforeground=theme.TEXT,
                         bd=1, relief="flat", font=theme.font(10))
        self.canvas.bind("<Configure>", lambda _e: self._draw())
        self.canvas.bind("<Button-1>", self._popup)
        self.canvas.bind("<Enter>", lambda _e: self._hover(True))
        self.canvas.bind("<Leave>", lambda _e: self._hover(False))
        self.canvas.bind("<FocusIn>", self._on_focus_in)
        self.canvas.bind("<FocusOut>", self._on_focus_out)
        self.canvas.bind("<Return>", self._popup)
        self.canvas.bind("<space>", self._popup)
        self.canvas.bind("<Down>", self._popup)
        self.set(current)

    def _hover(self, on: bool) -> None:
        self._hovered = on
        self._draw()

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._draw()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._draw()

    def _draw(self) -> None:
        c = self.canvas
        w, h = max(2, c.winfo_width()), max(2, c.winfo_height())
        disabled = self._state == "disabled"
        bg = theme.SURFACE_2 if disabled else (theme.SURFACE_3 if self._hovered else theme.SURFACE_2)
        c.delete("all")
        _rounded(c, 1, 1, w - 2, h - 2, theme.s(8),
                 fill=bg, outline=theme.LINE, width=1)
        fg = theme.MUTED if disabled else theme.TEXT
        c.create_text(theme.s(12), h / 2, text=self.var.get() or "请选择", fill=fg,
                      font=theme.font(10), anchor="w")
        c.create_text(w - theme.s(12), h / 2, text="▾", fill=theme.MUTED,
                      font=theme.font(10), anchor="e")
        if self._focused and not disabled:
            _rounded(c, 1, 1, w - 2, h - 2, theme.s(8), fill="", outline=theme.ACCENT, width=2)
        Canvas.configure(self, cursor="" if disabled else "hand2")

    def _popup(self, _event=None) -> None:
        if self._state == "disabled":
            return "break"
        try:
            self.canvas.focus_set()
        except Exception:
            pass
        self.menu.delete(0, "end")
        for text in self.labels:
            self.menu.add_command(
                label=text,
                command=lambda t=text: self._select(t),
            )
        try:
            self.menu.tk_popup(self.canvas.winfo_rootx(),
                               self.canvas.winfo_rooty() + self.canvas.winfo_height() + 2)
        finally:
            self.menu.grab_release()
        return "break"

    def _select(self, text: str) -> None:
        self.var.set(text)
        self._draw()
        if self._on_change:
            self._on_change(self.get())

    def get(self) -> str:
        for text, value in self._values:
            if text == self.var.get():
                return value
        return ""

    def set(self, value: str) -> None:
        for text, raw in self._values:
            if raw == value:
                self.var.set(text)
                self._draw()
                return
        if self.labels:
            self.var.set(self.labels[0])
        else:
            self.var.set("")
        self._draw()

    def set_values(self, values: list[tuple[str, str]], current: str = "") -> None:
        self._values = list(values)
        self.labels = [text for text, _ in values]
        self.set(current)

    def configure(self, **kwargs) -> None:
        if "state" in kwargs:
            self._state = str(kwargs.pop("state"))
        if kwargs:
            super().configure(**kwargs)
        self._draw()


class Slider(Frame):
    """Custom track-and-thumb slider; keeps get()/set() semantics."""

    def __init__(self, master, label: str, lo: float, hi: float,
                 initial: float, *, resolution: float = 0.05):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self.lo, self.hi, self.resolution = lo, hi, resolution
        self.var = DoubleVar(value=initial)
        from tkinter import Label
        head = Frame(self, bg=self["bg"], bd=0)
        head.pack(fill="x", pady=(0, 4))
        Label(head, text=label, bg=self["bg"], fg=theme.MUTED,
              font=theme.font(9), anchor="w", bd=0).pack(side="left")
        self.value_label = Label(head, text="", bg=self["bg"], fg=theme.ACCENT,
                                 font=theme.font(10, True), anchor="e", bd=0)
        self.value_label.pack(side="right")
        self.canvas = Canvas(self, width=1, height=22, bg=self["bg"],
                             highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _e: self._draw())
        self.canvas.bind("<Button-1>", self._drag)
        self.canvas.bind("<B1-Motion>", self._drag)
        self._focused = False
        self.canvas.bind("<FocusIn>", self._on_focus_in)
        self.canvas.bind("<FocusOut>", self._on_focus_out)
        self.canvas.bind("<Left>", lambda _e: self._nudge(-1))
        self.canvas.bind("<Down>", lambda _e: self._nudge(-1))
        self.canvas.bind("<Right>", lambda _e: self._nudge(1))
        self.canvas.bind("<Up>", lambda _e: self._nudge(1))
        self.canvas.bind("<Home>", lambda _e: self.set(self.lo))
        self.canvas.bind("<End>", lambda _e: self.set(self.hi))
        self.var.trace_add("write", lambda *_: self._refresh())
        self._refresh()

    def _refresh(self) -> None:
        self.value_label.configure(text=f"{self.var.get():.2f}")
        self._draw()

    def _draw(self) -> None:
        c = self.canvas
        w, h = max(2, c.winfo_width()), max(2, c.winfo_height())
        ratio = 0.0 if self.hi == self.lo else (
            (self.var.get() - self.lo) / (self.hi - self.lo))
        ratio = max(0.0, min(1.0, ratio))
        cy = h / 2
        half = theme.s(3)
        thumb = theme.s(7)
        c.delete("all")
        _rounded(c, 0, cy - half, w, cy + half, half, fill=theme.SURFACE_2)
        if ratio > 0.005:
            _rounded(c, 0, cy - half, w * ratio, cy + half, half, fill=theme.ACCENT)
        x = w * ratio
        c.create_oval(x - thumb, cy - thumb, x + thumb, cy + thumb,
                      fill=theme.TEXT, outline=theme.ACCENT, width=2)
        if self._focused:
            c.create_oval(x - thumb - 3, cy - thumb - 3, x + thumb + 3, cy + thumb + 3,
                          outline=theme.ACCENT, width=1)

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._draw()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._draw()

    def _nudge(self, steps: int):
        self.set(self.var.get() + steps * self.resolution)
        return "break"

    def _drag(self, event) -> None:
        try:
            self.canvas.focus_set()
        except Exception:
            pass
        w = max(1, self.canvas.winfo_width())
        ratio = max(0.0, min(1.0, event.x / w))
        raw = self.lo + ratio * (self.hi - self.lo)
        step = self.resolution
        val = self.lo + round((raw - self.lo) / step) * step
        self.var.set(max(self.lo, min(self.hi, round(val, 4))))

    def get(self) -> float:
        return float(self.var.get())

    def set(self, value: float) -> None:
        self.var.set(max(self.lo, min(self.hi, float(value))))
        self._refresh()


class LogView(Frame):
    """Read-only monospace log console with subtle level tinting."""

    def __init__(self, master, height: int = 12):
        super().__init__(master, bg=master["bg"] if "bg" in master.keys() else theme.SURFACE,
                         bd=0, highlightthickness=0)
        self.text = Text(self, height=height, bg=theme.SURFACE_2, fg=theme.TEXT_SOFT,
                         insertbackground=theme.TEXT, relief="flat", borderwidth=0,
                         highlightthickness=1, highlightbackground=theme.LINE_SOFT,
                         font=theme.font(9, mono=True), padx=theme.s(10),
                         pady=theme.s(8), wrap="word")
        self.text.configure(state="disabled")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("client", foreground=theme.GIRL)
        self.text.tag_configure("voice", foreground=theme.ACCENT)
        self.text.tag_configure("error", foreground=theme.ERR)
        self.text.tag_configure("warn", foreground=theme.WARN)
        self.text.tag_configure("ok", foreground=theme.OK)
        self._lines: list[str] = []

    def _tag(self, line: str) -> str:
        low = line.lower()
        if any(k in low for k in ("error", "失败", "异常", "超时", "traceback")):
            return "error"
        if line.startswith("[client]"):
            return "client"
        if line.startswith("[local tts]") or "语音" in line:
            return "voice"
        if "warn" in low or "警告" in line:
            return "warn"
        if "就绪" in line or "started" in low:
            return "ok"
        return ""

    def set_lines(self, lines: list[str]) -> None:
        lines = list(lines)
        if lines == self._lines:
            return
        common = 0
        limit = min(len(self._lines), len(lines))
        while common < limit and self._lines[common] == lines[common]:
            common += 1
        try:
            at_bottom = self.text.yview()[1] >= 0.999
        except Exception:
            at_bottom = True
        self.text.configure(state="normal")
        if common < len(self._lines):
            self.text.delete(f"{common + 1}.0", "end")
        for line in lines[common:]:
            tag = self._tag(line)
            self.text.insert("end", line + "\n", tag if tag else ())
        self._lines = lines
        if at_bottom:
            self.text.see("end")
        self.text.configure(state="disabled")


class Segmented(Frame):
    """Pill-style segmented navigation."""

    def __init__(self, master, items: list[tuple[str, str]], on_select):
        super().__init__(master, bg=theme.BG, bd=0, highlightthickness=0)
        self._buttons: dict[str, Button] = {}
        self._on_select = on_select
        self._current = items[0][0]
        for key, label in items:
            btn = Button(self, label, variant="ghost", height=32, padx=16,
                         command=lambda k=key: self.select(k))
            btn.pack(side="left", padx=(0, 6))
            btn.configure(variant="accent" if key == self._current else "ghost")
            self._buttons[key] = btn

    @property
    def current(self) -> str:
        return self._current

    def select(self, key: str) -> None:
        self._current = key
        for k, btn in self._buttons.items():
            btn.configure(variant="accent" if k == key else "ghost")
        self._on_select(key)


class ScrollableFrame(Frame):
    """Vertically scrollable container; add content to `.body`.

    Call ``bind_wheel_to_children()`` once the content exists so the wheel works
    over labels/cards too, not only over the empty canvas background.
    """

    def __init__(self, master, *, bg: str = theme.BG):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.bg = bg
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.hbar = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set, xscrollcommand=self.hbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self._hbar_visible = False
        self.body = Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda _e: self._scroll_units(-3))
        self.canvas.bind("<Button-5>", lambda _e: self._scroll_units(3))

    def _on_body_configure(self, _event=None) -> None:
        try:
            width = self.canvas.winfo_width()
            if width > 1:
                self._fit_width(width)
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except Exception:
            pass

    def _on_canvas_configure(self, event) -> None:
        try:
            self._fit_width(event.width)
        except Exception:
            pass

    def _fit_width(self, width: int) -> None:
        """Fill the viewport, or let content keep its natural width + scroll horizontally."""
        body_w = self.body.winfo_reqwidth()
        if body_w > width:
            self.canvas.itemconfigure(self._window, width=body_w)
            if not self._hbar_visible:
                self.hbar.grid(row=1, column=0, sticky="ew")
                self._hbar_visible = True
        else:
            self.canvas.itemconfigure(self._window, width=width)
            if self._hbar_visible:
                self.hbar.grid_remove()
                self._hbar_visible = False

    def _scroll_units(self, units: int):
        self.canvas.yview_scroll(units, "units")
        return "break"

    def _on_wheel(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            if getattr(event, "state", 0) & 0x0001:
                self.canvas.xview_scroll(-3 if delta > 0 else 3, "units")
                return "break"
            return self._scroll_units(-3 if delta > 0 else 3)
        return "break"

    def bind_wheel_to_children(self) -> None:
        """Route wheel events over nested widgets to this scroll container."""
        for widget in self._walk(self.body):
            # Tables, lists and text boxes keep their own wheel scrolling.
            if isinstance(widget, (ttk.Treeview, Text, Listbox)):
                continue
            widget.bind("<MouseWheel>", self._on_wheel, add="+")
            widget.bind("<Button-4>", lambda _e: self._scroll_units(-3), add="+")
            widget.bind("<Button-5>", lambda _e: self._scroll_units(3), add="+")

    @staticmethod
    def _walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from ScrollableFrame._walk(child)


def _dialog(master, title: str, message: str, *, confirm: bool = False,
            ok_label: str = "") -> bool:
    """Rounded in-app modal dialog with keyboard support; falls back to messagebox."""
    try:
        win = Toplevel(master)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=theme.BG)
        win.resizable(False, False)
        try:
            win.transient(master.winfo_toplevel())
        except Exception:
            pass
        card = Card(win, pad=22, radius=16, bg=theme.SURFACE, border=theme.LINE)
        card.pack(padx=1, pady=1)
        card.canvas.configure(bg=theme.BG)
        from tkinter import Label
        body = card.body
        body.columnconfigure(0, weight=1)
        Label(body, text=title, bg=theme.SURFACE, fg=theme.TEXT,
              font=theme.font(13, True), anchor="w").grid(row=0, column=0, sticky="w")
        Label(body, text=message, bg=theme.SURFACE, fg=theme.TEXT_SOFT,
              font=theme.font(10), wraplength=theme.s(420), justify="left", anchor="w"
              ).grid(row=1, column=0, sticky="w", pady=(theme.s(12), theme.s(20)))
        result = {"value": False}
        bar = Frame(body, bg=theme.SURFACE, bd=0)
        bar.grid(row=2, column=0, sticky="e")

        def close(value: bool):
            result["value"] = value
            try:
                win.grab_release()
            except Exception:
                pass
            win.destroy()

        ok_button = Button(bar, ok_label or ("确定" if confirm else "知道了"), variant="primary",
                           command=lambda: close(True))
        if confirm:
            Button(bar, "取消", variant="ghost", command=lambda: close(False)
                   ).pack(side="right", padx=(8, 0))
        ok_button.pack(side="right")
        win.bind("<Escape>", lambda _e: close(False))
        win.bind("<Return>", lambda _e: close(True))
        win.bind("<KP_Enter>", lambda _e: close(True))
        win.protocol("WM_DELETE_WINDOW", lambda: close(False))

        win.update_idletasks()
        w = win.winfo_reqwidth()
        h = win.winfo_reqheight()
        try:
            top = master.winfo_toplevel()
            x = top.winfo_rootx() + max(0, (top.winfo_width() - w) // 2)
            y = top.winfo_rooty() + max(0, (top.winfo_height() - h) // 2)
        except Exception:
            x, y = 120, 120
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        win.lift()
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        win.grab_set()
        try:
            ok_button.focus_set()
        except Exception:
            pass
        win.focus_force()
        master.wait_window(win)
        return result["value"]
    except Exception:
        return messagebox.askyesno(title, message, parent=master) if confirm else (
            messagebox.showerror(title, message, parent=master), False)[1]


def info(master, message: str) -> None:
    _dialog(master, "Bandori Chess", message)


def error(master, message: str) -> None:
    _dialog(master, "操作失败", message)


def confirm(master, message: str, ok_label: str = "确定") -> bool:
    return _dialog(master, "请确认", message, confirm=True, ok_label=ok_label)


def _choice_dialog(master, title: str, message: str,
                   options: list[tuple[str, str, str]]) -> str:
    """Modal dialog with several choices; closing/Esc returns an empty string."""
    try:
        win = Toplevel(master)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=theme.BG)
        win.resizable(False, False)
        try:
            win.transient(master.winfo_toplevel())
        except Exception:
            pass
        card = Card(win, pad=22, radius=16, bg=theme.SURFACE, border=theme.LINE)
        card.pack(padx=1, pady=1)
        card.canvas.configure(bg=theme.BG)
        from tkinter import Label
        body = card.body
        body.columnconfigure(0, weight=1)
        Label(body, text=title, bg=theme.SURFACE, fg=theme.TEXT,
              font=theme.font(13, True), anchor="w").grid(row=0, column=0, sticky="w")
        Label(body, text=message, bg=theme.SURFACE, fg=theme.TEXT_SOFT,
              font=theme.font(10), wraplength=theme.s(440), justify="left", anchor="w"
              ).grid(row=1, column=0, sticky="w", pady=(theme.s(12), theme.s(20)))
        result = {"value": ""}
        bar = Frame(body, bg=theme.SURFACE, bd=0)
        bar.grid(row=2, column=0, sticky="e")

        def close(value: str):
            result["value"] = value
            try:
                win.grab_release()
            except Exception:
                pass
            win.destroy()

        primary = None
        for value, label, variant in reversed(options):
            btn = Button(bar, label, variant=variant, command=lambda v=value: close(v))
            btn.pack(side="right", padx=(8, 0))
            if value == options[0][0]:
                primary = btn
        win.bind("<Escape>", lambda _e: close(""))
        win.protocol("WM_DELETE_WINDOW", lambda: close(""))
        if primary is not None:
            win.bind("<Return>", lambda _e: close(options[0][0]))
            win.bind("<KP_Enter>", lambda _e: close(options[0][0]))

        win.update_idletasks()
        w = win.winfo_reqwidth()
        h = win.winfo_reqheight()
        try:
            top = master.winfo_toplevel()
            x = top.winfo_rootx() + max(0, (top.winfo_width() - w) // 2)
            y = top.winfo_rooty() + max(0, (top.winfo_height() - h) // 2)
        except Exception:
            x, y = 120, 120
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        win.lift()
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        win.grab_set()
        if primary is not None:
            try:
                primary.focus_set()
            except Exception:
                pass
        win.focus_force()
        master.wait_window(win)
        return result["value"]
    except Exception:
        return ""


def save_unfinished_dialog(master) -> str:
    """Ask what to do with an unfinished game before replacing it.

    Returns "save", "discard" or "cancel".
    """
    choice = _choice_dialog(
        master,
        "当前对局尚未完成",
        "是否将当前对局保存为『中途对局』后再切换？\n"
        "保存后可在「棋局记录」中找回，并从任意一手重新开始（原记录保留）。",
        [
            ("save", "保存并继续", "primary"),
            ("discard", "不保存并继续", "secondary"),
            ("cancel", "取消", "ghost"),
        ],
    )
    return choice if choice in ("save", "discard", "cancel") else "cancel"


def notify(master, message: str, mark: str = "✓") -> None:
    """Non-modal success feedback: status-bar toast when available, else a dialog."""
    try:
        top = master.winfo_toplevel()
        toast = getattr(top, "show_toast", None)
        if callable(toast):
            toast(str(message), mark=mark)
            return
    except Exception:
        pass
    info(master, message)
