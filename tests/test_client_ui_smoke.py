"""Offscreen Tk smoke test for the control panel.

Skipped automatically on headless machines where Tk cannot open a display.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from client.ui.widgets import ScrollableFrame


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ControlPanelSmokeTests(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter as tk
        except Exception as exc:  # pragma: no cover - platform dependent
            self.skipTest(f"tkinter unavailable: {exc}")
        try:
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:  # pragma: no cover - headless CI
            self.skipTest(f"no Tk display: {exc}")
        (PROJECT_ROOT / ".runtime").mkdir(exist_ok=True)

    @staticmethod
    def _pump(app, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not app._closed_ui:
            try:
                app.update()
            except Exception:
                return
            time.sleep(0.01)

    @staticmethod
    def _scroll(page) -> ScrollableFrame | None:
        for child in page.winfo_children():
            if isinstance(child, ScrollableFrame):
                return child
        return None

    def test_console_builds_pages_and_saves_launch_options_without_service(self):
        from client.ui.shell import ControlPanel

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            root = Path(tmp)
            (root / ".runtime").mkdir()
            (root / ".runtime" / "client_settings.json").write_text(json.dumps({
                "auto_start_service": False, "auto_open_browser": False,
                "port": 19997, "active_tab": "service",
            }), encoding="utf-8")
            app = ControlPanel(root)
            app.withdraw()
            try:
                self._pump(app, 0.8)
                if os.name == "nt":
                    from client.ui import winutil
                    styles = winutil.tk_class_styles(app)
                    self.assertIn("TkChild", styles)
                    self.assertTrue(styles, "no Tk window classes found")
                    self.assertTrue(all(not (style & 0x0003)
                                        for style in styles.values()),
                                    f"live resize still repaints: {styles}")
                for key in ("service", "history", "settings", "data", "diagnostics"):
                    app.select_tab(key)
                    self._pump(app, 0.2)

                service = app.pages["service"]
                settings = app.pages["settings"]
                data = app.pages["data"]
                self.assertEqual(app.service.status, "stopped")
                self.assertEqual(settings.btn_save._state, "disabled")
                self.assertEqual(settings.btn_reload._state, "disabled")
                self.assertEqual(data.btn_refresh._state, "disabled")
                self.assertEqual(data.btn_prune._state, "disabled")

                # Launch options validate and persist without any toggles.
                service.port.set("abc")
                self.assertFalse(service._apply_options(silent=True))
                self.assertIn("端口", service.hint.cget("text"))
                service.port.set("19998")
                self.assertTrue(service._apply_options(silent=True))
                self.assertEqual(app.config.port, 19998)
                self.assertIn("19998", service.hint.cget("text"))

                report = app.pages["diagnostics"].text.get("1.0", "end")
                self.assertIn("Bandori Chess 控制台诊断", report)
                self.assertIn("对弈窗口", report)

                # Each content-heavy page is wrapped in a working scroll container.
                for page in (service, app.pages["history"], settings, data):
                    scroll = self._scroll(page)
                    self.assertIsNotNone(scroll, f"{page.title} has no scroll container")
                    app.update()
                    bbox = scroll.canvas.bbox("all")
                    self.assertIsNotNone(bbox)
                    self.assertGreater(bbox[3], 0)
            finally:
                app.on_close()
                self._pump(app, 5.0)
            self.assertTrue(app._closed_ui)


if __name__ == "__main__":
    unittest.main()
