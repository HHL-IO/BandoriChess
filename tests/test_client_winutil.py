"""Windows live-resize helper: clear Tk's CS_HREDRAW/CS_VREDRAW class bits."""
from __future__ import annotations

import os
import unittest

from client.ui import winutil


class WinUtilTests(unittest.TestCase):
    def test_noop_off_windows(self):
        if os.name == "nt":
            self.skipTest("non-Windows behaviour")
        self.assertFalse(winutil.enable_fast_resize(None))
        self.assertIsNone(winutil.window_class_style(None))

    def test_fast_resize_clears_tk_class_bits(self):
        if os.name != "nt":
            self.skipTest("Windows-only Win32 window class attributes")
        try:
            import tkinter as tk
        except Exception as exc:  # pragma: no cover - platform dependent
            self.skipTest(f"tkinter unavailable: {exc}")
        try:
            root = tk.Tk()
            tk.Canvas(root, width=40, height=40).pack()
            tk.Label(root, text="resize probe").pack()
        except Exception as exc:  # pragma: no cover - headless display
            self.skipTest(f"no Tk display: {exc}")
        try:
            root.geometry("360x240")
            root.update()
            self.assertTrue(winutil.enable_fast_resize(root))
            styles = winutil.tk_class_styles(root)
            self.assertIn("TkTopLevel", styles)
            self.assertIn("TkChild", styles, "Tk widget child HWNDs were not found")
            # CS_HREDRAW (0x2) / CS_VREDRAW (0x1) are what made every resize
            # repaint all Tk widgets; both must be gone, and calling again stays safe.
            self.assertEqual(styles["TkTopLevel"] & 0x0003, 0)
            self.assertEqual(styles["TkChild"] & 0x0003, 0)
            self.assertTrue(winutil.enable_fast_resize(root))
            self.assertEqual(winutil.tk_class_styles(root), styles)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
