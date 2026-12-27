"""Local Threading HTTP Server for Bandori Chess Arena (zero extra web framework bloat)."""
from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import io
import wave
from bandori_chess.local_voice import LocalVoice, Superseded
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
from bandori_chess import __version__
from bandori_chess.game_session import ChessGameSession
from bandori_chess.personas import PersonaCatalog
from bandori_chess.review_engine import ChessEngineService
from bandori_chess.settings import ConfigManager
from bandori_chess.companion import Companion
from bandori_chess.tts import SiliconFlowVoiceCloner, prune_tts_cache_dir
from bandori_chess.web_models import WebModels


STATIC_DIR = Path(__file__).resolve().parent / "static"
WEB_STAGE_DIR = STATIC_DIR.parents[1] / "web_stage" / "public"

# A single API call (PGN import, chat, settings) never needs more than a couple
# of MB. Cap the declared body so a bogus Content-Length cannot exhaust memory.
_MAX_JSON_BODY = 2 * 1024 * 1024


class _BodyTooLarge(Exception):
    """Raised when a POST declares a JSON body we refuse to buffer."""


# The frontend serves a small, fixed set of assets (app.js, web_actor.js,
# runtime.js, styles.css, images...). Cache their bytes with a cheap
# (mtime_ns, size) signature so repeated navigations avoid disk reads while a
# live edit to any asset still shows up on the very next request.
_STATIC_CACHE: dict[Path, tuple[int, int, bytes, str | None, str]] = {}


def _cached_static_file(path: Path) -> tuple[bytes, str | None, str]:
    """Return (bytes, mime, etag) for a static file, invalidated on edits."""
    key = path.resolve()
    stat = key.stat()
    signature = (stat.st_mtime_ns, stat.st_size)
    etag = f'"{signature[0]:x}-{signature[1]:x}"'
    cached = _STATIC_CACHE.get(key)
    if cached is not None and cached[:2] == signature:
        return cached[2], cached[3], cached[4]
    data = key.read_bytes()
    ctype, _ = mimetypes.guess_type(str(key))
    _STATIC_CACHE[key] = (signature[0], signature[1], data, ctype, etag)
    return data, ctype, etag


