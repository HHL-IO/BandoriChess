"""Small stdlib HTTP client for the local Bandori Chess service."""
from __future__ import annotations

from http.client import HTTPException
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener


APP_ID = "bandori-chess-web"


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ChessApi:
    def __init__(self, host: str = "127.0.0.1", port: int = 18484,
                 timeout: float = 3.0, opener: Any = None):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self._opener = opener or build_opener(ProxyHandler({}))

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                timeout: float | None = None) -> dict[str, Any]:
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout if timeout is None else timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            detail = ""
            try:
                body = json.loads(exc.read().decode("utf-8", errors="replace"))
                if isinstance(body, dict):
                    detail = str(body.get("error") or "")
            except (OSError, ValueError):
                pass
            raise ApiError(detail or f"HTTP {exc.code}", status=exc.code) from exc
        except (URLError, HTTPException, OSError, TimeoutError) as exc:
            raise ApiError(f"无法连接 {url}", status=None) from exc
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ApiError("服务返回了无效 JSON") from exc
        if not isinstance(parsed, dict):
            raise ApiError("服务返回了意外的响应格式")
        return parsed

    def health(self) -> dict[str, Any] | None:
        """Return health payload when our web app is listening, else None."""
        try:
            result = self.request("GET", "/api/health", timeout=1.5)
        except ApiError:
            return None
        if result.get("app") != APP_ID:
            return None
        return result

    def get_llm_settings(self) -> dict[str, Any]:
        return self.request("GET", "/api/llm/settings").get("settings", {})

    def save_llm_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/llm/settings", payload).get("settings", {})

    def get_voice_settings(self) -> dict[str, Any]:
        return self.request("GET", "/api/voice/settings").get("voice", {})

    def save_voice_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/voice/settings", payload).get("voice", {}) or {}

    def get_state(self) -> dict[str, Any]:
        return self.request("GET", "/api/state")

    def get_characters(self) -> dict[str, Any]:
        return self.request("GET", "/api/characters")

    def get_archive(self, limit: int | None = None) -> dict[str, Any]:
        path = "/api/archive"
        if limit is not None:
            path += f"?limit={int(limit)}"
        return self.request("GET", path)

    def get_archive_detail(self, match_key: str) -> dict[str, Any]:
        return self.request("GET", "/api/archive/detail?match_key=" + quote(str(match_key or "")))

    def park_current(self) -> dict[str, Any]:
        return self.request("POST", "/api/archive/park_current", {})

    def fork_archive(self, match_key: str, ply: int, *,
                     save_current: bool = False) -> dict[str, Any]:
        return self.request("POST", "/api/archive/fork", {
            "match_key": str(match_key or ""),
            "ply": int(ply),
            "save_current": bool(save_current),
        })

    def load_archive(self, match_key: str, *, save_current: bool = False) -> dict[str, Any]:
        return self.request("POST", "/api/archive/load", {
            "match_key": str(match_key or ""),
            "save_current": bool(save_current),
        })

    def get_review_status(self) -> dict[str, Any]:
        return self.request("GET", "/api/game/review_status")

    def get_diagnostics(self) -> dict[str, Any]:
        return self.request("GET", "/api/diagnostics")

    def prune_tts_cache(self, *, max_files: int | None = None,
                        max_age_days: float | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"confirm": True}
        if max_files is not None:
            body["max_files"] = max_files
        if max_age_days is not None:
            body["max_age_days"] = max_age_days
        return self.request("POST", "/api/diagnostics/cache_prune", body).get("diagnostics", {})

    def get_advanced_settings(self) -> dict[str, Any]:
        return self.request("GET", "/api/advanced/settings").get("advanced", {})

    def save_advanced_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/advanced/settings", payload).get("advanced", {})
