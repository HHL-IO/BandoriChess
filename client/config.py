"""Client-only preferences, stored separately from private/config.json.

This file never stores API keys or game data; all chess/LLM/voice settings are
written through the running server's ConfigManager.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
import os
from pathlib import Path
from typing import Any


@dataclass
class ClientConfig:
    host: str = "127.0.0.1"
    port: int = 18484
    auto_open_browser: bool = True
    auto_start_service: bool = True
    prewarm_local_voice: bool = False
    stop_external_on_close: bool = False
    window_width: int = 1020
    window_height: int = 720
    active_tab: str = "service"
    project_root: str = ""  # optional override for EXE builds

    @classmethod
    def from_dict(cls, data: Any) -> ClientConfig:
        raw = data if isinstance(data, dict) else {}
        valid = {f.name for f in fields(cls)}
        cfg = cls()
        for key in valid:
            if key not in raw:
                continue
            value = raw[key]
            if key == "port":
                cfg.port = _clamp_int(value, 1, 65535, cfg.port)
            elif key in ("window_width", "window_height"):
                setattr(cfg, key, _clamp_int(value, 640, 4096, getattr(cfg, key)))
            elif key in ("auto_open_browser", "auto_start_service",
                         "prewarm_local_voice", "stop_external_on_close"):
                setattr(cfg, key, bool(value))
            elif key in ("host", "active_tab", "project_root"):
                text = str(value or "").strip()
                if text or key == "project_root":
                    setattr(cfg, key, text)
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp_int(value: Any, lo: int, hi: int, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, number))


class ClientConfigStore:
    """Atomic, signature-cached loader for client preferences."""

    def __init__(self, path: Path):
        self.path = path
        self._cache: tuple[int, int, ClientConfig] | None = None

    def load(self) -> ClientConfig:
        sig = self._signature()
        if self._cache is not None and self._cache[:2] == sig:
            return self._cache[2]
        if sig is None:
            self._cache = None
            return ClientConfig()
        try:
            data = json.loads(self.path.read_text("utf-8-sig"))
        except (OSError, ValueError):
            self._cache = None
            return ClientConfig()
        cfg = ClientConfig.from_dict(data)
        self._cache = (sig[0], sig[1], cfg)
        return cfg

    def save(self, cfg: ClientConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(cfg.to_dict(), fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(self.path)
        st = self.path.stat()
        self._cache = (st.st_mtime_ns, st.st_size, cfg)

    def _signature(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return (st.st_mtime_ns, st.st_size)


def config_path_for(project_root: Path) -> Path:
    return project_root / ".runtime" / "client_settings.json"
