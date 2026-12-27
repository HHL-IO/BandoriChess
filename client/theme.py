"""Visual tokens for the "Encore" desktop console.

The console is the backstage half of Bandori Chess: warm paper, ink, and a
stage-light rose.  The game window stays dark and after-hours; this manager's
clipboard is bright so the two roles read as one live house.

All coordinates are logical pixels multiplied through ``s()``; Tk fonts are in
points and scale with the system DPI.
"""
from __future__ import annotations

import ctypes
import os
from tkinter import font as tkfont
from tkinter import ttk

# ── Paper & ink ─────────────────────────────────────────────────────────────
BG = "#F2EFE8"
SIDEBAR = "#EAE6DD"
SURFACE = "#FBF9F4"
SURFACE_2 = "#F0ECE4"
SURFACE_3 = "#E4DFD5"
LINE = "#D4CEC2"
LINE_SOFT = "#E2DDD3"
LINE_STRONG = "#18171F"

INK = "#131118"
INK_2 = "#1D1A24"
INK_3 = "#2B2734"
ON_INK = "#F7F3EB"
ON_INK_SOFT = "#C7C1CE"
ON_INK_MUTED = "#928C9E"
LINE_INK = "#35313F"

# ── Text on paper ───────────────────────────────────────────────────────────
TEXT = "#18171F"
TEXT_SOFT = "#4C4856"
MUTED = "#817B89"

# ── Signals ─────────────────────────────────────────────────────────────────
ROSE = "#E83E66"
ROSE_HOVER = "#F45B7F"
ROSE_DEEP = "#B9244A"
ROSE_TINT = "#F9DCE4"
TEAL = "#178278"
TEAL_BRIGHT = "#4DD3C3"
TEAL_TINT = "#DDF2ED"
AMBER = "#B87A1F"
AMBER_BRIGHT = "#F2C36B"
ERR = "#BE3A35"
ERR_BRIGHT = "#F5827B"
DANGER_BG = "#F6DEE0"
DANGER_FG = "#9E1F3E"

# Legacy semantic aliases used by pages and earlier callers.
ACCENT = ROSE
ACCENT_DIM = "#F2C4CF"
GIRL = ROSE
GIRL_DIM = ROSE_TINT
OK = TEAL
WARN = AMBER

STATUS_COLORS = {
    "running": TEAL,
    "external": AMBER,
    "starting": AMBER,
    "stopped": MUTED,
    "error": ERR,
}
STATUS_ON_INK = {
    "running": TEAL_BRIGHT,
    "external": AMBER_BRIGHT,
    "starting": AMBER_BRIGHT,
    "stopped": "#A7A1B2",
    "error": ERR_BRIGHT,
}

# Preferred families, resolved against the fonts Tk can actually see.  Asking
# Tk for a family it does not know (e.g. "Segoe UI Variable Text") silently
# falls back to Songti, which is what made the old console look dated.
FONT_FAMILY = "Noto Sans SC"
FONT_DISPLAY = "Inter"
FONT_MONO = "Cascadia Mono"
_BODY_FAMILIES = ("Noto Sans SC", "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI")
_DISPLAY_FAMILIES = ("Inter", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")
_MONO_FAMILIES = ("Cascadia Mono", "Consolas", "Courier New")

# DPI scaling factor relative to a 96-DPI (100%) display.
UI_SCALE = 1.0


def set_scale(root) -> float:
    global UI_SCALE
    try:
        UI_SCALE = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except Exception:
        UI_SCALE = 1.0
    return UI_SCALE


def s(value: float) -> int:
    return max(1, int(round(value * UI_SCALE)))


def resolve_fonts(root) -> tuple[str, str, str]:
    """Pick installed families once a Tk interpreter exists."""
    global FONT_FAMILY, FONT_DISPLAY, FONT_MONO
    try:
        available = set(tkfont.families(root))
    except Exception:
        return FONT_FAMILY, FONT_DISPLAY, FONT_MONO

    def pick(candidates, fallback):
        for name in candidates:
            if name in available:
                return name
        return fallback

    FONT_FAMILY = pick(_BODY_FAMILIES, FONT_FAMILY)
    FONT_DISPLAY = pick(_DISPLAY_FAMILIES, FONT_DISPLAY)
    FONT_MONO = pick(_MONO_FAMILIES, FONT_MONO)
    return FONT_FAMILY, FONT_DISPLAY, FONT_MONO


def font(size: int = 10, bold: bool = False, *, mono: bool = False,
         display: bool = False):
    family = FONT_MONO if mono else (FONT_DISPLAY if display else FONT_FAMILY)
    return (family, size, "bold" if bold else "normal")


def tk_font(root, size: int = 10, bold: bool = False, *, mono: bool = False):
    family, sz, weight = font(size, bold, mono=mono)
    return tkfont.Font(family=family, size=sz, weight=weight)


def enable_dpi_awareness() -> None:
    """Make Tk text crisp on high-DPI Windows screens."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_scaling(root) -> None:
    """Match Tk point scaling with the system DPI."""
    if os.name != "nt":
        return
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if 72 <= dpi <= 480:
            root.tk.call("tk", "scaling", round(dpi / 72.0, 4))
    except Exception:
        pass


def mix(c1: str, c2: str, t: float) -> str:
    """Blend two #rrggbb colors; t=0 -> c1, t=1 -> c2."""
    try:
        a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(
            max(0, min(255, round(x + (y - x) * t))) for x, y in zip(a, b)
        )
    except (ValueError, IndexError):
        return c1


def apply_theme(root) -> None:
    """Resolve fonts and configure the few ttk widgets (tables, fallbacks)."""
    set_scale(root)
    resolve_fonts(root)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(".", background=BG, foreground=TEXT, borderwidth=0,
                    font=font(10))
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=SURFACE, foreground=TEXT, font=font(10))

    # Tables: editorial rows on paper, no bevels or dotted focus chrome.
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE,
                    foreground=TEXT_SOFT, borderwidth=0, relief="flat",
                    rowheight=s(29), font=font(9))
    style.configure("Treeview.Heading", background=SURFACE, foreground=MUTED,
                    relief="flat", borderwidth=0, padding=(s(8), s(7)),
                    font=font(9, True))
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.map("Treeview",
              background=[("selected", ROSE_TINT)],
              foreground=[("selected", TEXT)])
    style.map("Treeview.Heading", background=[("active", SURFACE_2)])

    # Legacy ttk scrollbar styling (the console uses its own slim scrollbar).
    style.configure("Vertical.TScrollbar", background=LINE, troughcolor=SURFACE_2,
                    borderwidth=0, arrowsize=12, relief="flat")
    style.map("Vertical.TScrollbar", background=[("active", MUTED)])
