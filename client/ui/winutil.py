"""Windows-only window polish for the Tk console.

* Tk registers both ``TkTopLevel`` and ``TkChild`` (each Tk widget has a native
  child HWND) with ``CS_HREDRAW | CS_VREDRAW``.  Windows then invalidates and
  repaints the whole window on every live-resize step; with ~450 native child
  windows that is the source of the "drag the border and it freezes, then
  jumps" feel.  Tk widgets already redraw themselves from ``<Configure>``, so
  clearing those two bits on both classes makes live resizing cheap without
  touching layout code.  Call it before building the pages (and once after) so
  child windows are created under the cleaned-up ``TkChild`` class.
* The default light caption bar above the dark "stage" header breaks the
  composition.  DWM attributes let Windows 11 paint the caption in ink; older
  systems fall back to a plain dark caption.

Every function is a no-op returning ``False`` off Windows.
"""
from __future__ import annotations

import ctypes
import os

_GCL_STYLE = -26
_CS_VREDRAW = 0x0001
_CS_HREDRAW = 0x0002

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
_DWMWA_BORDER_COLOR = 34
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36
_REPAINT_CLASSES = ("TkTopLevel", "TkChild")


def _debug(message: str) -> None:
    """Opt-in diagnostics for frozen builds; set BANDORI_CHESS_WINUTIL_DEBUG to a file path."""
    path = os.environ.get("BANDORI_CHESS_WINUTIL_DEBUG", "")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except OSError:
        pass


def _user32():
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    getter = getattr(user32, "GetClassLongPtrW", user32.GetClassLongW)
    setter = getattr(user32, "SetClassLongPtrW", user32.SetClassLongW)
    getter.argtypes = [wintypes.HWND, ctypes.c_int]
    getter.restype = ctypes.c_size_t
    setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
    setter.restype = ctypes.c_size_t
    return user32, getter, setter


def top_level_hwnd(root) -> int:
    """Return the native top-level HWND that owns a Tk root, or 0."""
    if os.name != "nt":
        return 0
    try:
        user32, _getter, _setter = _user32()
        handle = int(root.winfo_id())
        for _ in range(8):
            parent = user32.GetParent(handle)
            if not parent:
                break
            handle = int(parent)
        return handle
    except Exception:
        return 0


def _tk_handles(root):
    """Map TkTopLevel/TkChild to one native HWND of each class, plus Win32 tools."""
    from ctypes import wintypes
    if os.name != "nt":
        return {}, None
    top = top_level_hwnd(root)
    if not top:
        return {}, None
    try:
        user32, getter, setter = _user32()
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        handles = {"TkTopLevel": top}

        def inspect(handle, _lparam):
            buf = ctypes.create_unicode_buffer(128)
            if user32.GetClassNameW(handle, buf, 128):
                name = buf.value
                if name in _REPAINT_CLASSES and name not in handles:
                    handles[name] = int(handle)
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(inspect)
        user32.EnumChildWindows.argtypes = [wintypes.HWND, type(callback), wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL
        user32.EnumChildWindows(top, callback, 0)
        return handles, (user32, getter, setter)
    except Exception:
        return {}, None


def window_class_style(root) -> int | None:
    """GCL_STYLE of the console's top-level window, for diagnostics."""
    styles = tk_class_styles(root)
    return styles.get("TkTopLevel")


def tk_class_styles(root) -> dict[str, int]:
    """Class styles for every Tk-owned window class in the console tree."""
    handles, tools = _tk_handles(root)
    if not handles or tools is None:
        return {}
    _user32_obj, getter, _setter = tools
    try:
        return {name: int(getter(handle, _GCL_STYLE)) for name, handle in handles.items()}
    except Exception:
        return {}


def enable_fast_resize(root) -> bool:
    """Clear CS_HREDRAW/CS_VREDRAW on TkTopLevel and TkChild.

    Returns True when every Tk class in the window tree is free of both bits.
    """
    if os.name != "nt":
        return False
    handles, tools = _tk_handles(root)
    if not handles or tools is None:
        return False
    _user32_obj, getter, setter = tools
    try:
        mask = ~(_CS_HREDRAW | _CS_VREDRAW)
        for handle in handles.values():
            style = int(getter(handle, _GCL_STYLE))
            wanted = style & mask
            if wanted != style:
                setter(handle, _GCL_STYLE, wanted)
        return all(not (style & (_CS_HREDRAW | _CS_VREDRAW))
                   for style in tk_class_styles(root).values())
    except Exception:
        return False


def _colorref(hex_color: str) -> int:
    """#RRGGBB -> Win32 COLORREF (0x00BBGGRR)."""
    text = str(hex_color).lstrip("#")
    r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    return r | (g << 8) | (b << 16)


def set_caption_theme(root, *, caption: str, text: str, border: str) -> bool:
    """Ask DWM to paint the title bar in the ink header colour."""
    if os.name != "nt":
        return False
    try:
        hwnd = top_level_hwnd(root)
        if not hwnd:
            return False
        dwm = None
        last_error = None
        for candidate in ("dwmapi", os.path.join(
                os.environ.get("SystemRoot", r"C:\Windows"), "System32", "dwmapi.dll")):
            try:
                dwm = ctypes.WinDLL(candidate)
                break
            except OSError as exc:
                last_error = exc
        if dwm is None:
            _debug(f"caption: cannot load dwmapi: {last_error}")
            return False
        dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
        ]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dark = ctypes.c_int(1)
        results = {}
        for attribute in (_DWMWA_USE_IMMERSIVE_DARK_MODE,
                          _DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
            results[attribute] = dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), attribute,
                ctypes.byref(dark), ctypes.sizeof(dark),
            )
        ok = results[_DWMWA_USE_IMMERSIVE_DARK_MODE] == 0 or \
            results[_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD] == 0
        for attribute, value in (
            (_DWMWA_CAPTION_COLOR, _colorref(caption)),
            (_DWMWA_TEXT_COLOR, _colorref(text)),
            (_DWMWA_BORDER_COLOR, _colorref(border)),
        ):
            color = ctypes.c_uint32(value)
            results[attribute] = dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), attribute,
                ctypes.byref(color), ctypes.sizeof(color),
            )
        _debug(f"caption: hwnd={hwnd} results={results}")
        return ok
    except Exception as exc:  # noqa: BLE001 - cosmetic, never fatal
        _debug(f"caption: exception {type(exc).__name__}: {exc}")
        return False
