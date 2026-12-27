"""Read-only diagnostics page showing a redacted runtime report."""
from __future__ import annotations

from tkinter import Frame, Label, Text

from client import theme
from client.diagnostics import build_report
from client.ui.pages import Page
from client.ui.widgets import Button, Card, CardHeader, error, info


class DiagnosticsPage(Page):
    title = "诊断"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        card = Card(self, pad=18)
        card.grid(row=0, column=0, sticky="nsew", pady=(0, 12))
        card.body.rowconfigure(1, weight=1)
        card.body.columnconfigure(0, weight=1)
        CardHeader(card.body, "诊断报告", "自动脱敏，可安全复制"
                   ).grid(row=0, column=0, sticky="w", pady=(0, 8))
        Button(card.body, "刷新报告", variant="ghost", height=28, size=9,
               command=self.refresh).grid(row=0, column=1, sticky="e", pady=(0, 8))
        self.text = Text(card.body, height=16, bg=theme.SURFACE_2, fg=theme.TEXT_SOFT,
                         insertbackground=theme.TEXT, relief="flat", borderwidth=0,
                         highlightthickness=1, highlightbackground=theme.LINE_SOFT,
                         font=theme.font(9, mono=True), padx=12, pady=10, wrap="word")
        self.text.grid(row=1, column=0, columnspan=2, sticky="nsew")

        bar = Frame(self, bg=theme.BG, bd=0)
        bar.grid(row=1, column=0, sticky="e", pady=(0, 4))
        Label(bar, text="报告已隐藏密钥与私有路径", bg=theme.BG, fg=theme.MUTED,
              font=theme.font(9), anchor="w").pack(side="left")
        Button(bar, "复制报告", variant="primary", height=30,
               command=self._copy).pack(side="right", padx=(theme.s(12), 0))

    def refresh(self) -> None:
        if self.app.runner.busy:
            retries = getattr(self, "_refresh_retries", 0)
            if retries < 20:
                self._refresh_retries = retries + 1
                self.after(600, self.refresh)
            return
        self._refresh_retries = 0
        svc = self.app.service
        if svc.status not in ("running", "external"):
            self._render(build_report(status=svc.status, health=None,
                                      llm_settings=None, client_config=self.app.config.to_dict(),
                                      diagnostics=None))
            return
        self.app.run_async(self.app.api.get_diagnostics,
                           on_done=lambda diag: self._render(
                               build_report(status=svc.status, health=svc.health,
                                            llm_settings=None,
                                            client_config=self.app.config.to_dict(),
                                            diagnostics=diag)
                           ),
                           on_error=lambda exc: error(self, str(exc)))

    def _render(self, report: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", report)
        self.text.configure(state="disabled")

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end"))
        info(self, "已复制脱敏诊断报告")

    def on_activate(self) -> None:
        self.refresh()

    def on_service_change(self) -> None:
        self.refresh()
