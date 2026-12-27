"""Headless tests for server-first local TTS warmup (background thread + health)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request

from bandori_chess import __version__ as SERVER_VERSION
from bandori_chess.server import BandoriChessApp, create_http_server


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def local_voice_cfg():
    return {
        "provider": "local", "enabled": True, "local_installed": True,
        "language": "Japanese", "available": True, "volume": 0.9, "speed": 1.0,
        "sfx_volume": 0.8, "model": "", "llm_disable_thinking": True,
    }


class WarmupStartupTests(unittest.TestCase):
    def setUp(self):
        (PROJECT_ROOT / ".runtime").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime")
        runtime = Path(self.tmp.name)
        self.app = BandoriChessApp(PROJECT_ROOT, runtime=runtime, config_path=runtime / "config.json")
        self.addCleanup(self.tmp.cleanup)     # runs after app.close (LIFO)
        self.addCleanup(self.app.close)

    def _wait_state(self, state: str, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.app.warmup_status()["state"] == state:
                return True
            time.sleep(0.01)
        return self.app.warmup_status()["state"] == state

    def test_start_warmup_async_returns_while_model_is_still_loading(self):
        release = threading.Event()
        entered = threading.Event()
        messages = []

        def slow_warmup(reference=None, transcript="", language="Japanese", **kwargs):
            entered.set()
            release.wait(5)

        with patch.object(self.app.bridge, "get_voice_settings_public",
                          return_value=local_voice_cfg()), \
                patch.object(self.app.tts_cloner, "_find_ref_audio",
                             return_value=("lin", None, "")), \
                patch.object(self.app.local_voice, "warmup", side_effect=slow_warmup):
            started = self.app.start_warmup_async(on_status=messages.append)
            self.assertTrue(started)
            self.assertTrue(entered.wait(2), "warmup worker did not start")
            # HTTP is usable while the model is still loading.
            self.assertEqual(self.app.warmup_status()["state"], "warming")
            self.assertTrue(messages)
            release.set()

        self.assertTrue(self._wait_state("ready"))
        self.assertIn("本地语音模型已就绪", messages)

    def test_failed_warmup_is_reported_not_raised_from_background(self):
        messages = []

        def fail(**kwargs):
            raise RuntimeError("CUDA out of memory")

        with patch.object(self.app.bridge, "get_voice_settings_public",
                          return_value=local_voice_cfg()), \
                patch.object(self.app.tts_cloner, "_find_ref_audio",
                             return_value=("lin", None, "")), \
                patch.object(self.app.local_voice, "warmup", side_effect=fail):
            self.assertTrue(self.app.start_warmup_async(on_status=messages.append))
            self.assertTrue(self._wait_state("failed"))

        self.assertEqual(self.app.warmup_status()["state"], "failed")
        self.assertTrue(any("预加载失败" in m for m in messages))

    def test_disabled_warmup_and_health_endpoint_expose_state(self):
        httpd = create_http_server(self.app, host="127.0.0.1", port=0)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        cloud = {"provider": "cloud", "enabled": True, "local_installed": False,
                 "language": "Japanese", "available": False}
        with patch.object(self.app.bridge, "get_voice_settings_public", return_value=cloud):
            self.assertFalse(self.app.start_warmup_async())
            self.assertEqual(self.app.warmup_status()["state"], "disabled")

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(data["app"], "bandori-chess-web")
        self.assertEqual(data["version"], SERVER_VERSION)
        self.assertIn("voice_warmup", data["capabilities"])
        self.assertIn("diagnostics", data["capabilities"])
        self.assertIn("voice_warmup", data)
        self.assertEqual(data["voice_warmup"]["state"], "disabled")
        # The pre-existing health fields stay intact for old clients.
        for key in ("ok", "engine", "has_stockfish", "pid", "app"):
            self.assertIn(key, data)


if __name__ == "__main__":
    unittest.main()
