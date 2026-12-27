"""Launch the desktop game viewer, independently of Chrome and Edge profiles."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit
import webbrowser

_LAUNCH_LOCK = threading.Lock()


@contextmanager
def _external_launch():
    bundle = getattr(sys, "_MEIPASS", None)
    if os.name != "nt" or not bundle:
        yield
        return
    import ctypes
    from ctypes import wintypes

    set_directory = ctypes.WinDLL("kernel32", use_last_error=True).SetDllDirectoryW
    set_directory.argtypes = [wintypes.LPCWSTR]
    set_directory.restype = wintypes.BOOL
    with _LAUNCH_LOCK:
        if not set_directory(None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            if not set_directory(bundle):
                raise ctypes.WinError(ctypes.get_last_error())


def _profile_dir(project_root: Path) -> Path:
    import ctypes

    elevated = ctypes.windll.shell32.IsUserAnAdmin()
    return (project_root / ".runtime" / "game-webview" /
            ("elevated" if elevated else "normal")).resolve()


def _viewer_exe() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    base = Path(bundle) / "game_viewer" if bundle else (
        Path(__file__).resolve().parents[1] / ".runtime" / "game-viewer-build")
    return base / "BandoriChessGame.exe"


def open_game(url: str, project_root: Path) -> subprocess.Popen | None:
    target = urlsplit(url)
    if (target.scheme != "http" or target.hostname not in ("127.0.0.1", "localhost", "::1")
            or target.username is not None or target.path != "/" or target.query or target.fragment):
        raise ValueError("对弈窗口只能打开本机对弈地址")
    if os.name != "nt":
        open_external(url)
        return None
    exe = _viewer_exe()
    if not exe.is_file():
        raise OSError("缺少独立对弈窗口组件。请使用打包版 EXE，或运行 tools/build_exe.py 构建。")
    profile = _profile_dir(project_root)
    # Keep inherited WebView2 development overrides from redirecting the runtime,
    # changing the data folder or enabling debugging in the user's game window.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("WEBVIEW2_")}
    with _external_launch():
        return subprocess.Popen([str(exe), url, str(profile), str(os.getpid())],
                                cwd=exe.parent, env=env, stdin=subprocess.DEVNULL)


def open_external(url: str) -> None:
    """The standalone web server's optional browser integration."""
    if not webbrowser.open(url):
        raise OSError(f"无法打开系统浏览器，请手动访问：{url}")


def activate_game(pid: int) -> None:
    """Bring back the already-open native window without creating another tab."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32")
    visitor = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsIconic.argtypes = [wintypes.HWND]
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user.SetForegroundWindow.argtypes = [wintypes.HWND]

    @visitor
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user.IsWindowVisible(hwnd):
            return True
        if user.IsIconic(hwnd):
            user.ShowWindow(hwnd, 9)  # SW_RESTORE
        user.SetForegroundWindow(hwnd)
        return False

    user.EnumWindows.argtypes = [visitor, wintypes.LPARAM]
    user.EnumWindows(visit, 0)
