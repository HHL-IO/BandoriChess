from __future__ import annotations
from datetime import datetime
from urllib.parse import urlsplit
import json
from pathlib import Path
import re
from typing import Any

import requests
from .llm_api_compat import (
    chat_completions_api_url,
    openai_compat_headers,
    responses_api_url,
    sanitize_chat_body_for_url,
)
from .settings import ConfigManager
from .relationship import Relationships
from .llm_thinking import split_thinking_text
from .personas import ChessPersona, PersonaCatalog

_TAG_CLEAN_RE = re.compile(r"\[[A-Za-z0-9_.\-]+\]")
_LANG_TAG_RE = re.compile(r"<(ja|en|ko|yue)>(.*?)</\1>", re.S | re.I)
# A reply cut off by the token limit leaves an unclosed tag (e.g. "<ja>途中まで…").
_LANG_TAG_UNCLOSED_RE = re.compile(r"<(ja|en|ko|yue)>(?:(?!</\1>).)*$", re.S | re.I)
_LANG_TAG_CLOSE_RE = re.compile(r"</(?:ja|en|ko|yue)>", re.I)
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_SENTENCE_END = "。！？!?"
# A finished reply ends with punctuation, an ellipsis or the closing action tag.
_FINISHED_TAIL_RE = re.compile(r"[。！？!?.…～~」』）)】\]”\"']$")


def _strip_lang_markup(text: str) -> str:
    """Remove every language tag wrapper, including an unclosed one at the end."""
    cleaned = _LANG_TAG_RE.sub("", str(text or ""))
    cleaned = _LANG_TAG_UNCLOSED_RE.sub("", cleaned)
    return _LANG_TAG_CLOSE_RE.sub("", cleaned)


def clean_display_reply(text: str) -> str:
    """Return the Chinese on-screen line: tags and any foreign-language block removed."""
    cleaned = _strip_lang_markup(text)
    cleaned = _TAG_CLEAN_RE.sub("", cleaned)
    return re.sub(r"\s+\n", "\n", cleaned).strip()


def extract_speech_text(text: str, lang: str = "ja") -> str:
    """Return the text inside `<lang>…</lang>` (or after an unclosed opening tag)."""
    source = str(text or "")
    tag = str(lang or "ja").lower()
    closed = re.search(rf"<{tag}>(.*?)</{tag}>", source, re.S | re.I)
    if closed:
        return _TAG_CLEAN_RE.sub("", closed.group(1)).strip()
    opened = re.search(rf"<{tag}>(.*)$", source, re.S | re.I)
    if opened:
        return _TAG_CLEAN_RE.sub("", _strip_lang_markup(opened.group(1))).strip()
    return ""


def _trim_to_last_sentence(text: str) -> str:
    """Keep only what precedes the last sentence terminator; "" when there is none."""
    source = str(text or "").strip()
    cut = max(source.rfind(ch) for ch in _SENTENCE_END)
    return source[: cut + 1].strip() if cut >= 0 else ""


def _looks_truncated(text: str, finish_reason: str = "") -> bool:
    """True when the model hit its token cap, left a tag open, or stopped mid-sentence."""
    if str(finish_reason or "").lower() in ("length", "max_tokens", "incomplete"):
        return True
    source = str(text or "").rstrip()
    if not source:
        return False
    if _LANG_TAG_UNCLOSED_RE.search(source):
        return True
    if re.search(r"<[a-zA-Z/]{0,6}$", source):
        return True
    # Some providers omit finish_reason; a reply without any closing mark is cut off.
    return not str(finish_reason or "").strip() and not _FINISHED_TAIL_RE.search(source)


def _no_thinking_hint(model_id: str) -> dict[str, Any]:
    """Provider-specific switch that turns off hidden reasoning tokens for short lines."""
    low = str(model_id or "").lower()
    if any(k in low for k in ("deepseek", "glm", "kimi", "moonshot")):
        return {"thinking": {"type": "disabled"}}
    if any(k in low for k in ("qwen", "qwq")):
        return {"enable_thinking": False}
    return {}


_ACTIONS = frozenset("""
    smile thinking serious surprised wink kime sad angry nod wave question denial shy
    kandou odoodo shock surprise shame laugh happy sing niya cry sigh pui gattsu jaan
    bye greeting think ando upset panic
""".split())


