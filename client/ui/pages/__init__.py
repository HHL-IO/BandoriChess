"""Page containers for the desktop control panel."""
from __future__ import annotations

import tkinter as tk

from client import theme


class Page(tk.Frame):
    """Base page with lifecycle hooks called by the main window."""

    title = "页签"

    def __init__(self, master, app):
        super().__init__(master, bg=theme.BG, bd=0, highlightthickness=0)
        self.app = app

    def on_activate(self) -> None:
        pass

    def on_tick(self) -> None:
        pass

    def on_service_change(self) -> None:
        pass
