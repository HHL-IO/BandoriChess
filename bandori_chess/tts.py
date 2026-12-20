from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

import requests

from .settings import ConfigManager



SILICONFLOW_SPEECH_URL = "https://api.siliconflow.cn/v1/audio/speech"
SILICONFLOW_UPLOAD_VOICE_URL = "https://api.siliconflow.cn/v1/uploads/audio/voice"
DEFAULT_SF_MODEL = "FunAudioLLM/CosyVoice2-0.5B"
_TTS_CACHE_MAX_FILES = 160
_TTS_CACHE_MAX_AGE_SEC = 14 * 24 * 3600


def prune_tts_cache_dir(
    cache_dir: Path,
    *,
    max_files: int = _TTS_CACHE_MAX_FILES,
    max_age_sec: int = _TTS_CACHE_MAX_AGE_SEC,
) -> None:
    """Drop cached cloud (.bin) and local (.wav) audio files older than max_age_sec, then trim to newest max_files."""
    if not cache_dir or not cache_dir.is_dir():
        return
    try:
        files = [
            p for p in cache_dir.iterdir()
            if p.suffix.lower() in (".bin", ".wav") and p.is_file()
        ]
    except OSError:
        return
    now = time.time()
    keep: list[tuple[float, Path]] = []
    for p in files:
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if now - mtime > max_age_sec:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        keep.append((mtime, p))
    keep.sort(reverse=True)
    for _mtime, p in keep[max_files:]:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