def acting_cues(line: str, fallback: str) -> tuple[str, str]:
    """Keep the final action backwards compatible; a second tag adds a lead-in."""
    tags = []
    for tag in _TAG_CLEAN_RE.findall(_strip_lang_markup(line)):
        name = tag[1:-1].lower()
        if name in _ACTIONS and (not tags or name != tags[-1]):
            tags.append(name)
    if not tags:
        return "", fallback if fallback in _ACTIONS else "smile"
    return (tags[-2] if len(tags) > 1 else ""), tags[-1]


class Companion:
    def __init__(self, catalog: PersonaCatalog, config_path: Path, runtime: Path):
        self.catalog = catalog
        self.config_path = config_path
        self.relationships = Relationships(runtime / "chess.db")
        self._direct_http = requests.Session()
        self._direct_http.trust_env = False
        self._proxied_http = requests.Session()
        self._proxied_http.trust_env = True

    def close(self) -> None:
        self._direct_http.close()
        self._proxied_http.close()

    def load_config(self):
        return ConfigManager(self.config_path).load()

    def get_relationship_snapshot(self, character):
        return self.relationships.snapshot(self.load_config().get("user_name", ""), character)

    def get_character_summaries_public(self) -> dict[str, dict]:
        user_key = str(self.load_config().get("user_name", "") or "")
        return self.relationships.all_character_summaries(user_key)

    def get_llm_settings_public(self) -> dict[str, Any]:
        cfg = self.load_config()
        api_url = str(cfg.get("llm_api_url", "") or "").strip()
        api_key = str(cfg.get("llm_api_key", "") or "").strip()
        model_id = str(cfg.get("llm_model_id", "") or "").strip()
        api_mode = str(cfg.get("llm_api_mode", "chat_completions") or "chat_completions").strip()
        user_name = str(cfg.get("user_name", "") or "").strip()
        is_local = any(h in api_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        configured = bool(api_url and model_id and (api_key or is_local))
        masked_key = (api_key[:6] + "..." + api_key[-4:]) if len(api_key) > 12 else ("已配置" if api_key else "")
        sf_key = str(cfg.get("siliconflow_tts_api_key", "") or "").strip()
        sf_masked = (sf_key[:6] + "..." + sf_key[-4:]) if len(sf_key) > 12 else ("已配置" if sf_key else "")
        return {
            "configured": configured,
            "llm_api_url": api_url,
            "llm_api_key_masked": masked_key,
            "has_api_key": bool(api_key),
            "llm_model_id": model_id,
            "llm_api_mode": api_mode,
            "user_name": user_name,
            "siliconflow_tts_key_masked": sf_masked,
            "siliconflow_tts_model": str(cfg.get("siliconflow_tts_model", "FunAudioLLM/CosyVoice2-0.5B") or "FunAudioLLM/CosyVoice2-0.5B"),
            "voice": self.get_voice_settings_public(cfg),
            "presets": [
                {
                    "id": "deepseek",
                    "label": "DeepSeek 官方",
                    "api_url": "https://api.deepseek.com/v1/chat/completions",
                    "model_id": "deepseek-chat",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "siliconflow",
                    "label": "硅基流动 SiliconFlow",
                    "api_url": "https://api.siliconflow.cn/v1/chat/completions",
                    "model_id": "deepseek-ai/DeepSeek-V3",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "dashscope",
                    "label": "阿里百炼 Qwen",
                    "api_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
                    "model_id": "qwen-plus",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "openai",
                    "label": "OpenAI 官方 / 兼容",
                    "api_url": "https://api.openai.com/v1/chat/completions",
                    "model_id": "gpt-4o-mini",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "gemini",
                    "label": "Google Gemini (OpenAI 兼容)",
                    "api_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    "model_id": "gemini-2.5-flash",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "openrouter",
                    "label": "OpenRouter",
                    "api_url": "https://openrouter.ai/api/v1/chat/completions",
                    "model_id": "deepseek/deepseek-chat-v3-0324",
                    "api_mode": "chat_completions",
                },
                {
                    "id": "ollama",
                    "label": "Ollama 本地模型 (免 Key)",
                    "api_url": "http://127.0.0.1:11434/v1/chat/completions",
                    "model_id": "qwen2.5:7b",
                    "api_mode": "chat_completions",
                },
            ],
        }

    def save_llm_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        cfg = self.load_config()
        if "llm_api_url" in payload:
            cfg.set("llm_api_url", str(payload.get("llm_api_url") or "").strip())
        if "llm_model_id" in payload:
            cfg.set("llm_model_id", str(payload.get("llm_model_id") or "").strip())
        if "llm_api_mode" in payload:
            mode = str(payload.get("llm_api_mode") or "chat_completions").strip()
            cfg.set("llm_api_mode", mode if mode in ("chat_completions", "responses") else "chat_completions")
        raw_key = payload.get("llm_api_key")
        if isinstance(raw_key, str) and raw_key.strip():
            cfg.set("llm_api_key", raw_key.strip())
        elif payload.get("clear_api_key"):
            cfg.set("llm_api_key", "")
        if "user_name" in payload:
            cfg.set("user_name", str(payload.get("user_name") or "").strip())

        raw_sf_key = payload.get("siliconflow_tts_api_key")
        if isinstance(raw_sf_key, str) and raw_sf_key.strip():
            cfg.set("siliconflow_tts_api_key", raw_sf_key.strip())
        if "siliconflow_tts_model" in payload and str(payload.get("siliconflow_tts_model") or "").strip():
            cfg.set("siliconflow_tts_model", str(payload.get("siliconflow_tts_model")).strip())
        cfg.save()
        cfg.flush_save()
        return self.get_llm_settings_public()

    # ── Chess-mode voice / sound settings ─────────────────────────────────

    def get_voice_settings_public(self, cfg: ConfigManager | None = None) -> dict[str, Any]:
        cfg = cfg or self.load_config()
        from .local_voice import installed
        local = cfg.get('chess_voice_provider') == 'local'
        sf_key = str(cfg.get("siliconflow_tts_api_key", "") or "").strip()
        lang = str(cfg.get("chess_voice_language", "Japanese") or "Japanese").strip()
        try:
            volume = float(cfg.get("chess_voice_volume", 0.9))
        except (TypeError, ValueError):
            volume = 0.9
        try:
            speed = float(cfg.get("chess_voice_speed", 1.0))
        except (TypeError, ValueError):
            speed = 1.0
        try:
            sfx = float(cfg.get("chess_sfx_volume", 0.8))
        except (TypeError, ValueError):
            sfx = 0.8
        return {
            "enabled": bool(cfg.get("chess_voice_enabled", True)),
            "volume": round(max(0.0, min(1.0, volume)), 2),
            "speed": round(max(0.5, min(2.0, speed)), 2),
            "language": "Chinese" if lang.lower() in ("chinese", "zh", "中文") else "Japanese",
            "sfx_volume": round(max(0.0, min(1.0, sfx)), 2),
            "provider": "local" if local else "cloud",
            "local_installed": installed(),
            "available": installed() if local else bool(sf_key),
            "model": str(cfg.get("siliconflow_tts_model", "FunAudioLLM/CosyVoice2-0.5B") or "FunAudioLLM/CosyVoice2-0.5B"),
            "llm_disable_thinking": bool(cfg.get("chess_llm_disable_thinking", True)),
        }

    def save_voice_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        cfg = self.load_config()

        def _num(key: str, lo: float, hi: float, fallback: float) -> float:
            try:
                value = float(payload.get(key, fallback))
            except (TypeError, ValueError):
                value = fallback
            return round(max(lo, min(hi, value)), 2)

        if payload.get('provider') in ('local', 'cloud'):
            cfg.set('chess_voice_provider', payload['provider'])
        if "enabled" in payload:
            cfg.set("chess_voice_enabled", bool(payload.get("enabled")))
        if "volume" in payload:
            cfg.set("chess_voice_volume", _num("volume", 0.0, 1.0, 0.9))
        if "speed" in payload:
            cfg.set("chess_voice_speed", _num("speed", 0.5, 2.0, 1.0))
        if "sfx_volume" in payload:
            cfg.set("chess_sfx_volume", _num("sfx_volume", 0.0, 1.0, 0.8))
        if "language" in payload:
            lang = str(payload.get("language") or "Japanese").strip()
            cfg.set("chess_voice_language", "Chinese" if lang.lower() in ("chinese", "zh", "中文") else "Japanese")
        if "llm_disable_thinking" in payload:
            cfg.set("chess_llm_disable_thinking", bool(payload.get("llm_disable_thinking")))
        cfg.save()
        cfg.flush_save()
        return self.get_voice_settings_public()

    def generate_speech_sample(self, character: str, language: str = "Japanese") -> str:
        """A short in-character line in the voice language, for the audition button."""
        persona = self.catalog.get(character)
        if str(language).lower() in ("chinese", "zh", "中文"):
            line, _action = self.catalog.pick_offline_line(character, "greeting")
            return clean_display_reply(line)
        fallback = "こんにちは、よろしくね。Chess、一緒に楽しみましょう。"
        cfg = self.load_config()
        api_url = str(cfg.get("llm_api_url", "") or "").strip()
        api_key = str(cfg.get("llm_api_key", "") or "").strip()
        model_id = str(cfg.get("llm_model_id", "") or "").strip()
        api_mode = str(cfg.get("llm_api_mode", "chat_completions") or "chat_completions").strip()
        is_local = any(h in api_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not (api_url and model_id and (api_key or is_local)):
            return fallback
        messages = [
            {
                "role": "system",
                "content": (
                    f"你是{persona.display_name}（{persona.band_name}）。"
                    "请只输出一句自然的日语台词（20～40 个假名左右），用于语音试音。"
                    "不要输出中文、罗马字、动作标签或任何解释。"
                ),
            },
            {"role": "user", "content": "请说一句邀请对方一起下国际象棋的日语台词。"},
        ]
        try:
            content, _finish = self._call_llm_sync(
                api_url=api_url,
                api_key=api_key,
                model_id=model_id,
                api_mode=api_mode,
                messages=messages,
                max_tokens=160,
                temperature=0.7,
                disable_thinking=True,
            )
            text = clean_display_reply(content).strip()
            return text if text and _KANA_RE.search(text) else fallback
        except Exception:
            return fallback

    def generate_chess_dialogue(
        self,
        *,
        character: str,
        board_context: dict[str, Any],
        chat_history: list[dict[str, str]],
        trigger_prompt: str,
        fallback_event_key: str = "good_user",
        user_chat_text: str = "",
    ) -> dict[str, Any]:
        """Generate an in-character, board-aware response via the configured LLM,
        or fall back gracefully to curated character lines if no LLM API key is configured."""
        persona = self.catalog.get(character)
        cfg = self.load_config()
        user_key = str(cfg.get("user_name") or "")
        voice = self.get_voice_settings_public(cfg)
        want_japanese = voice["language"] == "Japanese"

        api_url = str(cfg.get("llm_api_url", "") or "").strip()
        api_key = str(cfg.get("llm_api_key", "") or "").strip()
        model_id = str(cfg.get("llm_model_id", "") or "").strip()
        api_mode = str(cfg.get("llm_api_mode", "chat_completions") or "chat_completions").strip()
        is_local = any(h in api_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        can_call_llm = bool(api_url and model_id and (api_key or is_local))

        raw_reply = ""
        finish_reason = ""
        used_llm = False
        llm_error = ""

        if can_call_llm:
            sys_prompt = self._build_chess_system_prompt(
                character, persona, user_key, board_context, with_japanese=want_japanese
            )
            messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
            for msg in chat_history[-10:]:
                role = "assistant" if msg.get("role") == "assistant" else "user"
                content = str(msg.get("raw_content") or msg.get("text") or "").strip()
                if content:
                    messages.append({"role": role, "content": content})
            messages.append({"role": "user", "content": trigger_prompt})

            try:
                raw_reply, finish_reason = self._call_llm_sync(
                    api_url=api_url,
                    api_key=api_key,
                    model_id=model_id,
                    api_mode=api_mode,
                    messages=messages,
                    max_tokens=420,
                    temperature=0.82,
                    disable_thinking=voice["llm_disable_thinking"],
                )
                if raw_reply.strip():
                    used_llm = True
            except Exception as exc:
                llm_error = str(exc)

        if not used_llm:
            raw_reply, fallback_action = self._build_offline_reply(
                character,
                persona,
                fallback_event_key,
                board_context,
                user_key=user_key,
                user_chat_text=user_chat_text,
            )
        else:
            fallback_action = persona.action_map.get(fallback_event_key, "smile")
        lead, action = acting_cues(raw_reply, fallback_action)

        # Never show or speak half a sentence: when the model ran out of budget,
        # keep only the last complete sentence and drop any unclosed language block.
        truncated = _looks_truncated(raw_reply, finish_reason)
        display_text = clean_display_reply(raw_reply)
        speech_text = extract_speech_text(raw_reply, "ja") if want_japanese else ""
        if truncated:
            display_text = _trim_to_last_sentence(display_text)
            speech_text = _trim_to_last_sentence(speech_text)
        if not display_text:
            raw_reply, action = self.catalog.pick_offline_line(character, fallback_event_key)
            lead = ""
            display_text = clean_display_reply(raw_reply)
            speech_text = ""
        if want_japanese and not speech_text:
            # The model forgot the <ja> block (or we fell back to a canned line): translate once.
            speech_text = self._to_japanese(display_text, cfg)

        aff_bonus = 1 if fallback_event_key in ("brilliant_user", "great_user", "user_win", "drill_solved") else 0
        return {
            "character": character,
            "display_name": persona.display_name,
            "text": display_text,
            "speech": speech_text,
            "speech_language": "Japanese" if want_japanese else "Chinese",
            "raw_content": display_text + " " + "".join(f"[{a}]" for a in (lead, action) if a),
            "lead_action": lead,
            "action": action,
            "used_llm": used_llm,
            "truncated": truncated,
            "llm_error": llm_error,
            # Only the session can tell whether this reply is still current.
            "interaction": (user_key, character, user_chat_text, action, aff_bonus),
        }

    def _to_japanese(self, text: str, cfg: ConfigManager) -> str:
        """Translate one Chinese line into natural Japanese for the cloned voice.

        Returns "" when no LLM is configured or the result is not Japanese, so the
        front end stays silent instead of feeding Chinese to a Japanese-trained voice.
        """
        source = str(text or "").strip()
        if not source or _KANA_RE.search(source):
            return source if source and _KANA_RE.search(source) else ""
        api_url = str(cfg.get("llm_api_url", "") or "").strip()
        api_key = str(cfg.get("llm_api_key", "") or "").strip()
        model_id = str(cfg.get("llm_model_id", "") or "").strip()
        api_mode = str(cfg.get("llm_api_mode", "chat_completions") or "chat_completions").strip()
        is_local = any(h in api_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not (api_url and model_id and (api_key or is_local)):
            return ""
        messages = [
            {
                "role": "system",
                "content": (
                    "你是日语翻译。把用户给出的中文台词翻译成自然、口语化的日语（角色本人的语气），"
                    "只输出日语译文本身，不要中文、罗马字、动作标签或任何解释。"
                ),
            },
            {"role": "user", "content": source},
        ]
        try:
            content, _finish = self._call_llm_sync(
                api_url=api_url,
                api_key=api_key,
                model_id=model_id,
                api_mode=api_mode,
                messages=messages,
                max_tokens=200,
                temperature=0.4,
                disable_thinking=True,
            )
            translated = clean_display_reply(content).strip()
            return translated if translated and _KANA_RE.search(translated) else ""
        except Exception:
            return ""

    def _build_chess_system_prompt(
        self,
        character: str,
        persona: ChessPersona,
        user_key: str,
        board_ctx: dict[str, Any],
        with_japanese: bool = False,
    ) -> str:
        base_persona = f"你是{persona.display_name}（{persona.band_name}）。保持本人的语气，用中文与对手交谈。\n"
        base_persona += self.catalog.lore(character)
        rel = self.relationships.snapshot(user_key, character)
        clean_name = str(user_key or "").strip()
        if not clean_name or clean_name == "棋友":
            address_note = "对话时直接用“你”称呼对方，不要使用“棋友”“玩家”“对手”等生硬称呼。"
        else:
            address_note = f"对手称呼：{clean_name}（平时也可以自然地直接用“你”称呼，不要叫“棋友”）。"
        rel_context = (
            f"{address_note}好感度 {rel['affection']}/100，信任 {rel['trust']}/100，"
            f"熟悉度 {rel['familiarity']}/100，心情：{rel['mood_label']}。自然调整语气，不要念数值。"
        )
        mem = self.relationships.character_memory(
            user_key, character, exclude_match_key=str(board_ctx.get("match_key") or "")
        )
        memory_context = ""
        if mem["games"] > 0:
            last = mem.get("last_match") or {}
            last_label = {
                "user_win": "用户获胜",
                "ai_win": "你（少女）获胜",
                "draw": "双方弈和",
            }.get(last.get("outcome", ""), "完赛")
            acc_note = f"，用户历史最高准确度 {mem['best_accuracy']}%" if mem.get("best_accuracy") is not None else ""
            fav_note = f"，常交手的开局为「{mem['favorite_opening']}」" if mem.get("favorite_opening") else ""
            memory_context = (
                f"【跨局交手记忆】你们此前已完成 {mem['games']} 盘对局（用户 {mem['wins']} 胜 {mem['draws']} 和 {mem['losses']} 负"
                f"{acc_note}{fav_note}）。最近一盘（{last.get('opening_name', '标准开局')}）结局：{last_label}"
                f"{'（' + last['reason_zh'] + '）' if last.get('reason_zh') else ''}。"
                "仅在开局招呼、日常闲聊或终局感慨时自然带出熟人默契或复仇/连胜印象；点评当前盘面与赛后复盘时严禁混入旧对局的手数与准确度数字。"
            )

        chess_block = (
            "【当前场景：你正在与用户面对面下国际象棋（Chess）】\n"
            f"- 你的棋力设定：约 {board_ctx.get('effective_elo', persona.elo)} Elo\n"
            f"- 你的专属棋风：{persona.style_title} —— {persona.style_summary}\n"
            f"- 双方执色：你执【{board_ctx.get('ai_color_zh', '黑方')}】，用户执【{board_ctx.get('user_color_zh', '白方')}】\n"
            f"- 当前开局：{board_ctx.get('opening_name', '标准开局')} ({board_ctx.get('opening_eco', 'A00')})\n"
            f"- 当前回合与局面 FEN：{board_ctx.get('fen', '')}\n"
            f"- 已走棋谱（SAN）：{board_ctx.get('pgn_moves_short', '（刚开局）')}\n"
            f"- 子力对比：{board_ctx.get('material_summary', '子力均势')}\n"
            f"- 棋盘局势评估（白方视角分值 {board_ctx.get('eval_text', '0.00')}，你的当前胜率约 {board_ctx.get('ai_win_pct', 50.0)}%）：{board_ctx.get('advantage_summary', '势均力敌')}\n"
            f"- 引擎参考最佳候选与后续主变：{board_ctx.get('best_line_hint', '无')}\n\n"
            "【对弈互动与台词准则】\n"
            "1. 你能实时看清整张棋盘！回复必须紧密结合当前棋局变化、双方刚走的棋（包括妙手、好棋、失误、大漏着、吃子、将军、胜负局势）以及你的角色性格、口癖和与用户的好感度关系。\n"
            "2. 说话自然生动、富有二次元少女陪伴感，直接用“你”称呼对方（不要叫“棋友”“玩家”或“对手”），控制在 1～3 句话（除非用户明确要求详细复盘讲解，详细讲解时也请用符合你性格的口吻控制在 3～5 句话内）。\n"
            "3. 严禁像冷冰冰的机器引擎一样报“Stockfish评分+1.43”或“FEN字符串”；要把局势判断自然地转化为你自己的感受（例如压迫感、抓住破绽、称赞对方的弃子妙手、傲娇嘴硬、开心庆祝或认真指导）。\n"
            "4. 只在回复末尾写动作标签。通常用一个；语气有转折时用两个，依次表示开口和后半句的动作。"
            "可选 [thinking] 思考、[serious] 认真、[question] 疑惑、[denial] 摇头、[surprised] 惊讶、"
            "[nod] 点头、[smile] 微笑、[shy] 害羞、[wink] 眨眼、[kime] 自信、[sad] 失落、[angry] 生气、[wave] 招手。"
            "例如先被对手妙手惊到再笑着称赞，用 [surprised][smile]。不要用括号描述动作。\n"
            "5. 每次回复必须是完整的一到两句话，句子要有头有尾；宁可短，也绝不能说到一半就停。"
        )
        if with_japanese:
            chess_block += (
                "\n6. 语音配音用的是日语，所以回复格式固定为：先用中文写出完整台词，"
                "紧接着用 <ja> 和 </ja> 包住这句台词的自然日语翻译（角色本人的口吻，只写日语，不要罗马字），"
                "最后才是动作标签。例如：这一步走得不坏。<ja>その一手、悪くないわね。</ja>[serious]"
                "\n7. 不要输出任何思考过程、推理草稿或“好的/嗯”之类的前言。"
            )

        parts = [base_persona, datetime.now().strftime("当前时间：%Y-%m-%d %H:%M")]
        if rel_context:
            parts.append(rel_context)
        if memory_context:
            parts.append(memory_context)
        if board_ctx.get("mood_prompt"):
            parts.append(board_ctx["mood_prompt"])
        parts.append(chess_block)
        return "\n\n".join(p for p in parts if p)

    def _build_offline_reply(
        self,
        character: str,
        persona: ChessPersona,
        event_key: str,
        board_ctx: dict[str, Any],
        *,
        user_key: str = "",
        user_chat_text: str = "",
    ) -> tuple[str, str]:
        raw_line, action = self.catalog.pick_offline_line(character, event_key)
        clean_base = clean_display_reply(raw_line)

        # Add dynamic board-aware detail even in offline mode!
        extra = ""
        last_user_move = board_ctx.get("last_user_move") or {}
        last_ai_move = board_ctx.get("last_ai_move") or {}
        best_san = last_user_move.get("best_move_san") or board_ctx.get("best_move_san") or ""

        if user_chat_text:
            q = user_chat_text.lower()
            if any(k in q for k in ("提示", "怎么走", "怎么办", "hint", "建议", "救")):
                hint_line, action = self.catalog.pick_offline_line(character, "hint")
                clean_base = clean_display_reply(hint_line)
                if best_san:
                    extra = f"（悄悄提醒你，不妨留意一下 {best_san} 这一带的变化哦～）"
            elif any(k in q for k in ("局势", "谁赢", "优势", "形势", "胜率")):
                ai_win = float(board_ctx.get("ai_win_pct", 50.0))
                if ai_win >= 62:
                    extra = f"现在可是我这边占优哦（走到了{board_ctx.get('opening_name', '中盘')}，你得小心应对啦）！"
                elif ai_win <= 38:
                    extra = "唔……目前确实是你那边更有主动权呢，不过我可不会轻易认输！"
                else:
                    extra = f"现在在{board_ctx.get('opening_name', '当前局面')}里算是势均力敌吧，下一步很关键哦！"
            else:
                if last_ai_move.get("san"):
                    extra = f"（顺便一提，我刚刚走了 {last_ai_move['san']}，轮到你出招咯～）"
        else:
            mem = (
                self.relationships.character_memory(
                    user_key, character, exclude_match_key=str(board_ctx.get("match_key") or "")
                )
                if event_key in ("greeting", "user_win")
                else None
            )
            if event_key == "fork":
                clean_base = "好呀，那我们就从这个局面接着往下走吧。"
                action = "smile"
                extra = "（从这里重新开始，看看这次会走出怎样不一样的局面呢～）"
            elif event_key == "opening_coach":
                tip = str(board_ctx.get("opening_tip") or "")
                clean_base = tip or "刚才这一步离开了我常下的主变谱着哦，不过这样自由发挥也很有意思！"
                action = "thinking"
            elif event_key == "greeting" and mem and mem["games"] > 0:
                last_out = (mem.get("last_match") or {}).get("outcome")
                if last_out == "user_win":
                    extra = f"（上一盘被你赢走了，今天这第 {mem['games'] + 1} 局我可要认真扳回一城！）"
                elif mem.get("streak", 0) <= -2:
                    extra = f"（前几盘都是我占上风，这第 {mem['games'] + 1} 盘看看你能不能抓住我的破绽吧～）"
                else:
                    extra = f"（这已经是我们的第 {mem['games'] + 1} 盘较量啦，多多指教！）"
            elif event_key == "user_win" and mem and mem["wins"] == 0 and mem["losses"] >= 1:
                extra = "（这也是你第一次在棋盘上战胜我呢，真的进步超快！）"
            elif event_key == "drill_solved":
                u_san = last_user_move.get("san", "")
                raw_line, action = self.catalog.pick_offline_line(character, "great_user")
                clean_base = clean_display_reply(raw_line)
                extra = f"这次成功避开了上次的陷阱，找出了漂亮的 {u_san}，错题攻克啦！"
            elif event_key == "drill_retry":
                u_san = last_user_move.get("san", "")
                clean_base = f"唔，走 {u_san} 好像还是没能完全化解刚才的隐患呢。"
                extra = "要不要点「悔棋一步」再仔细找找更好的突破口？"
                action = "smile"
            elif board_ctx.get("encourage") and event_key in ("mistake_user", "blunder_user", "inaccuracy_user"):
                clean_base = "别急，我们慢一点。先看看我的棋子在威胁哪里吧。"
                action = "smile"
                if best_san and best_san != last_user_move.get("san"):
                    extra = f"刚才那步，也可以试试 {best_san}。"
            elif event_key in ("mistake_user", "blunder_user") and best_san and best_san != last_user_move.get("san"):
                extra = f"（刚才如果走 {best_san} 的话会稳健很多哦！）"
            elif event_key == "coach_review" and last_user_move:
                u_san = last_user_move.get("san", "")
                lbl = last_user_move.get("label_zh", "")
                b_san = last_user_move.get("best_move_san", "")
                if b_san and b_san != u_san:
                    extra = f"在第 {last_user_move.get('ply', '?')} 手走出的 {u_san} 属于「{lbl}」，当时更紧凑的正解其实是 {b_san}。"
                else:
                    extra = f"第 {last_user_move.get('ply', '?')} 手的 {u_san}（「{lbl}」）非常准确地把握住了局面的要点！"

        lead = ""
        if event_key == "greeting":
            lead = "wave"
        elif extra and action not in ("thinking", "serious"):
            lead = "thinking"
        combined = f"{clean_base}{extra} " + (f"[{lead}]" if lead else "") + f"[{action}]"
        return combined, action

    def _call_llm_sync(
        self,
        *,
        api_url: str,
        api_key: str,
        model_id: str,
        api_mode: str,
        messages: list[dict[str, str]],
        max_tokens: int = 420,
        temperature: float = 0.82,
        disable_thinking: bool = False,
    ) -> tuple[str, str]:
        """Return ``(content, finish_reason)``. Hidden reasoning is switched off when asked,
        and a provider that rejects the switch is retried once without it."""
        headers = openai_compat_headers(api_key)
        host = urlsplit(api_url).hostname or ""
        direct = host in ("localhost", "127.0.0.1", "::1") or any(
            host == domain or host.endswith("." + domain)
            for domain in ("deepseek.com", "siliconflow.cn", "modelscope.cn")
        )
        http_session = self._direct_http if direct else self._proxied_http

        if api_mode == "responses":
            target_url = responses_api_url(api_url)
            instructions = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
            inp = [
                {"role": m["role"], "content": m["content"]}
                for m in messages
                if m["role"] != "system"
            ]
            body = {
                "model": model_id,
                "instructions": instructions,
                "input": inp,
                "stream": False,
                "temperature": temperature,
                "max_output_tokens": max_tokens,
            }
            if disable_thinking:
                body["reasoning"] = {"effort": "none"}
            resp = http_session.post(
                target_url,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                timeout=45,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")
            data = resp.json()
            finish = str(data.get("status") or "")
            if isinstance(data.get("incomplete_details"), dict):
                finish = "length"
            if isinstance(data.get("output_text"), str) and data["output_text"]:
                return data["output_text"], finish
            chunks = []
            for item in data.get("output") or []:
                for part in (item.get("content") or []) if isinstance(item, dict) else []:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        chunks.append(part["text"])
            return "".join(chunks), finish

        target_url = chat_completions_api_url(api_url)
        base_body: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        no_think = _no_thinking_hint(model_id) if disable_thinking else {}

        last_exc: Exception | None = None
        for attempt in range(2):
            body = dict(base_body)
            if attempt == 0 and no_think:
                body.update(no_think)
            body = sanitize_chat_body_for_url(body, target_url)
            resp = http_session.post(
                target_url,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                timeout=45,
            )
            if resp.status_code >= 400:
                last_exc = RuntimeError(f"HTTP {resp.status_code}")
                # A 400/422 on the first try means the provider rejects the thinking switch; retry plain.
                if attempt == 0 and no_think and resp.status_code in (400, 422):
                    continue
                raise last_exc
            data = resp.json()
            break
        else:
            raise last_exc or RuntimeError("LLM request failed")

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Empty choices from LLM API")
        choice = choices[0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "")
        content, _reasoning = split_thinking_text(content, "")
        return content.strip(), str(choice.get("finish_reason") or "")
