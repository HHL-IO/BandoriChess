"""Visual tokens shared by the modern desktop console.

Palette mirrors bandori_chess/static/styles.css so the launcher feels like part
of the same product: deep ink surfaces, warm cream text, amber chess accents and
a soft character violet/rose highlight.
"""
from __future__ import annotations

import ctypes
import os
from tkinter import font as tkfont
from tkinter import ttk

# Surfaces (web styles.css --ink-*)
BG = "#0f1117"
SIDEBAR = "#14171f"
SURFACE = "#181c25"
SURFACE_2 = "#212632"
SURFACE_3 = "#2a3040"
LINE = "#333a4b"
LINE_SOFT = "#262c39"

# Ink
TEXT = "#f5f3ee"
TEXT_SOFT = "#cfcdc6"
MUTED = "#9d9cab"

# Accents
ACCENT = "#f6b94b"          # --amber, chess gold
ACCENT_DIM = "#6b5227"
GIRL = "#c58ad9"            # Bandori rose-violet
GIRL_DIM = "#483354"
OK = "#7cb556"              # --go
WARN = "#f6b94b"
ERR = "#e0584f"             # --danger

FONT_FAMILY = "Segoe UI Variable Text"
FONT_DISPLAY = "Segoe UI Variable Display"
FONT_MONO = "Cascadia Mono"

# DPI scaling factor relative to a 96-DPI (100%) display. Font sizes are in
# points and scale automatically via `tk scaling`; fixed pixel dimensions go
# through s() so the layout stays proportional on 4K/200% screens.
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


STATUS_COLORS = {
    "running": OK,
    "external": WARN,
    "starting": WARN,
    "stopped": MUTED,
    "error": ERR,
}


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


def apply_theme(root) -> None:
    """Configure the few remaining ttk widgets (tables, scrollbars)."""
    set_scale(root)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(".", background=BG, foreground=TEXT, borderwidth=0,
                    font=font(10))
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=SURFACE, foreground=TEXT, font=font(10))

    style.configure("Treeview", background=SURFACE_2, fieldbackground=SURFACE_2,
                    foreground=TEXT_SOFT, borderwidth=0, rowheight=s(28),
                    font=font(9))
    style.configure("Treeview.Heading", background=SURFACE, foreground=MUTED,
                    relief="flat", borderwidth=0, padding=(s(8), s(7)),
                    font=font(9, True))
    style.map("Treeview", background=[("selected", GIRL_DIM)],
              foreground=[("selected", TEXT)])
    style.map("Treeview.Heading", background=[("active", SURFACE_3)])

    style.configure("Vertical.TScrollbar", background=SURFACE_3,
                    troughcolor=SURFACE_2, borderwidth=0, arrowsize=12,
                    relief="flat")
    style.map("Vertical.TScrollbar", background=[("active", LINE)])
