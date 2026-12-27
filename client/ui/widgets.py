"""Tk widgets for the "Encore" console: paper, ink, rose, no extra toolkits.

Everything is drawn with stock Tk primitives (Canvas + flat tk widgets) so the
PyInstaller EXE needs no extra GUI toolkit or image library.
"""
from __future__ import annotations

from tkinter import messagebox, ttk
from tkinter import (BooleanVar, Canvas, DoubleVar, Entry, Frame, Label, Listbox,
                     Menu, StringVar, Text, Toplevel)
from typing import Any, Callable

from client import theme
from client.runner import AsyncRunner  # re-exported for backwards compatibility


_mix = theme.mix


def _rounded(canvas: Canvas, x1: float, y1: float, x2: float, y2: float,
             radius: float, fill: str = "", outline: str = "",
             width: int = 1) -> int:
    """Draw a rounded rectangle, returning the canvas item id."""
    r = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    if r < 0.75:
        return canvas.create_rectangle(x1, y1, x2, y2, fill=fill,
                                       outline=outline, width=width if outline else 0)
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(
        pts, smooth=True, splinesteps=8, fill=fill,
        outline=outline, width=width if outline else 0,
    )


def _text_width(widget, text: str, fontspec) -> int:
    return int(widget.tk.call("font", "measure", fontspec, text))


def _bg_of(widget, fallback: str = theme.BG) -> str:
    try:
        return str(widget["bg"])
    except Exception:
        return fallback


