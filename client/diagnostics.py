"""Pure helpers for read-only diagnostics and secret redaction."""
from __future__ import annotations

from typing import Any


SECRET_KEYS = frozenset({
    "llm_api_key", "siliconflow_tts_api_key", "api_key", "token",
})


def redact(data: Any) -> Any:
    """Recursively replace secret-looking values; never emit a raw key."""
    if isinstance(data, dict):
        return {
            k: ("<已隐藏>" if k in SECRET_KEYS else redact(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [redact(item) for item in data]
    if isinstance(data, tuple):
        return tuple(redact(item) for item in data)
    return data


def build_report(*, status: str, health: dict[str, Any] | None,
                 llm_settings: dict[str, Any] | None, client_config: dict[str, Any],
                 diagnostics: dict[str, Any] | None = None) -> str:
    lines = [
        "=== Bandori Chess 控制台诊断 ===",
        f"服务状态：{status}",
        f"客户端配置：{client_config}",
        f"服务健康：{health or '未连接'}",
    ]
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
    return "\n".join(lines)