# MPEG audio bitrate table (kbps), keyed by (version, layer) then bitrate index.
# Correct MPEG-1 Layer III is index 12 -> 256 kbps; MPEG-2/2.5 Layer III tops out at
# 160 kbps and uses a *different* table than MPEG-1 -- mixing the two silently
# produced a wrong duration, so both are spelled out explicitly here.
_MP3_BITRATES = {
    # MPEG-1
    (1, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (1, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (1, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    # MPEG-2 / 2.5 (Layer I and II share one table, Layer III has its own)
    (2, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (2, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_MP3_SAMPLE_RATES = {
    1: (44100, 48000, 32000),
    2: (22050, 24000, 16000),
    25: (11025, 12000, 8000),
}


def estimate_mp3_duration(data: bytes) -> float:
    """Best-effort duration in seconds for a CBR/VBR mp3 payload.

    Walks past an ID3v2 tag, finds the first valid frame header, then either reads the
    Xing/Info frame count (VBR) or divides the remaining bytes by the constant bitrate.
    Returns 0.0 when nothing can be determined, in which case callers fall back to a
    character-count estimate.
    """
    try:
        buf = data or b""
        size = len(buf)
        pos = 0
        # Skip ID3v2 tag: header is 10 bytes with a 4-byte synchsafe size.
        while pos + 10 <= size and buf[pos : pos + 3] == b"ID3":
            tag_size = (
                (buf[pos + 6] & 0x7F) << 21
                | (buf[pos + 7] & 0x7F) << 14
                | (buf[pos + 8] & 0x7F) << 7
                | (buf[pos + 9] & 0x7F)
            )
            pos += 10 + tag_size + (10 if buf[pos + 5] & 0x10 else 0)
        header = None
        while pos + 4 <= size:
            if buf[pos] == 0xFF and (buf[pos + 1] & 0xE0) == 0xE0:
                b1, b2, b3 = buf[pos + 1], buf[pos + 2], buf[pos + 3]
                ver_bits = (b1 >> 3) & 0x03
                layer_bits = (b1 >> 1) & 0x03
                if ver_bits != 1 and layer_bits != 0:  # reserved values
                    header = (pos, ver_bits, layer_bits, b2, b3)
                    break
            pos += 1
        if header is None:
            return 0.0
        fpos, ver_bits, layer_bits, b2, b3 = header
        version = {0: 25, 2: 2, 3: 1}.get(ver_bits, 1)
        layer = 4 - layer_bits  # 1 -> Layer III, 2 -> Layer II, 3 -> Layer I
        bitrate_index = (b2 >> 4) & 0x0F
        sample_index = (b2 >> 2) & 0x03
        if bitrate_index in (0, 15):
            return 0.0
        table = _MP3_BITRATES.get((1 if version == 1 else 2, layer))
        if not table or bitrate_index >= len(table):
            return 0.0
        bitrate = table[bitrate_index] * 1000
        sample_rate = _MP3_SAMPLE_RATES.get(version, (44100,))[min(sample_index, 2)]
        if bitrate <= 0 or sample_rate <= 0:
            return 0.0
        # Xing/Info header: 4-byte frame count at a fixed offset inside the frame.
        # MPEG-1 Layer III has 17 side-info bytes, MPEG-2/2.5 Layer III has 9.
        side_info = 17 if (version == 1 and layer == 3) else 9 if layer == 3 else 0
        xing_at = fpos + 4 + side_info
        if buf[xing_at : xing_at + 4] in (b"Xing", b"Info") and xing_at + 12 <= size:
            frames = int.from_bytes(buf[xing_at + 8 : xing_at + 12], "big")
            # MPEG-2/2.5 Layer III halves the samples per frame (576, not 1152).
            if layer == 3:
                samples_per_frame = 1152 if version == 1 else 576
            elif layer == 2:
                samples_per_frame = 1152
            else:
                samples_per_frame = 384
            if frames > 0:
                return frames * samples_per_frame / sample_rate
        # Constant bitrate: subtract tags at the tail is not worth it for our precision.
        return max(0.0, (size - fpos) * 8 / bitrate)
    except Exception:
        return 0.0


# Cached cloud TTS audio is replayed byte-for-byte. Key by a short digest so a
# cache hit does not re-parse the same MP3 headers, without retaining the audio
# payload itself.
_MP3_DURATION_CACHE: OrderedDict[bytes, float] = OrderedDict()
_MP3_DURATION_CACHE_MAX = 64


def cached_mp3_duration(data: bytes) -> float:
    if not data:
        return 0.0
    key = hashlib.blake2b(data, digest_size=16).digest()
    hit = _MP3_DURATION_CACHE.get(key)
    if hit is not None:
        _MP3_DURATION_CACHE.move_to_end(key)
        return hit
    duration = estimate_mp3_duration(data)
    _MP3_DURATION_CACHE[key] = duration
    if len(_MP3_DURATION_CACHE) > _MP3_DURATION_CACHE_MAX:
        _MP3_DURATION_CACHE.popitem(last=False)
    return duration


class BandoriChessApp:
    def __init__(self, project_root: Path, *, runtime: Path | None = None, config_path: Path | None = None):
        assets = project_root / "private"
        runtime = runtime or project_root / ".runtime"
        self.runtime = runtime
        config_path = config_path or assets / "config.json"
        self.config_path = config_path
        roster = assets / "players.json"
        profiles = json.loads(roster.read_text("utf-8")) if roster.is_file() else []
        players = {p["character"] for p in profiles if re.fullmatch(r"[a-z0-9_]+", p["character"])}
        self.web_models = WebModels(assets, players)
        self.catalog = PersonaCatalog(assets, profiles, self.web_models.outfits)
        self.bridge = Companion(self.catalog, config_path, runtime)
        self.tts_cloner = SiliconFlowVoiceCloner(assets, config_path, runtime)
        self.local_voice = LocalVoice(runtime / "tts_cache")
        engine_override = str(ConfigManager(config_path).load().get("engine_stockfish_path", "") or "")
        self.engine = ChessEngineService(assets, stockfish_override=engine_override)
        self._warmup_lock = threading.Lock()
        self._warmup: dict[str, str] = {"state": "idle", "message": ""}
        self._warmup_thread: threading.Thread | None = None
        try:
            self.session = ChessGameSession(
                self.catalog, self.engine, self.bridge, snapshot_path=runtime / "active_game.json"
            )
        except BaseException:
            self.close()
            raise

    def warmup_status(self) -> dict[str, str]:
        with self._warmup_lock:
            return dict(self._warmup)

    def _set_warmup(self, state: str, message: str = "") -> None:
        with self._warmup_lock:
            self._warmup = {"state": state, "message": message}

    def warmup_voice(self, *, on_status=None) -> bool:
        voice_cfg = self.bridge.get_voice_settings_public()
        if voice_cfg["provider"] != "local" or not voice_cfg["enabled"] or not voice_cfg["local_installed"]:
            self._set_warmup("disabled", "未启用本地语音")
            return False
        character = self.session.character
        try:
            _, reference, transcript = self.tts_cloner._find_ref_audio(character)
        except Exception:
            reference, transcript = None, ""
        self._set_warmup("warming", "正在加载本地 Qwen3-TTS 模型到显卡，请稍候…")
        if on_status:
            on_status("正在加载本地 Qwen3-TTS 模型到显卡，请稍候…")
        try:
            self.local_voice.warmup(reference=reference, transcript=transcript, language=voice_cfg["language"])
        except Exception as exc:
            self._set_warmup("failed", f"预加载失败：{exc}")
            raise
        self._set_warmup("ready", "本地语音模型已就绪")
        if on_status:
            on_status("本地语音模型已就绪")
        return True

    def start_warmup_async(self, *, on_status=None) -> bool:
        """Warm the local TTS model in the background; HTTP is already serving."""
        voice_cfg = self.bridge.get_voice_settings_public()
        if voice_cfg["provider"] != "local" or not voice_cfg["enabled"] or not voice_cfg["local_installed"]:
            self._set_warmup("disabled", "未启用本地语音")
            return False
        with self._warmup_lock:
            if self._warmup.get("state") in ("warming", "ready"):
                return True
            self._warmup = {"state": "warming", "message": "正在加载本地 Qwen3-TTS 模型到显卡，请稍候…"}

        def worker() -> None:
            try:
                self.warmup_voice(on_status=on_status)
            except Exception as exc:
                self._set_warmup("failed", f"预加载失败：{exc}")
                if on_status:
                    try:
                        on_status(f"预加载失败：{exc}，将继续启动页面")
                    except Exception:
                        pass

        thread = threading.Thread(target=worker, daemon=True, name="bandori-tts-warmup")
        self._warmup_thread = thread
        thread.start()
        return True

    def close(self):
        self.web_models.close()
        self.engine.close()
        self.bridge.close()
        self.tts_cloner.close()
        self.local_voice.close()
        thread = self._warmup_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)


def _dir_stats(path: Path, suffixes: tuple[str, ...] | None = None) -> dict[str, int]:
    """Read-only file count and byte size of a local runtime directory."""
    if not path.is_dir():
        return {"files": 0, "bytes": 0}
    count = 0
    total = 0
    try:
        entries = list(path.iterdir())
    except OSError:
        return {"files": 0, "bytes": 0}
    for item in entries:
        if suffixes and item.suffix.lower() not in suffixes:
            continue
        try:
            if not item.is_file():
                continue
            count += 1
            total += item.stat().st_size
        except OSError:
            continue
    return {"files": count, "bytes": total}


def collect_diagnostics(app: BandoriChessApp) -> dict[str, Any]:
    """Aggregate read-only runtime facts; never includes secrets or game chat."""
    runtime = app.runtime
    tts_cache = runtime / "tts_cache"
    snapshot = runtime / "active_game.json"
    db = runtime / "chess.db"
    voice = app.bridge.get_voice_settings_public()
    llm = app.bridge.get_llm_settings_public()
    advanced = get_advanced_settings(app)
    try:
        snapshot_stat = snapshot.stat()
        snapshot_info = {"exists": True, "bytes": snapshot_stat.st_size,
                         "mtime": snapshot_stat.st_mtime}
    except OSError:
        snapshot_info = {"exists": False, "bytes": 0, "mtime": None}
    try:
        db_bytes = db.stat().st_size if db.is_file() else 0
    except OSError:
        db_bytes = 0
    return {
        "ok": True,
        "app": "bandori-chess-web",
        "version": __version__,
        "pid": os.getpid(),
        "engine": app.engine.engine_name,
        "has_stockfish": app.engine.has_stockfish,
        "characters": len(app.catalog.list_all()),
        "outfits": sum(len(items) for items in app.web_models.outfits.values()),
        "local_installed": voice.get("local_installed", False),
        "voice_warmup": app.warmup_status(),
        "runtime": {
            "chess_db_bytes": db_bytes,
            "snapshot": snapshot_info,
            "tts_cache": {
                **_dir_stats(tts_cache),
                "cloud": _dir_stats(tts_cache, (".bin",)),
                "local": _dir_stats(tts_cache, (".wav",)),
            },
        },
        "settings": {
            "llm_configured": llm.get("configured", False),
            "voice_enabled": voice.get("enabled", False),
            "voice_provider": voice.get("provider", "cloud"),
            "voice_available": voice.get("available", False),
        },
        "cache_policy": {
            "days": advanced["tts_cache_days"],
            "max_files": advanced["tts_cache_max_files"],
        },
    }


def get_advanced_settings(app: BandoriChessApp) -> dict[str, Any]:
    cfg = ConfigManager(app.config_path).load()
    path = str(cfg.get("engine_stockfish_path", "") or "").strip()
    try:
        days = max(1, min(90, int(cfg.get("tts_cache_days", 14))))
    except (TypeError, ValueError):
        days = 14
    try:
        max_files = max(20, min(1000, int(cfg.get("tts_cache_max_files", 160))))
    except (TypeError, ValueError):
        max_files = 160
    return {
        "engine_stockfish_path": path,
        "stockfish_path_exists": bool(path and Path(path).is_file()),
        "tts_cache_days": days,
        "tts_cache_max_files": max_files,
        "engine": app.engine.engine_name,
        "has_stockfish": app.engine.has_stockfish,
    }


def _park_current_if_requested(app: BandoriChessApp, body: dict[str, Any]) -> bool:
    """Persist an unfinished game before a session-replacing API call."""
    if body.get("save_current") is not True:
        return False
    try:
        return bool(app.session.park_current_unfinished())
    except Exception:
        return False


def save_advanced_settings(app: BandoriChessApp, payload: dict[str, Any]) -> dict[str, Any]:
    cfg = ConfigManager(app.config_path).load()
    if "engine_stockfish_path" in payload:
        path = str(payload.get("engine_stockfish_path") or "").strip()
        if path and not Path(path).is_file():
            raise ValueError("Stockfish 路径不存在")
        cfg.set("engine_stockfish_path", path)
    if "tts_cache_days" in payload:
        try:
            cfg.set("tts_cache_days", max(1, min(90, int(payload.get("tts_cache_days", 14)))))
        except (TypeError, ValueError) as exc:
            raise ValueError("缓存天数必须是整数") from exc
    if "tts_cache_max_files" in payload:
        try:
            cfg.set("tts_cache_max_files", max(20, min(1000, int(payload.get("tts_cache_max_files", 160)))))
        except (TypeError, ValueError) as exc:
            raise ValueError("缓存上限必须是整数") from exc
    cfg.save()
    cfg.flush_save()
    app.engine.set_stockfish_override(str(cfg.get("engine_stockfish_path", "") or ""))
    return get_advanced_settings(app)


class _ChessHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False


def create_http_server(
    app: BandoriChessApp,
    host: str = "127.0.0.1",
    port: int = 18484,
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "BandoriChess/1.0"
        protocol_version = "HTTP/1.1"
        timeout = 15

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep console clean unless debug env is set
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_not_modified(self, etag: str, cache: bool = False) -> None:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-cache")
            self.end_headers()

        def _send_bytes(self, data: bytes, content_type: str, cache: bool = False,
                        etag: str | None = None) -> None:
            if etag and self.headers.get("If-None-Match") == etag:
                self._send_not_modified(etag, cache=cache)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-cache")
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > _MAX_JSON_BODY:
                # Drain a bounded amount so the peer finishes writing and can
                # actually receive the 413 instead of a connection reset.
                remaining = _MAX_JSON_BODY
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                raise _BodyTooLarge()
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)

            try:
                if path == "/api/health":
                    self._send_json({
                        "ok": True,
                        "engine": app.engine.engine_name,
                        "has_stockfish": app.engine.has_stockfish,
                        "pid": os.getpid(),
                        "app": "bandori-chess-web",
                        "version": __version__,
                        "capabilities": ["voice_warmup", "diagnostics", "advanced_settings", "cache_prune"],
                        "voice_warmup": app.warmup_status(),
                    })
                    return

                if path == "/api/state":
                    self._send_json({"ok": True, "state": app.session.serialize_state(),
                                     "web_outfits": app.web_models.outfits})
                    return

                if path.startswith("/web-models/"):
                    member_key = path.removeprefix("/web-models/")
                    etag = app.web_models.etag(member_key)
                    if etag and self.headers.get("If-None-Match") == etag:
                        self._send_not_modified(etag)
                        return
                    data = app.web_models.read(member_key)
                    if data is None:
                        self.send_error(404)
                    else:
                        mime, _ = mimetypes.guess_type(path)
                        self._send_bytes(data, mime or "application/octet-stream", etag=etag)
                    return

                if path == "/api/characters":
                    summaries = app.bridge.get_character_summaries_public()
                    default_record = {
                        "games": 0,
                        "wins": 0,
                        "draws": 0,
                        "losses": 0,
                        "streak": 0,
                        "best_accuracy": None,
                        "favorite_opening": "",
                        "last_match": None,
                        "affection": 50,
                        "affection_label": "普通",
                        "trust": 50,
                        "familiarity": 20,
                    }
                    characters = []
                    for c in app.catalog.list_all():
                        rec = summaries.get(c["character"], default_record)
                        characters.append({**c, "record": rec})
                    self._send_json({
                        "ok": True,
                        "bands": app.catalog.list_bands(),
                        "characters": characters,
                    })
                    return

                if path == "/api/llm/settings":
                    self._send_json({"ok": True, "settings": app.bridge.get_llm_settings_public()})
                    return

                if path == "/api/voice/settings":
                    self._send_json({"ok": True, "voice": app.bridge.get_voice_settings_public()})
                    return

                if path == "/api/diagnostics":
                    self._send_json(collect_diagnostics(app))
                    return

                if path == "/api/advanced/settings":
                    self._send_json({"ok": True, "advanced": get_advanced_settings(app)})
                    return

                if path == "/api/archive":
                    try:
                        limit = int((query.get("limit") or ["25"])[0])
                    except (TypeError, ValueError):
                        limit = 25
                    archive = app.bridge.relationships.list_archive(limit=limit)
                    self._send_json({"ok": True, **archive})
                    return

                if path == "/api/archive/detail":
                    match_key = (query.get("match_key") or [""])[0]
                    try:
                        detail = app.session.get_archive_detail(match_key)
                    except ValueError as exc:
                        self._send_json({"ok": False, "error": str(exc)}, status=404)
                        return
                    self._send_json({"ok": True, **detail})
                    return

                if path == "/api/game/review_status":
                    self._send_json({"ok": True, "progress": app.session.get_review_progress()})
                    return

                if path.startswith("/api/avatar/"):
                    character = path.rsplit("/", 1)[-1].strip()
                    app.catalog.get(character)
                    portrait = app.catalog.assets / "portraits" / f"{character}.png"
                    if portrait.is_file():
                        data, _, etag = _cached_static_file(portrait)
                        self._send_bytes(data, "image/png", cache=True, etag=etag)
                        return
                    action = (query.get("action") or ["smile"])[0]
                    svg_bytes = render_character_avatar_svg(app, character, action)
                    self._send_bytes(svg_bytes, "image/svg+xml; charset=utf-8", cache=False)
                    return

                # Serve static frontend files
                rel = "index.html" if path in ("/", "") else path.lstrip("/")
                base = STATIC_DIR
                if rel.startswith("web-stage/"):
                    base, rel = WEB_STAGE_DIR, rel.removeprefix("web-stage/")
                candidate = (base / rel).resolve()
                if not candidate.is_relative_to(base.resolve()) or not candidate.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                data, ctype, etag = _cached_static_file(candidate)
                if candidate.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif candidate.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif candidate.suffix == ".html":
                    ctype = "text/html; charset=utf-8"
                elif candidate.suffix == ".svg":
                    ctype = "image/svg+xml"
                self._send_bytes(data, ctype or "application/octet-stream", etag=etag)
            except ValueError:
                self.send_error(404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception:
                self._send_json({"ok": False, "error": "读取失败"}, status=500)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            try:
                if self.headers.get_content_type() != "application/json":
                    self.send_error(415)
                    return
                body = self._read_json_body()

                if path == "/api/game/new":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    state = app.session.new_game(
                        character=str(body.get("character") or app.session.character),
                        costume=str(body.get("costume") or ""),
                        random_costume=body.get("random_costume") is True,
                        user_color=str(body.get("user_color") or "white"),
                        custom_elo=body.get("custom_elo"),
                        time_control=str(body.get("time_control") or "rapid_10_0"),
                        commentary_mode=str(body.get("commentary_mode") or "smart"),
                        opening_coach=body.get("opening_coach") is True,
                        persist_wardrobe=("costume" in body or "random_costume" in body),
                        start_fen=str(body.get("start_fen") or ""),
                    )
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/move":
                    app.local_voice.cancel()
                    state = app.session.play_user_move(
                        from_sq=str(body.get("from") or ""),
                        to_sq=str(body.get("to") or ""),
                        promotion=str(body.get("promotion") or ""),
                        clocks=body.get("clocks") if isinstance(body.get("clocks"), dict) else None,
                    )
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/commentary":
                    msg = app.session.flush_pending_commentary()
                    self._send_json({
                        "ok": True,
                        "message": msg,
                        "relationship": app.bridge.get_relationship_snapshot(app.session.character),
                    })
                    return

                if path == "/api/game/chat":
                    msg = app.session.chat_with_girl(str(body.get("text") or ""))
                    with app.session._lock:
                        recent_chat = list(app.session.chat_history[-2:])
                    self._send_json({
                        "ok": True,
                        "message": msg,
                        "recent_chat": recent_chat,
                        "relationship": app.bridge.get_relationship_snapshot(app.session.character),
                    })
                    return

                if path == "/api/game/review":
                    review = app.session.run_game_review()
                    self._send_json({
                        "ok": True,
                        "review": review,
                        "state": app.session.serialize_state(),
                    })
                    return

                if path == "/api/game/coach_move":
                    msg = app.session.coach_explain_ply(int(body.get("ply") or 1))
                    self._send_json({
                        "ok": True,
                        "message": msg,
                        "relationship": app.bridge.get_relationship_snapshot(app.session.character),
                    })
                    return

                if path == "/api/game/hint":
                    hint = app.session.request_hint()
                    self._send_json({"ok": True, **hint})
                    return

                if path == "/api/game/takeback":
                    state = app.session.takeback()
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/retry_ply":
                    state = app.session.retry_from_ply(int(body.get("ply") or 1))
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/resign":
                    state = app.session.resign()
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/timeout":
                    state = app.session.claim_timeout(
                        side=str(body.get("side") or ""),
                        clocks=body.get("clocks") if isinstance(body.get("clocks"), dict) else None,
                    )
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/offer_draw":
                    state = app.session.offer_draw()
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/game/import_pgn":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    state = app.session.import_pgn_or_fen(str(body.get("pgn") or ""))
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/archive/park_current":
                    saved = app.session.park_current_unfinished()
                    self._send_json({
                        "ok": True,
                        "saved": bool(saved),
                        "state": app.session.serialize_state(),
                    })
                    return

                if path == "/api/archive/fork":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    state = app.session.fork_archived_match(
                        str(body.get("match_key") or ""),
                        int(body.get("ply") or 0),
                    )
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/archive/drill":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    state = app.session.drill_mistake(
                        str(body.get("match_key") or ""),
                        int(body.get("ply") or 1),
                    )
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/archive/drill_next":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    raw_ply = body.get("exclude_ply")
                    res = app.session.drill_next_mistake(
                        exclude_match_key=str(body.get("exclude_match_key") or ""),
                        exclude_ply=int(raw_ply) if raw_ply is not None else -1,
                    )
                    self._send_json({"ok": True, **res})
                    return

                if path == "/api/archive/load":
                    app.local_voice.cancel()
                    _park_current_if_requested(app, body)
                    state = app.session.load_archived_match(str(body.get("match_key") or ""))
                    self._send_json({"ok": True, "state": state})
                    return

                if path == "/api/llm/settings":
                    settings = app.bridge.save_llm_settings(body)
                    self._send_json({"ok": True, "settings": settings})
                    return

                if path in ("/api/tts/speak", "/api/voice/sample", "/api/voice/prewarm"):
                    character = str(body.get("character") or app.session.character).strip()
                    app.catalog.get(character)
                    voice_cfg = app.bridge.get_voice_settings_public()
                    local = voice_cfg['provider'] == 'local'
                    if path == "/api/voice/prewarm":
                        ready = False if local else app.tts_cloner.prewarm_voice(character)
                        self._send_json({"ok": True, "ready": ready})
                        return
                    language = voice_cfg['language']
                    if path == "/api/voice/sample":
                        language = str(body.get("language") or voice_cfg["language"])
                        if local:
                            text = '轮到你了，下一步打算怎么走？' if language == 'Chinese' else 'あなたの番だよ。次はどうする？'
                        else:
                            text = app.bridge.generate_speech_sample(character, language)
                    else:
                        text = str(body.get("text") or "").strip()
                    timing = {}
                    if local:
                        if not re.fullmatch(r'[a-z0-9_]+', character):
                            raise ValueError('无效角色')
                        _, reference, transcript = app.tts_cloner._find_ref_audio(character)
                        audio = app.local_voice.synthesize(text, 'Chinese' if language == 'Chinese' else 'Japanese',
                                                           reference, transcript, timing=timing)
                        with wave.open(io.BytesIO(audio)) as wav:
                            duration = wav.getnframes() / wav.getframerate()
                    else:
                        audio = app.tts_cloner.synthesize(text, character=character, response_format="mp3",
                                                          speed=float(voice_cfg["speed"]), timing=timing)
                        duration = cached_mp3_duration(audio)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "audio/wav" if local else "audio/mpeg")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(audio)))
                    self.send_header("Cache-Control", "no-store")
                    # Let the page sync the typewriter cursor and the mouth animation to
                    # the real speech length instead of guessing from character counts.
                    self.send_header("X-Audio-Duration", f"{duration:.3f}")
                    self.send_header("X-Audio-Source", timing.get('source', 'unknown'))
                    self.send_header("X-Speech-Text", base64.b64encode(text.encode("utf-8")).decode("ascii"))
                    self.end_headers()
                    self.wfile.write(audio)
                    return

                if path == "/api/voice/settings":
                    settings = app.bridge.save_voice_settings(body)
                    if settings['provider'] != 'local' or not settings['enabled']:
                        app.local_voice.close()
                    self._send_json({"ok": True, "voice": settings})
                    return

                if path == "/api/diagnostics/cache_prune":
                    if body.get("confirm") is not True:
                        raise ValueError("清理语音缓存需要显式确认")
                    defaults = get_advanced_settings(app)
                    try:
                        max_files = max(1, min(1000, int(body.get("max_files", defaults["tts_cache_max_files"]))))
                        max_age_days = max(0.0, min(365.0, float(body.get("max_age_days", defaults["tts_cache_days"]))))
                    except (TypeError, ValueError) as exc:
                        raise ValueError("缓存参数无效") from exc
                    prune_tts_cache_dir(
                        app.runtime / "tts_cache",
                        max_files=max_files,
                        max_age_sec=int(max_age_days * 86400),
                    )
                    self._send_json({"ok": True, "diagnostics": collect_diagnostics(app)})
                    return

                if path == "/api/advanced/settings":
                    self._send_json({"ok": True, "advanced": save_advanced_settings(app, body)})
                    return

                self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Superseded:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
            except _BodyTooLarge:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # The client (browser/Playwright) closed the socket while we were
                # replying. Trying to send a 500 here only produces a second traceback.
                return
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)

    return _ChessHTTPServer((host, port), Handler)


def render_character_avatar_svg(app: BandoriChessApp, character: str, action: str = "smile") -> bytes:
    """Render a crisp anime-themed portrait avatar card with dynamic expression overlay & band theme."""

    persona = app.catalog.get(character)
    color = persona.accent_color
    name = persona.display_name

    expr_map = {
        "smile": ("◠", "◠", "◡", "✨"),
        "gattsu": ("≧", "≦", "▽", "⭐"),
        "jaan": ("★", "★", "▽", "🎵"),
        "wink": ("◠", "−", "◡", "♪"),
        "surprised": ("◯", "◯", "△", "❗"),
        "kandou": ("◕", "◕", "◡", "💖"),
        "thinking": ("◔", "◔", "～", "💭"),
        "eeto": ("◔", "◔", "～", "💭"),
        "nf": ("◔", "◔", "—", "💭"),
        "serious": ("▬", "▬", "—", "♟️"),
        "kime": ("◢", "◣", "◡", "⚡"),
        "angry": ("◣", "◢", "︵", "💢"),
        "pui": ("◣", "◢", "︿", "💢"),
        "shame": ("＞", "＜", "﹏", "⁄⁄"),
        "odoodo": ("⊙", "⊙", "﹏", "💦"),
        "sigh": ("−", "−", "︵", "💨"),
        "ando": ("◡", "◡", "‿", "🍀"),
        "niya": ("◔", "‿", "ω", "🐾"),
        "nekodere": ("◕", "◕", "ω", "🐱"),
        "sing": ("◠", "◠", "○", "🎶"),
    }
    el, er, mouth, badge = expr_map.get(action.lower(), ("◕", "◕", "◡", "♟️"))

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" width="180" height="180">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{color}" stop-opacity="0.95"/>
      <stop offset="100%" stop-color="#1e2029" stop-opacity="0.98"/>
    </linearGradient>
    <radialGradient id="glow" cx="50%" cy="38%" r="55%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.26"/>
      <stop offset="100%" stop-color="{color}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="180" height="180" rx="22" fill="url(#bg)"/>
  <circle cx="90" cy="76" r="68" fill="url(#glow)"/>
  <circle cx="90" cy="84" r="46" fill="#fff7f2" stroke="{color}" stroke-width="3.5"/>
  <path d="M44,78 C44,42 136,42 136,78 C132,58 112,50 90,52 C68,50 48,58 44,78 Z" fill="{color}" opacity="0.88"/>
  <ellipse cx="66" cy="94" rx="7" ry="4" fill="#ff8fa3" opacity="0.52"/>
  <ellipse cx="114" cy="94" rx="7" ry="4" fill="#ff8fa3" opacity="0.52"/>
  <text x="71" y="88" font-family="Segoe UI Symbol, sans-serif" font-size="16" font-weight="bold" text-anchor="middle" fill="#252631">{el}</text>
  <text x="109" y="88" font-family="Segoe UI Symbol, sans-serif" font-size="16" font-weight="bold" text-anchor="middle" fill="#252631">{er}</text>
  <text x="90" y="108" font-family="Segoe UI Symbol, sans-serif" font-size="15" font-weight="bold" text-anchor="middle" fill="#c85a70">{mouth}</text>
  <text x="148" y="42" font-family="Segoe UI Emoji, sans-serif" font-size="24" text-anchor="middle">{badge}</text>
  <rect x="18" y="140" width="144" height="26" rx="13" fill="rgba(18,19,26,0.76)"/>
  <text x="90" y="158" font-family="Microsoft YaHei, PingFang SC, sans-serif" font-size="13" font-weight="700" text-anchor="middle" fill="#f5f7ff">{name}</text>
</svg>"""
    return svg.encode("utf-8")
