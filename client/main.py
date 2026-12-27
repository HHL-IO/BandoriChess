"""Launch the desktop control panel (normally under pythonw.exe or the EXE)."""
from __future__ import annotations

from pathlib import Path
import traceback
from tkinter import messagebox


def main() -> None:
    try:
        from client.config import ClientConfigStore, config_path_for
        from client.paths import resolve_project_root
        initial_root = resolve_project_root()
        cfg = ClientConfigStore(config_path_for(initial_root)).load()
        root = resolve_project_root(cfg.project_root)
        from client.ui.shell import ControlPanel
        app = ControlPanel(root)
        app.mainloop()
    except Exception as exc:  # noqa: BLE001 - no console under pythonw/EXE
        try:
            from client.paths import resolve_project_root
            log = resolve_project_root() / ".runtime" / "client_error.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        try:
            messagebox.showerror("Bandori Chess 控制台启动失败", str(exc))
        except Exception:
            pass
        raise
