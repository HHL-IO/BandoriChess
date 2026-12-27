"""Locate the game data directory in both source and frozen EXE releases."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def resolve_project_root(config_root: str = "", *, frozen: bool | None = None) -> Path:
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return Path(__file__).resolve().parents[1]
    override = str(config_root or os.environ.get("BANDORI_CHESS_HOME", "") or "").strip()
    exe_dir = Path(sys.executable).resolve().parent
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override).expanduser())
    candidates.extend([exe_dir, exe_dir.parent, Path.cwd()])
    for candidate in candidates:
        try:
            if (candidate / "private").is_dir() or (candidate / "play.py").is_file() \
                    or (candidate / "web_stage").is_dir():
                return candidate.resolve()
        except OSError:
            continue
    return exe_dir
