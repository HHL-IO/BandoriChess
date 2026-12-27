"""Headless tests for the game-window environment probes and report extras."""
from __future__ import annotations

import unittest
from unittest import mock

from client import webview
from client.diagnostics import build_report


class WebviewProbeTests(unittest.TestCase):
    def test_runtime_probe_is_not_applicable_off_windows(self):
        fake_os = mock.Mock()
        fake_os.name = "posix"
        with mock.patch.object(webview, "os", fake_os):
            self.assertIsNone(webview.webview2_runtime_installed())

    def test_game_window_status_levels(self):
        with mock.patch.object(webview, "viewer_available", return_value=False):
            status = webview.game_window_status()
        self.assertEqual(status["level"], "missing")
        self.assertIn("窗口组件", status["text"])

        with mock.patch.object(webview, "viewer_available", return_value=True), \
                mock.patch.object(webview, "webview2_runtime_installed", return_value=False):
            status = webview.game_window_status()
        self.assertEqual(status["level"], "missing-runtime")
        self.assertIn("WebView2", status["text"])

        with mock.patch.object(webview, "viewer_available", return_value=True), \
                mock.patch.object(webview, "webview2_runtime_installed", return_value=True):
            self.assertEqual(webview.game_window_status()["level"], "ready")


class ReportExtrasTests(unittest.TestCase):
    def test_report_includes_version_and_window_lines(self):
        report = build_report(
            status="stopped", health=None, llm_settings=None,
            client_config={}, diagnostics=None, version="2.1.0",
            window="独立对弈窗口就绪",
        )
        self.assertIn("客户端版本：2.1.0", report)
        self.assertIn("对弈窗口：独立对弈窗口就绪", report)


if __name__ == "__main__":
    unittest.main()
