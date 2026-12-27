"""Pure helpers translating UI form values into safe API payloads.

Kept free of tkinter so form rules can be unit-tested headlessly and reused by
future frontends.
"""
from __future__ import annotations

from typing import Any


def _clean_secret(value: Any) -> str:
    """Blank/masked placeholder values never overwrite a stored secret."""
    text = str(value or "").strip()
    if not text or text.startswith("（") or set(text) <= {"*", "•", "·"}:
        return ""
    return text


def build_llm_payload(form: dict[str, Any]) -> dict[str, Any]:
    """Only include keys explicitly provided; blank secret means 'keep existing'."""
    payload: dict[str, Any] = {}
    if "llm_api_url" in form:
        payload["llm_api_url"] = str(form["llm_api_url"] or "").strip()
    if "llm_model_id" in form:
        payload["llm_model_id"] = str(form["llm_model_id"] or "").strip()
    if "llm_api_mode" in form:
        payload["llm_api_mode"] = str(form["llm_api_mode"] or "chat_completions").strip()
    if "user_name" in form:
        payload["user_name"] = str(form["user_name"] or "").strip()
    key = _clean_secret(form.get("llm_api_key"))
    if key:
        payload["llm_api_key"] = key
    if form.get("clear_api_key"):
        payload["clear_api_key"] = True
    sf_key = _clean_secret(form.get("siliconflow_tts_api_key"))
    if sf_key:
        payload["siliconflow_tts_api_key"] = sf_key
    if "siliconflow_tts_model" in form:
        model = str(form["siliconflow_tts_model"] or "").strip()
        if model:
            payload["siliconflow_tts_model"] = model
    return payload


def _number(value: Any, lo: float, hi: float, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    return round(max(lo, min(hi, num)), 2)


def build_voice_payload(form: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if form.get("provider") in ("cloud", "local"):
        payload["provider"] = form["provider"]
    if "enabled" in form:
        payload["enabled"] = bool(form["enabled"])
    if "language" in form:
        lang = str(form["language"] or "Japanese").strip()
        payload["language"] = "Chinese" if lang.lower() in ("chinese", "zh", "中文") else "Japanese"
    if "volume" in form:
        payload["volume"] = _number(form["volume"], 0.0, 1.0, 0.9)
    if "speed" in form:
        payload["speed"] = _number(form["speed"], 0.5, 2.0, 1.0)
    if "sfx_volume" in form:
        payload["sfx_volume"] = _number(form["sfx_volume"], 0.0, 1.0, 0.8)
    if "llm_disable_thinking" in form:
        payload["llm_disable_thinking"] = bool(form["llm_disable_thinking"])
    return payload


def build_advanced_payload(form: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if "engine_stockfish_path" in form:
        payload["engine_stockfish_path"] = str(form["engine_stockfish_path"] or "").strip()
    if "tts_cache_days" in form:
        try:
            payload["tts_cache_days"] = max(1, min(90, int(form["tts_cache_days"])))
        except (TypeError, ValueError):
            payload["tts_cache_days"] = 14
    if "tts_cache_max_files" in form:
        try:
            payload["tts_cache_max_files"] = max(20, min(1000, int(form["tts_cache_max_files"])))
        except (TypeError, ValueError):
            payload["tts_cache_max_files"] = 160
    return payload
