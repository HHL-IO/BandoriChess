"""Service control page: start/stop/restart, launch options and styled logs."""
from __future__ import annotations

from pathlib import Path
import time
from tkinter import Frame, Label

from client import theme
from client.service import ServiceCancelled
from client.ui.pages import Page
from client.ui.widgets import (Button, Card, CardHeader, Field, LogView,
                               ScrollableFrame, StatusPill, Toggle, confirm, error)
from client.webview import game_window_status


class ServicePage(Page):
    title = "服务"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self._last_logs = None
        self._options_dirty = False
        self._applying = False
        self._window_cache: dict | None = None
        self._window_at = 0.0
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        scroll = ScrollableFrame(self)
        scroll.grid(row=0, column=0, sticky="nsew")
        content = scroll.body
        content.columnconfigure(0, weight=1)

        # --- Hero: status + primary actions ---
        hero = Card(content, pad=18)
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
        pair = Frame(content, bg=theme.BG, bd=0)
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
        for field in (self.port, self.project_root):
            field.entry.bind("<Return>", lambda _e: self._apply_options())
            field.entry.bind("<FocusOut>", lambda _e: self._apply_options(silent=True))
        self.port.var.trace_add("write", lambda *_: self._mark_dirty())
        self.project_root.var.trace_add("write", lambda *_: self._mark_dirty())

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

        apply_row = Frame(ob, bg=theme.SURFACE, bd=0)
        apply_row.pack(fill="x", pady=(4, 0))
        Button(apply_row, "应用启动选项", variant="secondary", height=28, size=9,
               command=self._apply_options).pack(side="left", padx=(0, 10))
        self.hint = Label(
            apply_row,
            text="修改端口或项目目录后请点「应用启动选项」；端口变更在重启服务后生效。",
            bg=theme.SURFACE, fg=theme.MUTED,
            font=theme.font(9), anchor="w", justify="left",
            wraplength=theme.s(420),
        )
        self.hint.pack(side="left", fill="x", expand=True)

        info_card = Card(pair, pad=14)
        info_card.grid(row=0, column=1, sticky="nsew")
        ib = info_card.body
        CardHeader(ib, "运行状态", "实时").pack(fill="x", pady=(0, 10))
        self.stat_labels = {}
        for idx, (key, label) in enumerate((
            ("url", "地址"), ("pid", "PID"), ("engine", "引擎"),
            ("stockfish", "强引擎"), ("owner", "归属"), ("window", "对弈窗口"),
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
        logs = Card(content, pad=14)
        logs.grid(row=2, column=0, sticky="ew")
        logs.body.rowconfigure(1, weight=1)
        logs.body.columnconfigure(0, weight=1)
        CardHeader(logs.body, "运行日志", "服务输出与客户端事件"
                   ).grid(row=0, column=0, sticky="w", pady=(0, 8))
        Button(logs.body, "清空日志", variant="ghost", height=28, size=9,
               command=lambda: self.app.service.clear_logs()
               ).grid(row=0, column=1, sticky="e", pady=(0, 8))
        self.log_view = LogView(logs.body, height=10)
        self.log_view.grid(row=1, column=0, columnspan=2, sticky="nsew")
        scroll.bind_wheel_to_children()

    def _mark_dirty(self) -> None:
        if self._applying:
            return
        self._options_dirty = True
        try:
            self.hint.configure(
                text="启动选项有修改，点击「应用启动选项」保存（端口变更在重启服务后生效）。",
                fg=theme.WARN,
            )
        except Exception:
            pass

    def _read_options(self) -> tuple[int, str]:
        try:
            port = int(self.port.get().strip())
        except ValueError:
            raise ValueError("端口必须是 1–65535 的整数") from None
        if not 1 <= port <= 65535:
            raise ValueError("端口必须是 1–65535 的整数")
        root_text = self.project_root.get().strip()
        if root_text:
            candidate = Path(root_text).expanduser()
            if not candidate.is_dir():
                raise ValueError("项目目录不存在")
            try:
                current = candidate.resolve() == self.app.project_root.resolve()
            except OSError:
                current = False
            # The already-resolved root is always valid, even in a bare EXE
            # folder whose assets live inside _internal/.
            if not current and not any((
                (candidate / "private").is_dir(),
                (candidate / "play.py").is_file(),
                (candidate / "web_stage").is_dir(),
            )):
                raise ValueError("项目目录无效：需包含 private/、play.py 或 web_stage/")
        return port, root_text

    def _apply_options(self, *, silent: bool = False) -> bool:
        """Validate and persist launch options; returns True when saved."""
        try:
            port, root_text = self._read_options()
        except ValueError as exc:
            if not silent:
                error(self, str(exc))
            self.hint.configure(text=str(exc), fg=theme.ERR)
            return False
        cfg = self.app.config
        old_port = cfg.port
        old_root = cfg.project_root
        port_changed = port != old_port
        cfg.port = port
        cfg.project_root = root_text
        cfg.auto_start_service = self.auto_start.get()
        cfg.auto_open_browser = self.auto_browser.get()
        cfg.prewarm_local_voice = self.prewarm.get()
        cfg.stop_external_on_close = self.stop_external.get()
        self._applying = True
        try:
            self.app.update_config(cfg)
        finally:
            self._applying = False
        self._options_dirty = False
        svc = self.app.service
        active = svc.status in ("running", "external", "starting") or svc.starting
        if port_changed and active:
            self.hint.configure(
                text=f"端口已改为 {port}，重启服务后生效（当前仍连接端口 {svc.api.port}）。",
                fg=theme.WARN,
            )
        elif port_changed:
            self.hint.configure(text=f"端口已改为 {port}，服务启动后生效。", fg=theme.OK)
        elif root_text != old_root:
            self.hint.configure(text="项目目录已保存，重启客户端后生效。", fg=theme.WARN)
        else:
            self.hint.configure(text="启动选项已保存。", fg=theme.OK)
        self.sync_status()
        if port_changed and not active:
            self.app.refresh_status()
        return True

    def _save_prefs(self) -> None:
        """Toggle handlers save everything, including edited port/directory."""
        self._apply_options()

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(exc, ServiceCancelled):
            self.app.refresh_status()
            return
        error(self, str(exc))

    def _start(self):
        svc = self.app.service
        if svc.status == "starting" or svc.starting:
            return
        if not self._apply_options(silent=True):
            return
        self.app.run_async(self.app.service.start,
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=self._handle_error,
                           key="service:start", coalesce=True)

    def _stop(self):
        svc = self.app.service
        if svc.status == "external" and not confirm(
                self, "当前连接的是非本客户端启动的服务，确定要停止它吗？"):
            return
        self.app.run_async(lambda: svc.stop(include_external=True),
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=self._handle_error,
                           key="service:stop", coalesce=True)

    def _restart(self):
        svc = self.app.service
        if svc.status == "starting" or svc.starting:
            return
        if svc.status == "external" and not confirm(
                self, "当前连接的是非本客户端启动的服务，重启将先停止它，确定继续吗？"):
            return
        if not self._apply_options(silent=True):
            return
        self.app.run_async(lambda: svc.restart(include_external=True),
                           on_done=lambda _: self.app.refresh_status(),
                           on_error=self._handle_error,
                           key="service:restart", coalesce=True)

    def _open_browser(self):
        self.app.open_browser()

    def _copy_url(self) -> None:
        svc = self.app.service
        url = svc.api.base_url + "/"
        self.clipboard_clear()
        self.clipboard_append(url)
        self.update()
        svc.append_log(f"[client] 已复制对弈地址：{url}")

    def on_tick(self) -> None:
        self.sync_status()
        logs = tuple(self.app.service.logs)
        if logs != self._last_logs:
            self._last_logs = logs
            self.log_view.set_lines(list(logs))

    def on_service_change(self) -> None:
        self.sync_status()

    def sync_status(self) -> None:
        svc = self.app.service
        now = time.monotonic()
        if self._window_cache is None or now - self._window_at > 8.0:
            self._window_cache = game_window_status()
            self._window_at = now
        health = svc.health or {}
        warmup = (health.get("voice_warmup") or {}).get("state") if isinstance(health, dict) else None
        starting = bool(getattr(svc, "starting", False))
        status = svc.status
        shown = "starting" if starting and status in ("stopped", "error") else status
        label = {
            "running": "运行中（客户端托管）",
            "external": "运行中（已连接外部服务）",
            "starting": "启动中…",
            "stopped": "未启动",
            "error": "启动失败",
        }.get(shown, shown)
        if shown in ("running", "external") and warmup == "warming":
            label = "运行中 · 本地语音预热中…"
        elif shown == "running" and warmup == "failed":
            label = "运行中 · 语音预热失败"
        self.status.set_status(shown, label)
        engine = health.get("engine", "—")
        stockfish = "Stockfish" if health.get("has_stockfish") else "内置引擎"
        pid = svc.pid or "—"
        warm_note = ""
        if warmup == "warming":
            warm_note = "  ·  本地语音预热中…"
        elif warmup == "failed":
            warm_note = "  ·  本地语音预热失败"
        self.info.configure(text=f"PID {pid}  ·  {engine}{warm_note}")
        self.stat_labels["url"].configure(text=svc.api.base_url + "/")
        self.stat_labels["pid"].configure(text=str(pid))
        self.stat_labels["engine"].configure(text=str(engine))
        self.stat_labels["stockfish"].configure(text=stockfish)
        self.stat_labels["owner"].configure(text=(
            "客户端托管" if svc.owned else ("已连接外部服务" if svc.status == "external" else "—")))
        self.stat_labels["window"].configure(text=str(self._window_cache.get("text", "—")))
        busy = starting or shown == "starting"
        active = shown in ("running", "external")
        self.btn_start.configure(state="disabled" if busy or active else "normal")
        self.btn_stop.configure(state="disabled" if (shown in ("stopped", "error") and not starting) else "normal")
        self.btn_restart.configure(state="disabled" if busy else "normal")
        self.btn_browser.configure(state="disabled" if not active else "normal")
        self.btn_copy_url.configure(state="disabled" if not active else "normal")
