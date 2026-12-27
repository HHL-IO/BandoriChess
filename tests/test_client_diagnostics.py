"""Headless tests for redacted, copy-safe desktop diagnostics reports."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from client import diagnostics


class DiagnosticsRedactionTests(unittest.TestCase):
    def test_url_userinfo_query_and_fragment_are_removed(self):
        settings = {
            "llm_api_url": "https://alice:PRIVATE-PASS@api.example.com/v1/chat/completions"
                           "?api_key=QUERY-SECRET&x=1#FRAG-SECRET",
            "llm_api_key_masked": "sk-1...2345",
            "voice": {"provider": "cloud"},
        }
        report = diagnostics.build_report(
            status="running", health={"pid": 42},
            llm_settings=settings, client_config={"port": 18484},
        )
        self.assertIn("llm_api_url: https://api.example.com/v1/chat/completions", report)
        for leaked in ("PRIVATE-PASS", "QUERY-SECRET", "FRAG-SECRET", "alice@"):
            self.assertNotIn(leaked, report)
        self.assertIn("sk-1...2345", report)

    def test_sanitize_url_handles_ports_plain_urls_and_malformed_values(self):
        self.assertEqual(
            diagnostics.sanitize_url("https://api.example.com:8443/v1?key=1#frag"),
            "https://api.example.com:8443/v1",
        )
        self.assertEqual(
            diagnostics.sanitize_url("http://user:pass@[::1]:11434/v1/chat/completions?token=x"),
            "http://[::1]:11434/v1/chat/completions",
        )
        self.assertEqual(
            diagnostics.sanitize_url("https://api.deepseek.com/v1/chat/completions"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(diagnostics.sanitize_url("http://[::1"), "<URL 已隐藏>")
        self.assertEqual(diagnostics.sanitize_url(""), "")

    def test_project_root_and_local_paths_in_logs_are_masked(self):
        config = {
            "port": 18484,
            "project_root": r"D:\DevProject\SecretClient\BandoriChess",
            "auto_start_service": True,
        }
        logs = [
            "[client] 启动：python.exe -B -X utf8 play.py --port 18484 --no-browser",
            r"[client] 读取配置 D:\DevProject\SecretClient\BandoriChess\private\config.json",
            "[client] 读取 /home/alice/.ssh/id_rsa 失败",
            "[client] 中文前缀/home/alice/secret 也要隐藏",
            "open C:/Users/Alice/Documents/private.txt failed",
            "GET http://127.0.0.1:18484/api/health?token=QUERY-SECRET-2 200",
            "Authorization: sk-live-ABCDEF123456; Bearer LOG-BEARER-456; token=LOG-TOKEN-123",
        ]
        report = diagnostics.build_report(
            status="running", health={"pid": 42}, llm_settings=None,
            client_config=config, logs=logs, owned=True, version="9.9.9",
        )
        self.assertIn("客户端版本：9.9.9", report)
        self.assertIn("服务归属：客户端托管", report)
        self.assertIn("'project_root': '<项目目录>'", report)
        self.assertIn("启动：python.exe", report)
        self.assertIn("http://127.0.0.1:18484/api/health", report)
        self.assertIn("<本地路径>", report)
        self.assertIn("最近事件（最近 7 条，已脱敏）：", report)
        for leaked in (
            "SecretClient", "BandoriChess", "alice", "Alice",
            "QUERY-SECRET-2", "LOG-BEARER-456", "LOG-TOKEN-123", "sk-live-ABCDEF123456",
        ):
            self.assertNotIn(leaked, report)

    def test_logs_are_tailed_to_limit(self):
        logs = [f"line {i}" for i in range(40)] + [
            "last sk-ABCDEF123456",
            "final line",
        ]
        report = diagnostics.build_report(
            status="running", health={"pid": 42}, llm_settings=None,
            client_config={}, logs=logs,
        )
        self.assertIn("最近事件（最近 12 条，已脱敏）：", report)
        self.assertIn("\n  line 30", report)
        self.assertNotIn("\n  line 29", report)
        self.assertNotIn("line 0\n", report)
        self.assertIn("\n  final line", report)
        self.assertNotIn("sk-ABCDEF123456", report)

    def test_redact_is_recursive_and_does_not_mutate_input(self):
        source = {
            "llm_api_key": "sk-raw",
            "siliconflow_tts_api_key": "sf-raw",
            "llm_api_url": "https://user:pass@example.com/v1?x=1",
            "nested": [{"api_key": "x", "token": "y", "safe": "ok"}],
        }
        before = copy.deepcopy(source)
        safe = diagnostics.redact(source)
        self.assertEqual(source, before)
        self.assertEqual(safe["llm_api_key"], "<已隐藏>")
        self.assertEqual(safe["siliconflow_tts_api_key"], "<已隐藏>")
        self.assertEqual(safe["llm_api_url"], "https://example.com/v1")
        self.assertEqual(safe["nested"][0]["api_key"], "<已隐藏>")
        self.assertEqual(safe["nested"][0]["token"], "<已隐藏>")
        self.assertEqual(safe["nested"][0]["safe"], "ok")

    def test_existing_report_sections_are_kept(self):
        health = {"pid": 42, "engine": "Stockfish (stockfish.exe)", "app": "bandori-chess-web"}
        llm = {
            "configured": True,
            "llm_api_url": "https://api.deepseek.com/v1/chat/completions",
            "llm_model_id": "deepseek-chat",
            "llm_api_mode": "chat_completions",
            "llm_api_key_masked": "sk-1...2345",
            "has_api_key": True,
            "siliconflow_tts_key_masked": "",
            "siliconflow_tts_model": "FunAudioLLM/CosyVoice2-0.5B",
            "user_name": "小明",
            "voice": {"provider": "cloud", "enabled": True},
        }
        diag = {
            "engine": "Stockfish (stockfish.exe)", "has_stockfish": True,
            "characters": 28, "outfits": 30, "local_installed": False,
            "settings": {"llm_configured": True},
            "runtime": {"chess_db_bytes": 128, "tts_cache": {"files": 3}},
        }
        report = diagnostics.build_report(
            status="running", health=health, llm_settings=llm,
            client_config={"port": 18484}, diagnostics=diag,
        )
        for expected in (
            "=== Bandori Chess 控制台诊断 ===",
            "服务状态：running",
            "客户端配置：{'port': 18484}",
            "服务健康：",
            "'pid': 42",
            "engine: Stockfish (stockfish.exe)",
            "has_stockfish: True",
            "characters: 28",
            "outfits: 30",
            "local_installed: False",
            "runtime:",
            "chess_db_bytes: 128",
            "tts_cache: {'files': 3}",
            "LLM/语音设置（脱敏）：",
            "configured: True",
            "llm_api_url: https://api.deepseek.com/v1/chat/completions",
            "llm_model_id: deepseek-chat",
            "llm_api_key_masked: sk-1...2345",
            "user_name: 小明",
            "voice: {'provider': 'cloud', 'enabled': True}",
        ):
            self.assertIn(expected, report)

    def test_untracked_service_and_empty_logs(self):
        report = diagnostics.build_report(
            status="stopped", health=None, llm_settings=None,
            client_config={"port": 18484}, owned=False, logs=[],
        )
        self.assertIn("服务状态：stopped", report)
        self.assertIn("服务归属：外部或未托管", report)
        self.assertIn("服务健康：未连接", report)
        self.assertIn("最近事件：无", report)
        self.assertNotIn("LLM/语音设置", report)


if __name__ == "__main__":
    unittest.main()
