"""Pure helpers for read-only diagnostics and secret redaction."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


SECRET_KEYS = frozenset({
    "llm_api_key", "siliconflow_tts_api_key", "api_key", "token",
})
URL_KEYS = frozenset({"llm_api_url", "api_url", "url"})
LOG_TAIL_LIMIT = 12

_HIDDEN = "<已隐藏>"
_PROJECT_DIR = "<项目目录>"
_LOCAL_PATH = "<本地路径>"

# Suspected secrets and local absolute paths inside free-form log lines.
_SECRET_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}\b")
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=\-]{6,}")
_ASSIGNED_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password)\b"
    r"(\s*[=:]\s*)[^\s'\"&,;]+"
)
# The lookbehind keeps URLs such as "https://..." from looking like a drive path;
# the (?!/) keeps a single-letter URL scheme ("x://...") from matching a drive root.
_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\|/(?!/))[^\s'\"<>|,;]+")
_HOME_PATH_RE = re.compile(r"~[\\/][^\s'\"<>|,;]+")
_UNIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_:/])/(?:home|Users|root|tmp|var|opt|mnt|srv|etc|private|workspace|data)/"
    r"[^\s'\"<>|,;]+"
)


def sanitize_url(value: Any) -> str:
    """Keep scheme/host/path and drop userinfo, query and fragment."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return "<URL 已隐藏>"
    if parts.scheme and parts.hostname:
        host = parts.hostname
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parts.port
        except ValueError:
            port = None
        netloc = host if port is None else f"{host}:{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    # Schemeless or malformed values still lose anything after '?' / '#'.
    cleaned = text.split("#", 1)[0].split("?", 1)[0]
    return re.sub(r"^[^/@\s]+@", "", cleaned)


def redact_text(text: Any) -> str:
    """Mask tokens and local absolute paths in a free-form log line."""
    out = str(text or "")
    out = _SECRET_TOKEN_RE.sub("sk-***<已隐藏>", out)
    out = _BEARER_RE.sub(r"\1 <已隐藏>", out)
    out = _ASSIGNED_SECRET_RE.sub(r"\1\2<已隐藏>", out)
    out = _WIN_PATH_RE.sub(_LOCAL_PATH, out)
    out = _HOME_PATH_RE.sub(_LOCAL_PATH, out)
    return _UNIX_PATH_RE.sub(_LOCAL_PATH, out)


def redact(data: Any) -> Any:
    """Recursively replace secret-looking values; never emit a raw key or private path."""
    if isinstance(data, dict):
        safe: dict[Any, Any] = {}
        for key, value in data.items():
            low = str(key).lower()
            if low in SECRET_KEYS:
                safe[key] = _HIDDEN
            elif low in URL_KEYS or low.endswith("_url"):
                safe[key] = sanitize_url(value) if isinstance(value, str) else redact(value)
            elif low == "project_root":
                safe[key] = _PROJECT_DIR if str(value or "").strip() else ""
            else:
                safe[key] = redact(value)
        return safe
    if isinstance(data, list):
        return [redact(item) for item in data]
    if isinstance(data, tuple):
        return tuple(redact(item) for item in data)
    return data


def build_report(*, status: str, health: dict[str, Any] | None,
                 llm_settings: dict[str, Any] | None, client_config: dict[str, Any],
                 diagnostics: dict[str, Any] | None = None,
                 logs: list[str] | None = None, owned: bool | None = None,
                 version: str = "", window: str = "") -> str:
    lines = ["=== Bandori Chess 控制台诊断 ==="]
    if version:
        lines.append(f"客户端版本：{version}")
    if window:
        lines.append(f"对弈窗口：{window}")
    lines.append(f"服务状态：{status}")
    if owned is not None:
        lines.append(f"服务归属：{'客户端托管' if owned else '外部或未托管'}")
    lines.append(f"客户端配置：{redact(client_config or {})}")
    lines.append(f"服务健康：{redact(health) if health else '未连接'}")
    diag = redact(diagnostics or {})
    if diag:
        lines.append("运行资源：")
        for key in ("engine", "has_stockfish", "characters", "outfits", "local_installed", "settings"):
            if key in diag:
                lines.append(f"  {key}: {diag[key]}")
        rt = diag.get("runtime", {})
        if rt:
            lines.append("  runtime:")
            for key, value in rt.items():
                lines.append(f"    {key}: {value}")
    if llm_settings:
        lines.append("LLM/语音设置（脱敏）：")
        safe = redact(llm_settings)
        for key in ("configured", "llm_api_url", "llm_model_id", "llm_api_mode",
                    "llm_api_key_masked", "has_api_key", "siliconflow_tts_key_masked",
                    "siliconflow_tts_model", "user_name", "voice"):
            if key in safe:
                lines.append(f"  {key}: {safe[key]}")
    if logs is not None:
        tail = [str(line).rstrip() for line in list(logs)[-LOG_TAIL_LIMIT:] if str(line).strip()]
        if tail:
            lines.append(f"最近事件（最近 {len(tail)} 条，已脱敏）：")
            lines.extend(f"  {redact_text(line)}" for line in tail)
        else:
            lines.append("最近事件：无")
    return "\n".join(lines)
