"""Environment probes for the standalone WebView2 game window.

Kept free of tkinter so the console and the diagnostics report can share it.
"""
from __future__ import annotations

import os
from pathlib import Path

_WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def viewer_available() -> bool:
    """True when the compiled game-window component can be launched."""
    try:
        from client import browser
        return browser._viewer_exe().is_file()
    except Exception:
        return False


def webview2_runtime_installed() -> bool | None:
    """True/False on Windows; None when the check does not apply or fails."""
    if os.name != "nt":
        return None
    try:
        import winreg
    except Exception:
        return None
    keys = (
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_CURRENT_USER,
         rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
    )
    for root, path in keys:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _kind = winreg.QueryValueEx(key, "pv")
                if str(version or "").strip() and str(version).strip() != "0.0.0.0":
                    return True
        except OSError:
            continue
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base and (Path(base) / "Microsoft" / "EdgeWebView" / "Application").is_dir():
            return True
    return False


def game_window_status() -> dict:
    """Read-only summary for the service page and diagnostics report."""
    installed = viewer_available()
    runtime = webview2_runtime_installed()
    if not installed:
        text = "缺少窗口组件（可运行 tools/build_exe.py --viewer-only）"
        level = "missing"
    elif runtime is False:
        text = "缺少 WebView2 Runtime（请安装或改用系统浏览器）"
        level = "missing-runtime"
    elif runtime is None:
        text = "独立对弈窗口可用"
        level = "ready"
    else:
        text = "独立对弈窗口就绪"
        level = "ready"
    return {"available": installed, "runtime": runtime, "text": text, "level": level}
