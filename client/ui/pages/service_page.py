"""Service control page: start/stop/restart, launch options and styled logs."""
from __future__ import annotations

from pathlib import Path
from tkinter import Frame, Label

from client import theme
from client.ui.pages import Page
from client.ui.widgets import (Button, Card, CardHeader, Field, LogView,
                               StatusPill, Toggle, confirm, error)


class ServicePage(Page):
    title = "服务"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=0)
        self.rowconfigure(2, weight=1)

        # --- Hero: status + primary actions ---
        hero = Card(self, pad=18)
        hero.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        body = hero.body
        CardHeader(body, "服务控制", "本地 WebGL2 对弈服务").pack(fill="x", pady=(0, 10))

        line = Frame(body, bg=theme.SURFACE, bd=0)
        line.pack(fill="x", pady=(0, 14))
        self.status = StatusPill(line, "stopped", "未启动")
        self.status.pack(side="left")
        self.info = Label(line, text="", bg=theme.SURFACE, fg=theme.MUTED,
                          font=theme.font(9), anchor="w")
        self.info.pack(side="left", padx=(14, 0))

        buttons = Frame(body, bg=theme.SURFACE, bd=0)
        buttons.pack(fill="x")
        self.btn_start = Button(buttons, "启动服务", variant="primary",
                                command=self._start)
        self.btn_start.pack(side="left", padx=(0, 8))
        self.btn_stop = Button(buttons, "停止服务", variant="danger",
                               command=self._stop)
        self.btn_stop.pack(side="left", padx=(0, 8))
        self.btn_restart = Button(buttons, "重启服务", command=self._restart)
        self.btn_restart.pack(side="left", padx=(0, 8))
        self.btn_browser = Button(buttons, "打开网页", variant="accent",
                                  command=self._open_browser)
        self.btn_browser.pack(side="left", padx=(0, 8))
        self.btn_copy_url = Button(buttons, "复制地址", variant="ghost",
                                   command=self._copy_url)
        self.btn_copy_url.pack(side="left", padx=(0, 8))
        Button(buttons, "刷新状态", variant="ghost",
               command=self.app.refresh_status).pack(side="left")

        # --- Options + runtime info ---
        pair = Frame(self, bg=theme.BG, bd=0)
        pair.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        pair.columnconfigure(0, weight=5)
        pair.columnconfigure(1, weight=4)

        opts = Card(pair, pad=14)
        opts.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ob = opts.body
        CardHeader(ob, "启动选项", "修改后按需重启").pack(fill="x", pady=(0, 10))
        fields = Frame(ob, bg=theme.SURFACE, bd=0)
        fields.pack(fill="x")
        fields.columnconfigure(0, weight=1)
        fields.columnconfigure(1, weight=4)
        self.port = Field(fields, "端口", width=8)
        self.port.set(str(app.config.port))
        self.port.grid(row=0, column=0, sticky="ew", padx=(0, 12), pady=(0, 8))
        self.project_root = Field(fields, "项目目录（EXE 可指定）", width=42)
        self.project_root.set(str(app.project_root))
        self.project_root.grid(row=0, column=1, sticky="ew", pady=(0, 8))

        toggles = Frame(ob, bg=theme.SURFACE, bd=0)
        toggles.pack(fill="x", pady=(2, 6))
        self.auto_start = Toggle(toggles, "自动启动服务",
                                 app.config.auto_start_service, size=9,
                                 command=self._save_prefs)
        self.auto_start.grid(row=0, column=0, sticky="w", padx=(0, 16), pady=4)
        self.auto_browser = Toggle(toggles, "自动打开网页",
                                   app.config.auto_open_browser, size=9,
                                   command=self._save_prefs)
        self.auto_browser.grid(row=0, column=1, sticky="w", pady=4)
        self.prewarm = Toggle(toggles, "预热本地语音",
                              app.config.prewarm_local_voice, size=9,
                              command=self._save_prefs)
        self.prewarm.grid(row=1, column=0, sticky="w", padx=(0, 16), pady=4)
        self.stop_external = Toggle(toggles, "关闭时停外部服务",
                                    app.config.stop_external_on_close, size=9,
                                    command=self._save_prefs)
        self.stop_external.grid(row=1, column=1, sticky="w", pady=4)
        self.hint = Label(ob, text="改端口后需重启服务；本地语音预热仅在原装供电时启用。",
                          bg=theme.SURFACE, fg=theme.MUTED,
                          font=theme.font(9), anchor="w")
        self.hint.pack(anchor="w")

        info_card = Card(pair, pad=14)
        info_card.grid(row=0, column=1, sticky="nsew")
        ib = info_card.body
        CardHeader(ib, "运行状态", "实时").pack(fill="x", pady=(0, 10))
        self.stat_labels = {}
        for idx, (key, label) in enumerate((
            ("url", "地址"), ("pid", "PID"), ("engine", "引擎"),
            ("stockfish", "强引擎"), ("owner", "归属"),
        )):
            row = Frame(ib, bg=theme.SURFACE, bd=0)
            row.pack(fill="x", pady=3)
            Label(row, text=label, bg=theme.SURFACE, fg=theme.MUTED,
                  font=theme.font(9), width=6, anchor="w").pack(side="left")
            var = Label(row, text="—", bg=theme.SURFACE, fg=theme.TEXT_SOFT,
                        font=theme.font(9), anchor="w", justify="left",
                        wraplength=theme.s(320))
            var.pack(side="left", fill="x", expand=True)
            self.stat_labels[key] = var

        # --- Logs ---
        logs = Card(self, pad=14)
        logs.grid(row=2, column=0, sticky="nsew")
        logs.body.rowconfigure(1, weight=1)
        logs.body.columnconfigure(0, weight=1)
        CardHeader(logs.body, "运行日志", "服务输出与客户端事件"
                   ).grid(row=0, column=0, sticky="w", pady=(0, 8))
        Button(logs.body, "清空日志", variant="ghost", height=28, size=9,
               command=lambda: self.app.service.clear_logs()
               ).grid(row=0, column=1, sticky="e", pady=(0, 8))
        self.log_view = LogView(logs.body, height=7)
        self.log_view.grid(row=1, column=0, columnspan=2, sticky="nsew")

    def _save_prefs(self) -> None:
        cfg = self.app.config
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            error(self, "端口必须是 1–65535 的整数")
            self.port.set(str(cfg.port))
            return
        port_changed = port != cfg.port
        cfg.port = port
        cfg.project_root = self.project_root.get().strip()
        cfg.auto_start_service = self.auto_start.get()
        cfg.auto_open_browser = self.auto_browser.get()
        cfg.prewarm_local_voice = self.prewarm.get()
        cfg.stop_external_on_close = self.stop_external.get()
        self.app.update_config(cfg)
        if port_changed:
            self.hint.configure(text="端口已变更，请重启服务以生效。")
        elif cfg.project_root and Path(cfg.project_root).resolve() != self.app.project_root.resolve():
            self.hint.configure(text="项目目录已变更，请重启客户端以生效。")

    def _start(self):
        self.app.run_async(self.app.service.start,
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=lambda exc: error(self, str(exc)))

    def _stop(self):
        svc = self.app.service
        if svc.status == "external" and not confirm(
                self, "当前连接的是非本客户端启动的服务，确定要停止它吗？"):
            return
        self.app.run_async(lambda: svc.stop(include_external=True),
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=lambda exc: error(self, str(exc)))

    def _restart(self):
        svc = self.app.service
        self.app.run_async(svc.restart,
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=lambda exc: error(self, str(exc)))

    def _open_browser(self):
        self.app.open_browser()

    def _copy_url(self) -> None:
        svc = self.app.service
        url = svc.api.base_url + "/"
        self.clipboard_clear()
        self.clipboard_append(url)
        svc.append_log(f"[client] 已复制对弈地址：{url}")

    def on_tick(self) -> None:
        self.sync_status()
        self.log_view.set_lines(list(self.app.service.logs))

    def on_service_change(self) -> None:
        self.sync_status()

    def sync_status(self) -> None:
        svc = self.app.service
        label = {
            "running": "运行中（客户端托管）",
            "external": "运行中（已连接外部服务）",
            "starting": "启动中…",
            "stopped": "未启动",
            "error": "启动失败",
        }.get(svc.status, svc.status)
        self.status.set_status(svc.status, label)
        health = svc.health or {}
        engine = health.get("engine", "—")
        stockfish = "Stockfish" if health.get("has_stockfish") else "内置引擎"
        pid = svc.pid or "—"
        self.info.configure(text=f"PID {pid}  ·  {engine}")
        self.stat_labels["url"].configure(text=svc.api.base_url + "/")
        self.stat_labels["pid"].configure(text=str(pid))
        self.stat_labels["engine"].configure(text=str(engine))
        self.stat_labels["stockfish"].configure(text=stockfish)
        self.stat_labels["owner"].configure(text=(
            "客户端托管" if svc.owned else ("已连接外部服务" if svc.status == "external" else "—")))
        busy = svc.status in ("starting",)
        active = svc.status in ("running", "external")
        self.btn_start.configure(state="disabled" if busy or active else "normal")
        self.btn_stop.configure(state="disabled" if svc.status == "stopped" else "normal")
        self.btn_restart.configure(state="disabled" if busy else "normal")
        self.btn_browser.configure(state="disabled" if not active else "normal")
        self.btn_copy_url.configure(state="disabled" if not active else "normal")
