"""Only chess preferences are persisted, outside the web and source trees."""
import json
from pathlib import Path
from threading import RLock


FIELDS = {
    "chess_voice_provider",
    "user_name", "llm_api_url", "llm_api_key", "llm_api_mode", "llm_model_id",
    "siliconflow_tts_api_key", "siliconflow_tts_model", "chess_voice_enabled",
    "chess_voice_volume", "chess_voice_speed", "chess_voice_language",
    "chess_sfx_volume", "chess_llm_disable_thinking",
}
_lock = RLock()


class ConfigManager:
    def __init__(self, path: Path):
        self.path = path
        self._changes = {}
        self._values = {}

    def load(self):
        with _lock:
            values = json.loads(self.path.read_text("utf-8-sig")) if self.path.exists() else {}
            self._values = {k: v for k, v in values.items() if k in FIELDS}
        return self

    def get(self, key, default=None):
        return self._changes.get(key, self._values.get(key, default))

    def set(self, key, value):
        if key not in FIELDS:
            raise KeyError(key)
        self._changes[key] = value

    def save(self):
        # Merge edits from concurrent voice and model settings requests.
        with _lock:
            self.load()
            self._values.update(self._changes)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._values, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
            self._changes.clear()

    def flush_save(self):
        # Writes are synchronous; allow the same load/set/save/flush contract.
        if self._changes:
            self.save()