class SiliconFlowVoiceCloner:
    def __init__(self, assets: Path, config_path: Path, runtime: Path) -> None:
        self.config_path = config_path
        self.ref_dir = assets / "audio_reference"
        self.dialog_path = self.ref_dir / "dialog.json"
        self.cache_path = runtime / "siliconflow_voices.json"
        self.audio_cache_dir = runtime / "tts_cache"
        self._lock = threading.RLock()
        self._dialogs: dict[str, str] = self._load_dialogs()
        self._uri_cache: dict[str, str] = self._load_uri_cache()
        self._audio_mem_cache: dict[str, bytes] = {}
        self._session = requests.Session()
        # Bypass system proxy for domestic SiliconFlow endpoint for lowest latency
        self._session.trust_env = False
        self._pruned_once = False

    def _load_dialogs(self) -> dict[str, str]:
        if not self.dialog_path.is_file():
            return {}
        try:
            raw = json.loads(self.dialog_path.read_text(encoding="utf-8"))
            return {k: v for k, v in raw.items() if isinstance(v, str) and not k.startswith("__")}
        except Exception:
            return {}

    def _load_uri_cache(self) -> dict[str, str]:
        if not self.cache_path.is_file():
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_uri_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            # A half-written URI cache would silently lose every cloned voice.
            # Write to a temp file, flush, then replace atomically.
            tmp = self.cache_path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._uri_cache, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            tmp.replace(self.cache_path)
        except Exception:
            pass

    def _resolve_api_key_and_model(self, explicit_key: str = "", explicit_model: str = "") -> tuple[str, str]:
        cfg = ConfigManager(self.config_path)
        cfg.load()
        key = (
            explicit_key.strip()
            or str(cfg.get("siliconflow_tts_api_key", "") or "").strip()
        )
        model = (
            explicit_model.strip()
            or str(cfg.get("siliconflow_tts_model", "") or "").strip()
            or DEFAULT_SF_MODEL
        )
        return key, model

    def _find_ref_audio(self, character: str) -> tuple[str, Path | None, str]:
        char_key = str(character or "").strip().lower()
        if char_key:
            for ext in (".mp3", ".wav", ".ogg", ".flac"):
                cand = self.ref_dir / f"{char_key}{ext}"
                if cand.is_file():
                    return char_key, cand, self._dialogs.get(char_key, "")
        return char_key, None, ""

    def _get_or_upload_voice_uri(
        self,
        api_key: str,
        model: str,
        char_key: str,
        audio_path: Path,
        ref_text: str,
    ) -> str:
        cache_key = f"{model}::{char_key}::{hashlib.sha256(api_key.encode()).hexdigest()[:16]}"
        with self._lock:
            if cache_key in self._uri_cache:
                return self._uri_cache[cache_key]

        if not ref_text:
            return ""

        try:
            mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/wav"
            with audio_path.open("rb") as f:
                resp = self._session.post(
                    SILICONFLOW_UPLOAD_VOICE_URL,
                    headers={"Authorization": f"Bearer {api_key}"},
                    files={"file": (audio_path.name, f, mime)},
                    data={
                        "model": model,
                        "customName": f"bandorichess_{char_key}",
                        "text": ref_text,
                    },
                    timeout=30,
                )
            if resp.status_code == 200:
                uri = str((resp.json() or {}).get("uri") or "").strip()
                if uri:
                    with self._lock:
                        self._uri_cache[cache_key] = uri
                        self._save_uri_cache()
                    return uri
        except Exception:
            pass
        return ""

    def synthesize(
        self,
        text: str,
        *,
        character: str = "",
        response_format: str = "wav",
        speed: float = 1.0,
        api_key: str = "",
        model: str = "",
        gain: float = 0.0,
        sample_rate: int = 0,
        timing: dict[str, str] | None = None,
    ) -> bytes:
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("TTS text is empty")

        key, sf_model = self._resolve_api_key_and_model(api_key, model)
        if not key:
            raise RuntimeError("尚未配置硅基流动 (SiliconFlow) TTS API Key")

        char_key, audio_path, ref_text = self._find_ref_audio(character)
        speed_value = max(0.5, min(2.0, float(speed or 1.0)))
        gain_value = max(-10.0, min(10.0, float(gain or 0.0)))
        cache_key = self._audio_cache_key(clean_text, char_key, sf_model, response_format, speed_value, gain_value, sample_rate)
        cached = self._read_audio_cache(cache_key)
        if timing is not None:
            timing['source'] = 'cache' if cached else 'synthesis'
        if cached:
            return cached

        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

        voice_uri = ""
        if audio_path is not None and ref_text:
            voice_uri = self._get_or_upload_voice_uri(key, sf_model, char_key, audio_path, ref_text)

        body: dict[str, Any] = {
            "model": sf_model,
            "input": clean_text,
            "response_format": response_format,
            "speed": speed_value,
        }
        if gain_value:
            body["gain"] = gain_value
        if sample_rate:
            body["sample_rate"] = int(sample_rate)

        if voice_uri:
            body["voice"] = voice_uri
        elif audio_path is not None and ref_text:
            mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/wav"
            b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
            body["voice"] = ""
            body["references"] = [
                {
                    "audio": f"data:{mime};base64,{b64}",
                    "text": ref_text,
                }
            ]
        else:
            body["voice"] = f"{sf_model}:claire"

        resp = self._session.post(SILICONFLOW_SPEECH_URL, headers=headers, json=body, timeout=45)
        # If cached voice URI expired or account changed, clear cache and retry with inline base64 reference
        if resp.status_code != 200 and voice_uri and audio_path is not None and ref_text:
            cache_key_uri = f"{sf_model}::{char_key}::{hashlib.sha256(key.encode()).hexdigest()[:16]}"
            with self._lock:
                self._uri_cache.pop(cache_key_uri, None)
                self._save_uri_cache()
            mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/wav"
            b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
            body["voice"] = ""
            body["references"] = [{"audio": f"data:{mime};base64,{b64}", "text": ref_text}]
            resp = self._session.post(SILICONFLOW_SPEECH_URL, headers=headers, json=body, timeout=45)

        if resp.status_code != 200:
            raise RuntimeError(f"SiliconFlow TTS HTTP {resp.status_code}")
        audio = resp.content
        self._write_audio_cache(cache_key, audio)
        return audio

    # ── Local audio cache (same line + same voice + same speed plays instantly) ──

    def _audio_cache_key(
        self,
        text: str,
        char_key: str,
        model: str,
        response_format: str,
        speed: float,
        gain: float,
        sample_rate: int,
    ) -> str:
        raw = f"{model}|{char_key}|{response_format}|{speed:.2f}|{gain:.1f}|{sample_rate}|{text}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def _read_audio_cache(self, cache_key: str) -> bytes | None:
        with self._lock:
            hit = self._audio_mem_cache.get(cache_key)
            if hit:
                return hit
        path = self.audio_cache_dir / f"{cache_key}.bin"
        try:
            if path.is_file():
                data = path.read_bytes()
                if data:
                    with self._lock:
                        if len(self._audio_mem_cache) > 40:
                            self._audio_mem_cache.clear()
                        self._audio_mem_cache[cache_key] = data
                    return data
        except OSError:
            pass
        return None

    def _write_audio_cache(self, cache_key: str, audio: bytes) -> None:
        if not audio:
            return
        with self._lock:
            if len(self._audio_mem_cache) > 40:
                self._audio_mem_cache.clear()
            self._audio_mem_cache[cache_key] = audio
        try:
            self.audio_cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.audio_cache_dir / f"{cache_key}.tmp"
            tmp.write_bytes(audio)
            tmp.replace(self.audio_cache_dir / f"{cache_key}.bin")
        except OSError:
            pass
        if not self._pruned_once:
            self._pruned_once = True
            self.prune_audio_cache()

    def prune_audio_cache(self) -> None:
        """Drop cache files older than the max age, then trim to the newest N."""
        prune_tts_cache_dir(self.audio_cache_dir)

    def prewarm_voice(self, character: str = "") -> bool:
        """Upload the character's reference audio ahead of time so the first real line is fast."""
        key, sf_model = self._resolve_api_key_and_model()
        if not key:
            return False
        char_key, audio_path, ref_text = self._find_ref_audio(character)
        if audio_path is None or not ref_text:
            return False
        return bool(self._get_or_upload_voice_uri(key, sf_model, char_key, audio_path, ref_text))

    def close(self):
        self._session.close()
