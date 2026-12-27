"""Headless tests for the desktop control panel's core layers."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from client.api import ApiError, ChessApi
from client.config import ClientConfig, ClientConfigStore, config_path_for
from client import browser, diagnostics, lock, payloads, service
from client import paths

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self.body = body
        self.status = status

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FakeOpener:
    def __init__(self, responses: list[FakeResponse]):
        self.responses = list(responses)
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        if not self.responses:
            raise AssertionError("unexpected HTTP request")
        resp = self.responses.pop(0)
        if resp.status >= 400:
            from urllib.error import HTTPError
            raise HTTPError(req.full_url, resp.status, "err", {}, io.BytesIO(resp.body))
        return resp


class ClientConfigTests(unittest.TestCase):
    def test_defaults_and_validation(self):
        raw = {"port": "99999", "window_width": -5, "auto_open_browser": False,
               "bogus": "ignored", "active_tab": "data"}
        cfg = ClientConfig.from_dict(raw)
        self.assertEqual(cfg.port, 65535)
        self.assertEqual(cfg.window_width, 640)
        self.assertFalse(cfg.auto_open_browser)
        self.assertEqual(cfg.active_tab, "data")
        self.assertFalse(hasattr(cfg, "bogus"))
        self.assertEqual(ClientConfig.from_dict({"port": "abc"}).port, 18484)

    def test_atomic_save_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = config_path_for(root)
            store = ClientConfigStore(path)
            self.assertEqual(store.load().port, 18484)
            cfg = ClientConfig(port=22000, prewarm_local_voice=True)
            store.save(cfg)
            self.assertEqual(store.load().port, 22000)
            self.assertTrue(store.load().prewarm_local_voice)
            cfg.project_root = "D:/BandoriChess"
            store.save(cfg)
            self.assertEqual(store.load().project_root, "D:/BandoriChess")
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(store.load().port, 18484)


class ApiTests(unittest.TestCase):
    def test_health_requires_app_id(self):
        opener = FakeOpener([FakeResponse(json.dumps({"app": "other"}).encode())])
        api = ChessApi(opener=opener)
        self.assertIsNone(api.health())
        opener = FakeOpener([FakeResponse(json.dumps({"app": "bandori-chess-web", "pid": 7}).encode())])
        api = ChessApi(opener=opener)
        self.assertEqual(api.health()["pid"], 7)

    def test_get_and_post_json(self):
        opener = FakeOpener([
            FakeResponse(json.dumps({"ok": True, "settings": {"configured": True}}).encode()),
            FakeResponse(json.dumps({"ok": True, "voice": {"enabled": False}}).encode()),
        ])
        api = ChessApi(opener=opener)
        self.assertTrue(api.get_llm_settings()["configured"])
        self.assertFalse(api.save_voice_settings({"enabled": False})["enabled"])
        method = opener.requests[1][0].get_method()
        self.assertEqual(method, "POST")

    def test_api_error_status(self):
        opener = FakeOpener([FakeResponse(b'{"error":"bad"}', status=400)])
        with self.assertRaises(ApiError) as ctx:
            ChessApi(opener=opener).get_state()
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("bad", str(ctx.exception))

    def test_diagnostics_and_voice_settings(self):
        opener = FakeOpener([
            FakeResponse(json.dumps({"ok": True, "voice": {"provider": "cloud"}}).encode()),
            FakeResponse(json.dumps({"ok": True, "runtime": {"chess_db_bytes": 128}}).encode()),
            FakeResponse(json.dumps({"ok": True, "diagnostics": {"runtime": {"chess_db_bytes": 64}}}).encode()),
        ])
        api = ChessApi(opener=opener)
        self.assertEqual(api.get_voice_settings()["provider"], "cloud")
        self.assertEqual(api.get_diagnostics()["runtime"]["chess_db_bytes"], 128)
        self.assertEqual(api.prune_tts_cache()["runtime"]["chess_db_bytes"], 64)
        body = json.loads(opener.requests[2][0].data.decode("utf-8"))
        self.assertTrue(body["confirm"])


class PayloadTests(unittest.TestCase):
    def test_llm_payload_never_sends_masked_or_blank_key(self):
        payload = payloads.build_llm_payload({
            "llm_api_url": " https://api.example/v1 ",
            "llm_model_id": "demo",
            "llm_api_key": "",
            "clear_api_key": False,
            "siliconflow_tts_api_key": "••••",
        })
        self.assertEqual(payload["llm_api_url"], "https://api.example/v1")
        self.assertNotIn("llm_api_key", payload)
        self.assertNotIn("siliconflow_tts_api_key", payload)

    def test_llm_payload_clear_key(self):
        payload = payloads.build_llm_payload({"llm_api_key": "", "clear_api_key": True})
        self.assertTrue(payload["clear_api_key"])
        self.assertNotIn("llm_api_key", payload)

    def test_voice_payload_clamps_numbers(self):
        payload = payloads.build_voice_payload({
            "provider": "local", "language": "中文", "volume": 2.5,
            "speed": 0.1, "sfx_volume": -1, "llm_disable_thinking": True,
        })
        self.assertEqual(payload["provider"], "local")
        self.assertEqual(payload["language"], "Chinese")
        self.assertEqual(payload["volume"], 1.0)
        self.assertEqual(payload["speed"], 0.5)
        self.assertEqual(payload["sfx_volume"], 0.0)
        self.assertTrue(payload["llm_disable_thinking"])

    def test_advanced_payload_clamps(self):
        payload = payloads.build_advanced_payload({
            "engine_stockfish_path": " C:/stockfish.exe ",
            "tts_cache_days": 999,
            "tts_cache_max_files": -2,
        })
        self.assertEqual(payload["engine_stockfish_path"], "C:/stockfish.exe")
        self.assertEqual(payload["tts_cache_days"], 90)
        self.assertEqual(payload["tts_cache_max_files"], 20)

    def test_single_instance_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "client.lock"
            first = lock.SingleInstanceLock(path)
            second = lock.SingleInstanceLock(path)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            self.assertTrue(lock.pid_alive(os.getpid()))
            first.release()
            self.assertFalse(path.exists())
            self.assertTrue(second.acquire())
            second.release()


class DiagnosticsTests(unittest.TestCase):
    def test_report_redacts_secrets(self):
        settings = {"llm_api_key": "sk-super-secret", "llm_api_key_masked": "sk-1...2345",
                    "voice": {"provider": "cloud"}}
        report = diagnostics.build_report(status="running", health={"pid": 42},
                                          llm_settings=settings, client_config={"port": 18484})
        self.assertNotIn("sk-super-secret", report)
        self.assertIn("sk-1...2345", report)
        self.assertIn("42", report)


class ServiceTests(unittest.TestCase):
    def test_launch_command_and_env(self):
        root = Path("D:/tmp/BandoriChess")
        cfg = ClientConfig(port=19000, auto_open_browser=False, prewarm_local_voice=True)
        cmd = service.build_launch_command(root, Path("python.exe"), cfg)
        self.assertIn("--port", cmd)
        self.assertIn("19000", cmd)
        self.assertIn("--no-browser", cmd)
        self.assertNotIn("--no-warmup", cmd)
        env = service.build_launch_env(root)
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertNotIn("BANDORI_PET_PLUGIN_HOME", env)
        self.assertNotIn("BANDORI_PET_SKIP_START_MENU_SHORTCUT", env)

    def test_resolve_python_stays_within_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            parent_py = parent / ".venv" / "Scripts" / "python.exe"
            parent_py.parent.mkdir(parents=True)
            parent_py.write_bytes(b"")
            project_root = parent / "app"
            project_root.mkdir()
            self.assertEqual(service.resolve_python(project_root), Path(sys.executable))
            local_py = project_root / ".venv" / "Scripts" / "python.exe"
            local_py.parent.mkdir(parents=True)
            local_py.write_bytes(b"")
            self.assertEqual(service.resolve_python(project_root), local_py)

    def test_attach_external_service_without_killing(self):
        cfg = ClientConfig(port=18000, auto_open_browser=False)
        api = mock.Mock()
        api.health.return_value = {"app": "bandori-chess-web", "pid": 1234}
        api.base_url = "http://127.0.0.1:18000"
        svc = service.ManagedService(Path("D:/tmp/BandoriChess"), cfg,
                                     api_factory=lambda *_: api, sleep=lambda _: None)
        with mock.patch.object(service.subprocess, "Popen") as popen:
            self.assertEqual(svc.start()["pid"], 1234)
            popen.assert_not_called()
        self.assertEqual(svc.status, service.EXTERNAL)
        self.assertFalse(svc.owned)
        with mock.patch.object(service, "stop_external_pid") as kill:
            self.assertFalse(svc.stop())
            kill.assert_not_called()
            self.assertTrue(svc.stop(include_external=True))
            kill.assert_called_once_with(1234)

    def test_logs_are_bounded(self):
        svc = service.ManagedService(Path("D:/tmp/BandoriChess"), ClientConfig(),
                                     api_factory=lambda *_: mock.Mock(health=lambda: None))
        for i in range(service.LOG_LIMIT + 50):
            svc.append_log(f"line {i}")
        self.assertEqual(len(svc.logs), service.LOG_LIMIT)
        self.assertIn(f"line {service.LOG_LIMIT + 49}", svc.logs)


class BrowserLaunchTests(unittest.TestCase):
    def test_rejects_non_local_or_non_root_addresses(self):
        root = Path("D:/tmp/BandoriChess")
        for url in (
            "https://127.0.0.1/",
            "http://example.com/",
            "http://127.0.0.1/private",
            "http://127.0.0.1/?token=secret",
            "http://user@127.0.0.1/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                browser.open_game(url, root)

    def test_windows_launches_native_viewer_and_clears_webview_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            viewer = root / "BandoriChessGame.exe"
            viewer.write_bytes(b"test executable")
            profile = root / ".runtime/game-webview/normal"
            url = "http://127.0.0.1:19321/"
            fake_os = type("FakeOS", (), {
                "name": "nt",
                "getpid": staticmethod(os.getpid),
                "environ": {
                    "PATH": "safe-path",
                    "WEBVIEW2_USER_DATA_FOLDER": "unexpected-profile",
                    "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--remote-debugging-port=9222",
                },
            })()
            process = mock.Mock()
            with mock.patch.object(browser, "os", fake_os), \
                    mock.patch.object(browser, "_viewer_exe", return_value=viewer), \
                    mock.patch.object(browser, "_profile_dir", return_value=profile), \
                    mock.patch.object(browser.subprocess, "Popen", return_value=process) as popen:
                result = browser.open_game(url, root)
        self.assertIs(result, process)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(viewer), url, str(profile), str(os.getpid())])
        self.assertEqual(kwargs["cwd"], viewer.parent)
        self.assertEqual(kwargs["stdin"], browser.subprocess.DEVNULL)
        self.assertEqual(kwargs["env"], {"PATH": "safe-path"})

    def test_missing_viewer_reports_actionable_error(self):
        root = Path("D:/tmp/BandoriChess")
        fake_os = mock.Mock()
        fake_os.name = "nt"
        with mock.patch.object(browser, "os", fake_os), \
                mock.patch.object(browser, "_viewer_exe", return_value=root / "missing.exe"):
            with self.assertRaisesRegex(OSError, "缺少独立对弈窗口组件"):
                browser.open_game("http://127.0.0.1:18484/", root)

    def test_non_windows_uses_external_browser(self):
        fake_os = mock.Mock()
        fake_os.name = "posix"
        url = "http://127.0.0.1:18484/"
        with mock.patch.object(browser, "os", fake_os), \
                mock.patch.object(browser, "open_external") as opened:
            self.assertIsNone(browser.open_game(url, Path("/tmp/BandoriChess")))
        opened.assert_called_once_with(url)


class PathsAndEmbeddedTests(unittest.TestCase):
    def test_source_root(self):
        self.assertEqual(paths.resolve_project_root(frozen=False), PROJECT_ROOT)

    def test_frozen_root_prefers_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "private").mkdir()
            self.assertEqual(paths.resolve_project_root(tmp, frozen=True),
                             Path(tmp).resolve())

    def test_embedded_service_lifecycle(self):
        api = mock.Mock()
        state = {"started": False}
        api.health.side_effect = lambda: (
            {"app": "bandori-chess-web", "pid": os.getpid()} if state["started"] else None
        )
        api.base_url = "http://127.0.0.1:18484"
        app = mock.Mock()
        app.engine.engine_name = "MockEngine"
        httpd = mock.Mock()

        def make_httpd(*_args, **_kwargs):
            state["started"] = True
            return httpd

        cfg = ClientConfig(auto_open_browser=False)
        with mock.patch("bandori_chess.server.BandoriChessApp", return_value=app), \
                mock.patch("bandori_chess.server.create_http_server", side_effect=make_httpd):
            svc = service.ManagedService(PROJECT_ROOT, cfg,
                                         api_factory=lambda *_: api,
                                         ready_timeout=2, poll_interval=0.01,
                                         sleep=lambda _: None, embedded=True)
            health = svc.start()
            self.assertEqual(health["pid"], os.getpid())
            self.assertEqual(svc.status, service.RUNNING)
            self.assertTrue(svc.owned)
            self.assertTrue(svc.stop())
            httpd.shutdown.assert_called_once()
            httpd.server_close.assert_called_once()
            app.close.assert_called_once()
            self.assertEqual(svc.status, service.STOPPED)


if __name__ == "__main__":
    unittest.main()
