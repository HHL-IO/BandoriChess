"""Only chess preferences are persisted, outside the web and source trees."""
import json
import os
from pathlib import Path
from threading import RLock


FIELDS = {
    "chess_voice_provider",
    "user_name", "llm_api_url", "llm_api_key", "llm_api_mode", "llm_model_id",
    "siliconflow_tts_api_key", "siliconflow_tts_model", "chess_voice_enabled",
    "chess_voice_volume", "chess_voice_speed", "chess_voice_language",
    "chess_sfx_volume", "chess_llm_disable_thinking",
    "engine_stockfish_path", "tts_cache_days", "tts_cache_max_files",
}
_lock = RLock()
_file_cache: dict[Path, tuple[int, int, dict]] = {}


class ConfigManager:
    def __init__(self, path: Path):
        self.path = path
        self._changes = {}
        self._values = {}

    def load(self):
        with _lock:
            key = self.path.resolve()
            try:
                st = self.path.stat()
            except FileNotFoundError:
                _file_cache.pop(key, None)
                self._values = {}
                return self
            sig = (st.st_mtime_ns, st.st_size)
            cached = _file_cache.get(key)
            if cached is not None and cached[:2] == sig:
                self._values = dict(cached[2])
                return self
            values = json.loads(self.path.read_text("utf-8-sig"))
            self._values = {k: v for k, v in values.items() if k in FIELDS}
            _file_cache[key] = (sig[0], sig[1], dict(self._values))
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
            # Flush to disk before the atomic replace so an abrupt shutdown cannot
            # leave a truncated config behind. Replace still keeps readers atomic.
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._values, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            tmp.replace(self.path)
            st = self.path.stat()
            _file_cache[self.path.resolve()] = (st.st_mtime_ns, st.st_size, dict(self._values))
            self._changes.clear()

    def flush_save(self):
        # Writes are synchronous; allow the same load/set/save/flush contract.
        if self._changes:
            self.save()
