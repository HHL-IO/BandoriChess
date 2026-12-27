"""Single-instance lock for the desktop control panel."""
from __future__ import annotations

import os
from pathlib import Path


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class SingleInstanceLock:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.acquired = False

    def acquire(self) -> bool:
        if self.path.is_file():
            try:
                old = int(self.path.read_text("utf-8").strip())
            except (OSError, ValueError):
                old = 0
            if pid_alive(old):
                return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(str(os.getpid()), encoding="utf-8")
            self.acquired = True
        except OSError:
            return False
        return True

    def release(self) -> None:
        if not self.acquired:
            return
        self.acquired = False
        try:
            if self.path.is_file() and self.path.read_text("utf-8").strip() == str(os.getpid()):
                self.path.unlink(missing_ok=True)
        except OSError:
            pass