class Card(Frame):
    """Hairline paper sheet; pack children into `card.body`.  No drop shadows."""

    def __init__(self, master, *, pad: int = 16, radius: int = 5,
                 bg: str = theme.SURFACE, border: str = theme.LINE,
                 accent: str | None = None, **kwargs):
        outer = _bg_of(master)
        super().__init__(master, bg=outer, bd=0, highlightthickness=0, **kwargs)
        self._pad = theme.s(pad)
        self._radius = theme.s(radius)
        self._bg = bg
        self._border = border
        self._accent = accent
        self._last_size: tuple[int, int] = (0, 0)
        self.canvas = Canvas(self, width=1, height=1, bg=outer,
                             highlightthickness=0, bd=0)
        self.canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.body = Frame(self, bg=bg, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 2 or h < 2 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self.canvas.delete("all")
        _rounded(self.canvas, 1, 1, w - 1, h - 1, self._radius,
                 fill=self._bg, outline=self._border, width=1)
        if self._accent:
            inset = self._radius + theme.s(4)
            self.canvas.create_line(inset, 2, w - inset, 2,
                                    fill=self._accent, width=theme.s(3),
                                    capstyle="butt")


class CardHeader(Frame):
    """Section title + quiet helper text, with an optional right-side slot."""

    def __init__(self, master, title: str, subtitle: str = "", *, right=None):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.columnconfigure(0, weight=1)
        left = Frame(self, bg=bg, bd=0)
        left.grid(row=0, column=0, sticky="w")
        self.title_label = Label(left, text=title, bg=bg, fg=theme.TEXT,
                                 font=theme.font(11, True), anchor="w",
                                 bd=0, highlightthickness=0)
        self.title_label.pack(side="left")
        if subtitle:
            Label(left, text=subtitle, bg=bg, fg=theme.MUTED,
                  font=theme.font(9), anchor="w", bd=0,
                  highlightthickness=0).pack(side="left", padx=(theme.s(10), 0))
        if right is not None:
            right(self, bg).grid(row=0, column=1, sticky="e")


class Button(Canvas):
    """Flat, keyboard-accessible button with hover/pressed/focus states."""

    LIGHT_VARIANTS = {
        "primary": (theme.ROSE, "#ffffff", theme.ROSE_HOVER, "", theme.ROSE_DEEP),
        "secondary": (theme.SURFACE, theme.TEXT, theme.SURFACE_2, theme.LINE_STRONG, theme.SURFACE_3),
        "accent": (theme.INK, theme.ON_INK, theme.INK_2, "", "#000000"),
        "ghost": ("", theme.TEXT_SOFT, theme.SURFACE_2, "", theme.SURFACE_3),
        "danger": (theme.DANGER_BG, theme.DANGER_FG, "#F2CED3", "", "#EBC3C9"),
    }
    DARK_VARIANTS = {
        "primary": (theme.ROSE, "#ffffff", theme.ROSE_HOVER, "", theme.ROSE_DEEP),
        "secondary": ("", theme.ON_INK, theme.INK_3, theme.LINE_INK, "#09080C"),
        "accent": (theme.ON_INK, theme.INK, "#ffffff", "", theme.SURFACE_3),
        "ghost": ("", theme.ON_INK_SOFT, theme.INK_3, "", "#09080C"),
        "danger": ("#4A1C26", "#FFD9DF", "#5E2430", "#7A3342", "#37131B"),
    }

    def __init__(self, master, text: str = "", *, command=None,
                 variant: str = "secondary", height: int = 34,
                 padx: int = 16, radius: int = 4, size: int = 10,
                 bold: bool = True, min_width: int = 0, state: str = "normal",
                 on_dark: bool = False):
        self._font = theme.font(size, bold)
        self._bg_fallback = _bg_of(master)
        self._on_dark = bool(on_dark)
        variants = self.DARK_VARIANTS if self._on_dark else self.LIGHT_VARIANTS
        self._variant = variant if variant in variants else "secondary"
        self._padx = theme.s(padx)
        self._height = theme.s(height)
        self._radius = theme.s(radius)
        self._text = text
        self._command = command
        self._state = state
        self._hover = False
        self._pressed = False
        self._focused = False
        width = max(theme.s(min_width),
                    _text_width(master, text, self._font) + 2 * self._padx)
        super().__init__(master, width=width, height=self._height,
                         bg=self._bg_fallback, highlightthickness=0, bd=0,
                         takefocus=1)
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

    def _palette(self):
        variants = self.DARK_VARIANTS if self._on_dark else self.LIGHT_VARIANTS
        return variants.get(self._variant, variants["secondary"])

    def _colors(self):
        bg, fg, hover, border, pressed = self._palette()
        if self._state == "disabled":
            if self._on_dark:
                return (self._bg_fallback, theme.ON_INK_MUTED, hover, theme.LINE_INK)
            return (theme.SURFACE_2, theme.MUTED, hover, theme.LINE_SOFT)
        if self._pressed:
            bg = pressed
        elif self._hover:
            bg = hover
        return (bg or self._bg_fallback, fg, hover, border)

    def _draw(self, _event=None) -> None:
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        bg, fg, _, border = self._colors()
        self.delete("all")
        _rounded(self, 1, 1, w - 1, h - 1, self._radius,
                 fill=bg, outline=border, width=1)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg,
                         font=self._font, anchor="center")
        if self._focused and self._state != "disabled":
            ring = theme.ON_INK if self._on_dark and self._variant == "primary" else theme.ROSE
            _rounded(self, 1, 1, w - 1, h - 1, self._radius,
                     fill="", outline=ring, width=2)
        super().configure(cursor="hand2" if self._state != "disabled" else "")

    def configure(self, **kwargs) -> None:
        changed = False
        if "text" in kwargs:
            text = str(kwargs.pop("text"))
            changed = changed or text != self._text
            self._text = text
        if "state" in kwargs:
            state = kwargs.pop("state")
            changed = changed or state != self._state
            self._state = state
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "variant" in kwargs:
            variant = kwargs.pop("variant")
            allowed = self.DARK_VARIANTS if self._on_dark else self.LIGHT_VARIANTS
            variant = variant if variant in allowed else "secondary"
            changed = changed or variant != self._variant
            self._variant = variant
        if kwargs:
            super().configure(**kwargs)
            changed = True
        if changed:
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
    """Compact status badge: dot + label on dark or light surfaces."""

    def __init__(self, master, status: str = "stopped", text: str = "未启动",
                 *, on_dark: bool = False):
        self._font = theme.font(9, True)
        self._on_dark = bool(on_dark)
        self._bg_fallback = _bg_of(master)
        self.status = ""
        self.text = ""
        super().__init__(master, height=theme.s(28), width=theme.s(96),
                         bg=self._bg_fallback, highlightthickness=0, bd=0)
        self.bind("<Configure>", lambda _e: self._draw())
        self.set_status(status, text)

    def set_status(self, status: str, text: str) -> None:
        if status == self.status and text == self.text:
            return
        self.status = status
        self.text = text
        width = max(theme.s(72), _text_width(self, text, self._font) + theme.s(34))
        super().configure(width=width)
        self._draw()

    def _draw(self) -> None:
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        palette = theme.STATUS_ON_INK if self._on_dark else theme.STATUS_COLORS
        color = palette.get(self.status, theme.TEXT)
        if self._on_dark:
            bg = _mix(theme.INK_2, color, 0.16)
            border = _mix(theme.INK_2, color, 0.42)
        else:
            bg = _mix(theme.SURFACE, color, 0.12)
            border = _mix(theme.SURFACE, color, 0.35)
        self.delete("all")
        _rounded(self, 1, 1, w - 1, h - 1, theme.s(4),
                 fill=bg, outline=border, width=1)
        cy = h / 2
        r = theme.s(3.5)
        self.create_oval(theme.s(10), cy - r, theme.s(10) + 2 * r, cy + r,
                         fill=color, outline="")
        self.create_text(theme.s(22), cy, text=self.text, fill=color,
                         font=self._font, anchor="w")


