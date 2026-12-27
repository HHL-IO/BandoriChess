"""Build a windowed Windows app folder that does not unpack into TEMP at launch.

The EXE bundles Python, Tkinter, the backend package and public WebGL2 assets,
but never private/ or .runtime/. Place the EXE next to the game's private/ data
directory (or set BANDORI_CHESS_HOME / 项目目录 in the UI).
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
from urllib.request import urlretrieve
from zipfile import ZipFile

from PyInstaller.__main__ import run as pyinstaller_run


ROOT = Path(__file__).resolve().parents[1]
EXE_NAME = "BandoriChessConsole"
WEBVIEW_SDK = "1.0.3537.50"
WEBVIEW_SHA256 = "5ea526bbd728adda0da4d31219267e96460494a427e4894c4e09d9f320f4b9aa"


def build_game_viewer() -> Path:
    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("The Windows desktop bundle must be built using x64 Python on Windows.")
    cache = ROOT / ".runtime" / "webview-sdk"
    cache.mkdir(parents=True, exist_ok=True)
    sdk = cache / "sdk.nupkg"
    if not sdk.is_file():
        staging = sdk.with_suffix(".download")
        package = "microsoft.web.webview2"
        urlretrieve(f"https://api.nuget.org/v3-flatcontainer/{package}/{WEBVIEW_SDK}/"
                    f"{package}.{WEBVIEW_SDK}.nupkg", staging)
        staging.replace(sdk)
    if hashlib.sha256(sdk.read_bytes()).hexdigest() != WEBVIEW_SHA256:
        raise SystemExit(f"WebView2 SDK checksum mismatch: {sdk}")
    out = ROOT / ".runtime" / "game-viewer-build"
    out.mkdir(parents=True, exist_ok=True)
    members = (
        "lib/net462/Microsoft.Web.WebView2.Core.dll",
        "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
        "runtimes/win-x64/native/WebView2Loader.dll",
        "LICENSE.txt", "NOTICE.txt",
    )
    with ZipFile(sdk) as archive:
        for member in members:
            (out / Path(member).name).write_bytes(archive.read(member))
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([
        str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
        f"/out:{out / 'BandoriChessGame.exe'}",
        *[f"/reference:{out / Path(member).name}" for member in members[:2]],
        str(ROOT / "tools" / "GameWindow.cs"),
    ], check=True)
    return out


VERSION_FILE_CONTENT = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(2, 1, 0, 0),
    prodvers=(2, 1, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([StringTable('040904b0', [
      StringStruct('CompanyName', 'Bandori Chess'),
      StringStruct('FileDescription', 'Bandori Chess Console'),
      StringStruct('FileVersion', '2.1.0.0'),
      StringStruct('InternalName', 'BandoriChessConsole'),
      StringStruct('OriginalFilename', 'BandoriChessConsole.exe'),
      StringStruct('ProductName', 'Bandori Chess Console'),
      StringStruct('ProductVersion', '2.1.0.0'),
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy-root", action="store_true",
                        help="Also publish the app folder as 桌面对弈-WebView2 in the project root")
    parser.add_argument("--console", action="store_true",
                        help="Build a console debug variant (shows tracebacks)")
    parser.add_argument("--viewer-only", action="store_true",
                        help="Build the viewer component for start_client.vbs")
    args = parser.parse_args()

    viewer_dir = build_game_viewer()
    if args.viewer_only:
        print(f"Game viewer ready: {viewer_dir}")
        return
    work = ROOT / ".runtime" / "exe-build"
    dist = ROOT / "dist"
    work.mkdir(parents=True, exist_ok=True)
    dist.mkdir(parents=True, exist_ok=True)
    version_file = work / "version.txt"
    version_file.write_text(VERSION_FILE_CONTENT, encoding="utf-8")

    sep = os.pathsep
    name = EXE_NAME + ("_debug" if args.console else "")
    pyinstaller_run([
        "--noconfirm", "--onedir",
        "--console" if args.console else "--windowed",
        "--name", name,
        "--distpath", str(dist),
        "--workpath", str(work / "work"),
        "--specpath", str(work),
        "--paths", str(ROOT),
        "--hidden-import", "bandori_chess.server",
        "--hidden-import", "client.ui.shell",
        "--exclude-module", "numpy",
        "--exclude-module", "PIL",
        "--exclude-module", "cryptography",
        "--exclude-module", "psutil",
        "--exclude-module", "soundfile",
        "--exclude-module", "setuptools",
        "--exclude-module", "win32",
        "--add-data", f"{ROOT / 'bandori_chess' / 'static'}{sep}bandori_chess/static",
        "--add-data", f"{ROOT / 'web_stage' / 'public'}{sep}web_stage/public",
        "--add-data", f"{viewer_dir}{sep}game_viewer",
        "--version-file", str(version_file),
        *(["--icon", str(ROOT / "private" / "logo.ico")] if (ROOT / "private" / "logo.ico").is_file() else []),
        str(ROOT / "tools" / "exe_entry.py"),
    ])

    app = dist / name
    exe = app / f"{name}.exe"
    if not exe.is_file():
        raise SystemExit(f"Build failed: {exe} not found")
    print(f"EXE ready: {exe} ({exe.stat().st_size / 1024 / 1024:.1f} MiB)")
    if args.copy_root:
        target = ROOT / "桌面对弈-WebView2"
        shutil.copytree(app, target, dirs_exist_ok=True)
        print(f"Published: {target / exe.name}")


if __name__ == "__main__":
    main()