class Field(Frame):
    """Labeled flat input; secret fields use bullets and never echo values."""

    def __init__(self, master, label: str, *, secret: bool = False, width: int = 44,
                 placeholder: str = "", label_width: int = 0):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.secret = secret
        self._placeholder = placeholder
        self._placeholder_active = False
        self.var = StringVar()
        if label:
            head = Frame(self, bg=bg, bd=0)
            head.pack(fill="x", pady=(0, theme.s(5)))
            Label(head, text=label, bg=bg, fg=theme.TEXT_SOFT,
                  font=theme.font(9), anchor="w", bd=0,
                  **({"width": label_width} if label_width else {})).pack(side="left")
        self.entry = Entry(self, textvariable=self.var, width=width,
                           show="•" if secret else None,
                           bg=theme.SURFACE_2, fg=theme.TEXT,
                           insertbackground=theme.ROSE,
                           selectbackground=theme.ROSE_TINT,
                           selectforeground=theme.TEXT,
                           highlightthickness=1, highlightbackground=theme.LINE,
                           highlightcolor=theme.ROSE,
                           relief="flat", bd=0, font=theme.font(10))
        self.entry.pack(fill="x", ipady=theme.s(7))
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        if placeholder:
            self.set_placeholder(placeholder)

    def _on_focus_in(self, _event=None) -> None:
        self.entry.configure(highlightbackground=theme.ROSE)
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
    """Pill switch with keyboard focus; keeps the old get()/set() contract."""

    def __init__(self, master, label: str, initial: bool = False,
                 command: Callable[[], None] | None = None, size: int = 10):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.var = BooleanVar(value=bool(initial))
        self._command = command
        self._hovered = False
        self._focused = False
        self._track_w = theme.s(38)
        self._track_h = theme.s(22)
        self._canvas = Canvas(self, width=self._track_w, height=self._track_h,
                              bg=bg, highlightthickness=0, bd=0, cursor="hand2",
                              takefocus=1)
        self._canvas.pack(side="left", padx=(0, theme.s(9)))
        self._label = Label(self, text=label, bg=bg, fg=theme.TEXT,
                            font=theme.font(size), anchor="w", bd=0,
                            cursor="hand2")
        self._label.pack(side="left")
        for widget in (self._canvas, self._label):
            widget.bind("<Button-1>", self._click)
            widget.bind("<Enter>", lambda _e: self._hover(True))
            widget.bind("<Leave>", lambda _e: self._hover(False))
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
        w, h = self._track_w, self._track_h
        c.delete("all")
        on = bool(self.var.get())
        fill = theme.ROSE if on else (
            _mix(theme.SURFACE_3, theme.INK, 0.30) if self._hovered
            else _mix(theme.SURFACE_3, theme.INK, 0.20))
        _rounded(c, 1, theme.s(3), w - 1, h - theme.s(3), (h - theme.s(6)) / 2,
                 fill=fill, outline="")
        d = theme.s(12)
        cy = h / 2
        cx = w - theme.s(7) - d / 2 if on else theme.s(7) + d / 2
        c.create_oval(cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2,
                      fill="#ffffff", outline="")
        if self._focused:
            _rounded(c, 0, 1, w, h - 1, (h - 2) / 2, fill="",
                     outline=theme.ROSE, width=1)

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
    """Custom dropdown styled like a flat input; keeps get()/set()/set_values()."""

    def __init__(self, master, label: str, values: list[tuple[str, str]],
                 current: str = "", on_change: Callable[[str], None] | None = None,
                 width: int = 42):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._values = list(values)
        self.labels = [text for text, _ in values]
        self.var = StringVar()
        self._on_change = on_change
        self._hovered = False
        self._focused = False
        self._state = "normal"
        self._bg = bg
        if label:
            Label(self, text=label, bg=bg, fg=theme.TEXT_SOFT,
                  font=theme.font(9), anchor="w", bd=0).pack(
                      fill="x", pady=(0, theme.s(5)))
        self.canvas = Canvas(self, width=theme.s(width * 9), height=theme.s(36),
                             bg=bg, highlightthickness=0, bd=0, cursor="hand2",
                             takefocus=1)
        self.canvas.pack(fill="x")
        self.menu = Menu(self, tearoff=0, bg=theme.SURFACE, fg=theme.TEXT,
                         activebackground=theme.INK, activeforeground=theme.ON_INK,
                         activeborderwidth=0, bd=1, relief="solid",
                         font=theme.font(10))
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
        bg = theme.SURFACE_2 if disabled else (
            _mix(theme.SURFACE_2, theme.INK, 0.04) if self._hovered else theme.SURFACE_2)
        c.delete("all")
        _rounded(c, 1, 1, w - 1, h - 1, theme.s(4),
                 fill=bg, outline=theme.LINE, width=1)
        fg = theme.MUTED if disabled else theme.TEXT
        c.create_text(theme.s(12), h / 2, text=self.var.get() or "请选择", fill=fg,
                      font=theme.font(10), anchor="w")
        cx, cy = w - theme.s(14), h / 2
        c.create_line(cx - theme.s(4), cy - theme.s(2), cx, cy + theme.s(2),
                      cx + theme.s(4), cy - theme.s(2), fill=theme.MUTED,
                      width=theme.s(1.4), capstyle="round", joinstyle="round")
        if self._focused and not disabled:
            _rounded(c, 1, 1, w - 1, h - 1, theme.s(4), fill="",
                     outline=theme.ROSE, width=2)
        c.configure(cursor="" if disabled else "hand2")

    def _popup(self, _event=None) -> None:
        if self._state == "disabled":
            return "break"
        try:
            self.canvas.focus_set()
        except Exception:
            pass
        self.menu.delete(0, "end")
        for text in self.labels:
            self.menu.add_command(label=text, command=lambda t=text: self._select(t))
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
        self.var.set(self.labels[0] if self.labels else "")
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
    """Track-and-thumb slider; keeps get()/set() semantics."""

    def __init__(self, master, label: str, lo: float, hi: float,
                 initial: float, *, resolution: float = 0.05):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.lo, self.hi, self.resolution = lo, hi, resolution
        self.var = DoubleVar(value=initial)
        head = Frame(self, bg=bg, bd=0)
        head.pack(fill="x", pady=(0, theme.s(4)))
        Label(head, text=label, bg=bg, fg=theme.TEXT_SOFT,
              font=theme.font(9), anchor="w", bd=0).pack(side="left")
        self.value_label = Label(head, text="", bg=bg, fg=theme.ROSE,
                                 font=theme.font(9, True, mono=True),
                                 anchor="e", bd=0)
        self.value_label.pack(side="right")
        self.canvas = Canvas(self, width=1, height=theme.s(24), bg=bg,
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
        half = theme.s(2)
        thumb = theme.s(7)
        c.delete("all")
        _rounded(c, 0, cy - half, w, cy + half, half, fill=theme.SURFACE_3)
        if ratio > 0.005:
            _rounded(c, 0, cy - half, max(half * 2, w * ratio), cy + half, half,
                     fill=theme.ROSE)
        x = min(w - thumb, max(thumb, w * ratio))
        c.create_oval(x - thumb, cy - thumb, x + thumb, cy + thumb,
                      fill=theme.SURFACE, outline=theme.ROSE, width=2)
        if self._focused:
            c.create_oval(x - thumb - 3, cy - thumb - 3, x + thumb + 3, cy + thumb + 3,
                          outline=theme.ROSE, width=1)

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
    """Read-only ink terminal with quiet level tinting."""

    def __init__(self, master, height: int = 12):
        bg = _bg_of(master, theme.SURFACE)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.text = Text(self, height=height, bg=theme.INK, fg=theme.ON_INK_SOFT,
                         insertbackground=theme.ON_INK, relief="flat", borderwidth=0,
                         highlightthickness=0, font=theme.font(9),
                         padx=theme.s(14), pady=theme.s(12), wrap="word",
                         selectbackground=theme.ROSE_DEEP,
                         selectforeground="#ffffff")
        self.text.configure(state="disabled")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("client", foreground="#F4A9BC")
        self.text.tag_configure("voice", foreground=theme.AMBER_BRIGHT)
        self.text.tag_configure("error", foreground=theme.ERR_BRIGHT)
        self.text.tag_configure("warn", foreground=theme.AMBER_BRIGHT)
        self.text.tag_configure("ok", foreground=theme.TEAL_BRIGHT)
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


class _SegTab(Canvas):
    """Underline tab used by Segmented."""

    def __init__(self, master, text: str, *, bg: str, on_click: Callable[[], None]):
        self._text = text
        self._bg = bg
        self._on_click = on_click
        self._font = theme.font(10)
        self._font_active = theme.font(10, True)
        self._active = False
        self._hover = False
        self._focused = False
        width = _text_width(master, text, self._font_active) + theme.s(26)
        super().__init__(master, width=width, height=theme.s(38), bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", lambda _e: self._click())
        self.bind("<Enter>", lambda _e: self._hover_on(True))
        self.bind("<Leave>", lambda _e: self._hover_on(False))
        self.bind("<FocusIn>", lambda _e: self._focus_on(True))
        self.bind("<FocusOut>", lambda _e: self._focus_on(False))
        self.bind("<Return>", lambda _e: self._click())
        self.bind("<space>", lambda _e: self._click())

    def _click(self):
        try:
            self.focus_set()
        except Exception:
            pass
        self._on_click()

    def _hover_on(self, on: bool) -> None:
        self._hover = on
        self._draw()

    def _focus_on(self, on: bool) -> None:
        self._focused = on
        self._draw()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self._draw()

    def _draw(self) -> None:
        w, h = max(2, self.winfo_width()), max(2, self.winfo_height())
        self.delete("all")
        fg = theme.TEXT if self._active else (theme.TEXT if self._hover else theme.MUTED)
        self.create_text(w / 2, h / 2 - theme.s(1), text=self._text, fill=fg,
                         font=self._font_active if self._active else self._font,
                         anchor="center")
        if self._active:
            self.create_rectangle(theme.s(7), h - theme.s(3), w - theme.s(7),
                                  h - theme.s(1), fill=theme.ROSE, outline="")
        if self._focused:
            self.create_rectangle(theme.s(3), theme.s(2), w - theme.s(3),
                                  h - theme.s(3), outline=theme.ROSE, width=1)


class Segmented(Frame):
    """Underline tab strip (no pill soup); keeps current/select()."""

    def __init__(self, master, items: list[tuple[str, str]], on_select):
        bg = _bg_of(master, theme.BG)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._on_select = on_select
        self._current = items[0][0]
        self._buttons: dict[str, _SegTab] = {}
        self._line = Frame(self, bg=theme.LINE, height=1)
        self._line.pack(side="bottom", fill="x", pady=(theme.s(1), 0))
        for key, label in items:
            tab = _SegTab(self, label, bg=bg, on_click=lambda k=key: self.select(k))
            tab.pack(side="left", padx=(0, theme.s(4)))
            self._buttons[key] = tab
        self._buttons[self._current].set_active(True)

    @property
    def current(self) -> str:
        return self._current

    def select(self, key: str) -> None:
        if key not in self._buttons:
            return
        self._current = key
        for k, btn in self._buttons.items():
            btn.set_active(k == key)
        self._on_select(key)


class SlimScrollbar(Canvas):
    """Ink-free slim scrollbar: quiet at rest, visible only when scrollable."""

    def __init__(self, master, command, *, orient: str = "vertical"):
        self.orient = "horizontal" if str(orient).startswith("h") else "vertical"
        self._command = command
        self._first, self._last = 0.0, 1.0
        self._hover = False
        self._drag: tuple[int, float] | None = None
        bg = _bg_of(master)
        if self.orient == "vertical":
            width, height = theme.s(10), 1
        else:
            width, height = 1, theme.s(10)
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda _e: self._wheel_units(-3))
        self.bind("<Button-5>", lambda _e: self._wheel_units(3))

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        self._draw()

    def set(self, first, last) -> None:
        try:
            self._first, self._last = float(first), float(last)
        except (TypeError, ValueError):
            self._first, self._last = 0.0, 1.0
        self._draw()

    def _draw(self) -> None:
        w, h = max(2, self.winfo_width()), max(2, self.winfo_height())
        self.delete("all")
        span = self._last - self._first
        if span >= 0.999 or span <= 0.0:
            return
        color = theme.MUTED if self._hover else "#B8B1A5"
        if self.orient == "vertical":
            pad = theme.s(3)
            lo, hi = pad + (h - 2 * pad) * self._first, pad + (h - 2 * pad) * self._last
            hi = max(hi, lo + theme.s(22))
            hi = min(hi, h - pad)
            lo = min(lo, hi - theme.s(22)) if hi - lo < theme.s(22) else lo
            _rounded(self, theme.s(3), lo, w - theme.s(3), hi,
                     (w - 2 * theme.s(3)) / 2, fill=color)
        else:
            pad = theme.s(3)
            lo, hi = pad + (w - 2 * pad) * self._first, pad + (w - 2 * pad) * self._last
            hi = max(hi, lo + theme.s(22))
            hi = min(hi, w - pad)
            lo = min(lo, hi - theme.s(22)) if hi - lo < theme.s(22) else lo
            _rounded(self, lo, theme.s(3), hi, h - theme.s(3),
                     (h - 2 * theme.s(3)) / 2, fill=color)

    def _press(self, event) -> None:
        length = max(1, self.winfo_height() if self.orient == "vertical" else self.winfo_width())
        pos = event.y if self.orient == "vertical" else event.x
        frac = max(0.0, min(1.0, pos / length))
        span = self._last - self._first
        lo = self._first - span / 2
        hi = self._last - span / 2
        if not (lo <= frac <= hi):
            target = max(0.0, min(1.0 - span, frac - span / 2))
            try:
                self._command("moveto", target)
            except Exception:
                pass
        self._drag = (pos, self._first)

    def _motion(self, event) -> None:
        if self._drag is None:
            return
        pos0, first0 = self._drag
        pos = event.y if self.orient == "vertical" else event.x
        length = max(1, self.winfo_height() if self.orient == "vertical" else self.winfo_width())
        span = self._last - self._first
        target = max(0.0, min(1.0 - span, first0 + (pos - pos0) / length))
        try:
            self._command("moveto", target)
        except Exception:
            pass

    def _release(self, _event=None) -> None:
        self._drag = None

    def _wheel(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            self._wheel_units(-3 if delta > 0 else 3)
        return "break"

    def _wheel_units(self, units: int):
        try:
            self._command("scroll", units, "units")
        except Exception:
            pass
        return "break"


class ScrollableFrame(Frame):
    """Vertically scrollable container; add content to `.body`.

    ``fill_height`` stretches the paper to the viewport so a short page never
    leaves an awkward clipped strip.  Call ``refresh()`` after changing dynamic
    content height (the history detail does this).
    """

    def __init__(self, master, *, bg: str = theme.BG, fill_height: bool = True):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.bg = bg
        self._fill_height = bool(fill_height)
        self._target_height = 0
        self._syncing = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = SlimScrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(theme.s(4), 0))
        self.body = Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda _e: self._scroll_units(-3))
        self.canvas.bind("<Button-5>", lambda _e: self._scroll_units(3))

    def refresh(self) -> None:
        """Recompute the embedded frame's height after content changes."""
        self.update_idletasks()
        self._fit_width(self.canvas.winfo_width())
        self._fit_height()

    def _on_body_configure(self, _event=None) -> None:
        if self._syncing:
            return
        try:
            self._fit_width(self.canvas.winfo_width())
            self._fit_height()
        except Exception:
            pass

    def _on_canvas_configure(self, event) -> None:
        try:
            self._fit_width(event.width)
            self._fit_height(event.height)
        except Exception:
            pass

    def _fit_width(self, width: int) -> None:
        if width <= 1:
            return
        self._syncing = True
        try:
            self.canvas.itemconfigure(self._window, width=width)
        finally:
            self._syncing = False

    def _fit_height(self, viewport: int | None = None) -> None:
        viewport = int(viewport if viewport is not None else self.canvas.winfo_height())
        if viewport <= 1:
            return
        try:
            natural = max(1, int(self.body.winfo_reqheight()))
        except Exception:
            natural = viewport
        target = max(natural, viewport) if self._fill_height else natural
        if target != self._target_height:
            self._target_height = target
            self._syncing = True
            try:
                self.canvas.itemconfigure(self._window, height=target)
            finally:
                self._syncing = False
        width = max(1, self.canvas.winfo_width())
        self.canvas.configure(scrollregion=(0, 0, width, target))

    def _scroll_units(self, units: int):
        self.canvas.yview_scroll(units, "units")
        return "break"

    def _on_wheel(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            if getattr(event, "state", 0) & 0x0001:
                return "break"
            return self._scroll_units(-3 if delta > 0 else 3)
        return "break"

    def bind_wheel_to_children(self) -> None:
        """Route wheel events over nested widgets to this scroll container."""
        for widget in self._walk(self.body):
            if isinstance(widget, (ttk.Treeview, Text, Listbox, SlimScrollbar)):
                continue
            widget.bind("<MouseWheel>", self._on_wheel, add="+")
            widget.bind("<Button-4>", lambda _e: self._scroll_units(-3), add="+")
            widget.bind("<Button-5>", lambda _e: self._scroll_units(3), add="+")

    @staticmethod
    def _walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from ScrollableFrame._walk(child)


class PageHeader(Frame):
    """Editorial page title with a rose rule and optional right-side actions."""

    def __init__(self, master, title: str, subtitle: str = "", *, right=None):
        bg = _bg_of(master, theme.BG)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.columnconfigure(0, weight=1)
        left = Frame(self, bg=bg, bd=0)
        left.grid(row=0, column=0, sticky="w")
        mark = Frame(left, bg=theme.ROSE, width=theme.s(4), height=theme.s(42),
                     bd=0, highlightthickness=0)
        mark.pack(side="left", padx=(0, theme.s(12)), anchor="n")
        mark.pack_propagate(False)
        titles = Frame(left, bg=bg, bd=0)
        titles.pack(side="left", anchor="w")
        Label(titles, text=title, bg=bg, fg=theme.TEXT,
              font=theme.font(17, True), anchor="w", bd=0,
              highlightthickness=0).pack(anchor="w")
        if subtitle:
            Label(titles, text=subtitle, bg=bg, fg=theme.MUTED,
                  font=theme.font(9), anchor="w", bd=0, justify="left",
                  highlightthickness=0).pack(anchor="w", pady=(theme.s(1), 0))
        if right is not None:
            right(self, bg).grid(row=0, column=1, sticky="e", padx=(theme.s(14), 0))


def _dialog(master, title: str, message: str, *, confirm: bool = False,
            ok_label: str = "") -> bool:
    """In-app modal dialog with keyboard support; falls back to messagebox."""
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
        card = Card(win, pad=24, radius=7, bg=theme.SURFACE,
                    border=theme.LINE_STRONG, accent=theme.ROSE)
        card.pack(padx=1, pady=1)
        card.canvas.configure(bg=theme.BG)
        body = card.body
        body.columnconfigure(0, weight=1)
        Label(body, text=title, bg=theme.SURFACE, fg=theme.TEXT,
              font=theme.font(14, True), anchor="w").grid(row=0, column=0, sticky="w")
        Label(body, text=message, bg=theme.SURFACE, fg=theme.TEXT_SOFT,
              font=theme.font(10), wraplength=theme.s(420), justify="left", anchor="w"
              ).grid(row=1, column=0, sticky="w", pady=(theme.s(14), theme.s(22)))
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

        ok_button = Button(bar, ok_label or ("确定" if confirm else "知道了"),
                           variant="primary", command=lambda: close(True))
        if confirm:
            Button(bar, "取消", variant="ghost", command=lambda: close(False)
                   ).pack(side="right", padx=(theme.s(8), 0))
        ok_button.pack(side="right")
        win.bind("<Escape>", lambda _e: close(False))
        win.bind("<Return>", lambda _e: close(True))
        win.bind("<KP_Enter>", lambda _e: close(True))
        win.protocol("WM_DELETE_WINDOW", lambda: close(False))

        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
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
        card = Card(win, pad=24, radius=7, bg=theme.SURFACE,
                    border=theme.LINE_STRONG, accent=theme.ROSE)
        card.pack(padx=1, pady=1)
        card.canvas.configure(bg=theme.BG)
        body = card.body
        body.columnconfigure(0, weight=1)
        Label(body, text=title, bg=theme.SURFACE, fg=theme.TEXT,
              font=theme.font(14, True), anchor="w").grid(row=0, column=0, sticky="w")
        Label(body, text=message, bg=theme.SURFACE, fg=theme.TEXT_SOFT,
              font=theme.font(10), wraplength=theme.s(440), justify="left", anchor="w"
              ).grid(row=1, column=0, sticky="w", pady=(theme.s(14), theme.s(22)))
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
            btn.pack(side="right", padx=(theme.s(8), 0))
            if value == options[0][0]:
                primary = btn
        win.bind("<Escape>", lambda _e: close(""))
        win.protocol("WM_DELETE_WINDOW", lambda: close(""))
        if primary is not None:
            win.bind("<Return>", lambda _e: close(options[0][0]))
            win.bind("<KP_Enter>", lambda _e: close(options[0][0]))

        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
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
        "是否将当前对局保存为「中途对局」后再切换？\n"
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
