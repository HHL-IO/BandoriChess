"""Main desktop window: modern header, navigation rail, status polling."""
from __future__ import annotations

from pathlib import Path
import time
import tkinter as tk
from tkinter import Canvas, Frame, Label
from typing import Any, Callable

from client import __version__ as CLIENT_VERSION, browser, theme, webview
from client.config import ClientConfig, ClientConfigStore, config_path_for
from client.lock import SingleInstanceLock
from client.service import ManagedService, ServiceCancelled
from client.ui import widgets
from client.ui.pages import Page
from client.ui.pages.data_page import DataPage
from client.ui.pages.diagnostics_page import DiagnosticsPage
from client.ui.pages.history_page import HistoryPage
from client.ui.pages.service_page import ServicePage
from client.ui.pages.settings_page import SettingsPage

theme.enable_dpi_awareness()

TAB_KEYS = ("service", "history", "settings", "data", "diagnostics")
LEGACY_TABS = {"服务": "service", "棋局记录": "history", "参数配置": "settings",
               "数据检查": "data", "诊断": "diagnostics"}
NAV_ITEMS = (
    ("service", "◉", "服务总览", ServicePage),
    ("history", "♜", "棋局记录", HistoryPage),
    ("settings", "⚙", "参数配置", SettingsPage),
    ("data", "▦", "数据检查", DataPage),
    ("diagnostics", "✦", "诊断报告", DiagnosticsPage),
)


class NavButton(Frame):
    def __init__(self, master, glyph: str, label: str, command: Callable[[], None]):
        super().__init__(master, bg=theme.SIDEBAR, bd=0, highlightthickness=0,
                         cursor="hand2")
        self._cmd = command
        self._active = False
        self._hover = False
        self._children: list[Any] = []
        self._accent = Canvas(self, width=theme.s(3), height=theme.s(42),
                              bg=theme.SIDEBAR, highlightthickness=0, bd=0)
        self._accent.pack(side="left", fill="y")
        row = Frame(self, bg=theme.SIDEBAR, bd=0, highlightthickness=0)
        row.pack(side="left", fill="both", expand=True,
                 padx=(theme.s(10), theme.s(8)), pady=theme.s(5))
        self._icon = Label(row, text=glyph, bg=theme.SIDEBAR, fg=theme.MUTED,
                           font=theme.font(13), width=2, anchor="center")
        self._icon.pack(side="left")
        self._text = Label(row, text=label, bg=theme.SIDEBAR, fg=theme.MUTED,
                           font=theme.font(10), anchor="w")
        self._text.pack(side="left", padx=(theme.s(6), 0))
        self._children = [self, self._accent, row, self._icon, self._text]
        for w in self._children:
            w.bind("<Button-1>", lambda _e: self._cmd())
            w.bind("<Enter>", lambda _e: self._hover_changed(True))
            w.bind("<Leave>", lambda _e: self._hover_changed(False))
        self._paint()

    def _hover_changed(self, on: bool) -> None:
        self._hover = on
        self._paint()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._paint()

    def _paint(self) -> None:
        bg = theme.SURFACE_2 if self._active else (
            theme.mix(theme.SIDEBAR, theme.SURFACE, 0.55) if self._hover
            else theme.SIDEBAR)
        fg = theme.TEXT if self._active else (
            theme.TEXT_SOFT if self._hover else theme.MUTED)
        for w in self._children:
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass
        self._icon.configure(fg=theme.ACCENT if self._active else fg)
        self._text.configure(fg=fg)
        self._accent.delete("all")
        if self._active:
            self._accent.create_rectangle(0, theme.s(8), theme.s(3), theme.s(34),
                                          fill=theme.ACCENT, outline="")


class ControlPanel(tk.Tk):
    def __init__(self, project_root: Path):
        super().__init__()
        theme.apply_scaling(self)
        self.project_root = Path(project_root)
        self.config_store = ClientConfigStore(config_path_for(self.project_root))
        self.config: ClientConfig = self.config_store.load()
        self._lock = SingleInstanceLock(self.project_root / ".runtime" / "client.lock")
        if not self._lock.acquire():
            widgets.error(self, "控制台已在运行，请先关闭已有窗口。")
            self.destroy()
            return
        self.service = ManagedService(self.project_root, self.config)
        self.runner = widgets.AsyncRunner(self)
        self._last_status: str | None = None
        self._last_sig: tuple | None = None
        self._closing = False
        self._closed_ui = False
        self._toast_text = ""
        self._toast_until = 0.0
        self._version_warned: set[str] = set()
        self._nav: dict[str, NavButton] = {}

        theme.apply_theme(self)
        w = min(theme.s(self.config.window_width), int(self.winfo_screenwidth() * 0.94))
        h = min(theme.s(self.config.window_height), int(self.winfo_screenheight() * 0.90))
        self.title("Bandori Chess · 对弈控制台")
        self.geometry(f"{w}x{h}")
        self.minsize(min(theme.s(1040), w), min(theme.s(680), h))
        self.configure(bg=theme.BG, padx=0, pady=0)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_header()
        self._build_body()
        self._build_statusbar()
        for idx, key in enumerate(TAB_KEYS):
            self.bind(f"<Control-Key-{idx + 1}>", lambda _e, k=key: self.select_tab(k))

        if self.config.auto_start_service:
            self.run_async(self.service.start,
                           on_done=lambda _: self.refresh_status(),
                           on_error=self._handle_service_error,
                           key="service:start", coalesce=True)
        else:
            self.run_async(self.service.probe,
                           on_done=lambda _: self.refresh_status(),
                           on_error=self._report_error)
        self.after(600, self._tick)

    def _build_header(self) -> None:
        bar = Frame(self, bg=theme.BG, bd=0, height=theme.s(74), highlightthickness=0)
        bar.pack(fill="x", padx=theme.s(20), pady=(theme.s(16), theme.s(12)))
        bar.pack_propagate(False)

        brand = Frame(bar, bg=theme.BG, bd=0)
        brand.pack(side="left", fill="y")
        mark_size = theme.s(44)
        mark = Canvas(brand, width=mark_size, height=mark_size, bg=theme.BG,
                      highlightthickness=0, bd=0)
        mark.pack(side="left", padx=(0, theme.s(12)))
        widgets._rounded(mark, 1, 1, mark_size - 1, mark_size - 1, theme.s(12),
                         fill=theme.mix(theme.SURFACE_2, theme.GIRL_DIM, 0.45),
                         outline=theme.mix(theme.LINE, theme.GIRL, 0.45), width=1)
        mark.create_text(mark_size / 2, mark_size / 2, text="♞", fill=theme.ACCENT,
                         font=theme.font(22), anchor="center")
        titles = Frame(brand, bg=theme.BG, bd=0)
        titles.pack(side="left", fill="y")
        Label(titles, text="Bandori Chess", bg=theme.BG, fg=theme.TEXT,
              font=theme.font(15, True, display=True), anchor="w"
              ).pack(anchor="w", pady=(2, 0))
        Label(titles, text="Live2D 棋手对弈  ·  桌面控制台", bg=theme.BG,
              fg=theme.MUTED, font=theme.font(9), anchor="w"
              ).pack(anchor="w")

        actions = Frame(bar, bg=theme.BG, bd=0)
        actions.pack(side="right", fill="y")
        self.toolbar_status = widgets.StatusPill(actions, "stopped", "未启动")
        self.toolbar_status.pack(side="left", padx=(0, theme.s(14)))
        self.btn_toggle = widgets.Button(actions, "启动服务", variant="secondary",
                                         command=self._toggle_service)
        self.btn_toggle.pack(side="left", padx=(0, theme.s(8)))
        self.btn_refresh_game = widgets.Button(actions, "刷新对弈", variant="secondary",
                                               command=self.refresh_game_window)
        self.btn_refresh_game.pack(side="left", padx=(0, theme.s(8)))
        self.btn_open = widgets.Button(actions, "进入对弈  ↗", variant="primary",
                                       command=self.open_browser)
        self.btn_open.pack(side="left")

    def _build_body(self) -> None:
        body = Frame(self, bg=theme.BG, bd=0, highlightthickness=0)
        body.pack(fill="both", expand=True, padx=theme.s(20), pady=(0, theme.s(10)))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        rail = Frame(body, bg=theme.SIDEBAR, bd=0, highlightthickness=0,
                     width=theme.s(196))
        rail.grid(row=0, column=0, sticky="nsew", padx=(0, theme.s(14)))
        rail.grid_propagate(False)
        rail.columnconfigure(0, weight=1)
        rail.rowconfigure(1, weight=1)
        Label(rail, text="控制台菜单", bg=theme.SIDEBAR, fg=theme.MUTED,
              font=theme.font(9), anchor="w").grid(row=0, column=0, sticky="w",
                                                  padx=theme.s(18),
                                                  pady=(theme.s(16), theme.s(10)))
        nav_box = Frame(rail, bg=theme.SIDEBAR, bd=0)
        nav_box.grid(row=1, column=0, sticky="new", padx=theme.s(8))
        nav_box.columnconfigure(0, weight=1)
        self.pages: dict[str, Page] = {}
        for idx, (key, glyph, _label, cls) in enumerate(NAV_ITEMS):
            btn = NavButton(nav_box, glyph, _label, lambda k=key: self.select_tab(k))
            btn.grid(row=idx, column=0, sticky="ew", pady=theme.s(2))
            self._nav[key] = btn

        foot = Frame(rail, bg=theme.SIDEBAR, bd=0)
        foot.grid(row=2, column=0, sticky="ew", padx=theme.s(18),
                  pady=(theme.s(8), theme.s(16)))
        Label(foot, text="BC · CONSOLE", bg=theme.SIDEBAR, fg=theme.ACCENT,
              font=theme.font(9, True), anchor="w").pack(anchor="w")
        self.nav_engine = Label(foot, text="引擎  —", bg=theme.SIDEBAR,
                                fg=theme.MUTED, font=theme.font(9), anchor="w",
                                wraplength=theme.s(170), justify="left")
        self.nav_engine.pack(anchor="w", pady=(theme.s(4), 0))

        content = Frame(body, bg=theme.BG, bd=0, highlightthickness=0)
        content.grid(row=0, column=1, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        for key, _glyph, _label, cls in NAV_ITEMS:
            page = cls(content, self)
            self.pages[key] = page
            page.grid(row=0, column=0, sticky="nsew")

        target = self.config.active_tab
        if target not in TAB_KEYS:
            target = LEGACY_TABS.get(target, "service")
        self.select_tab(target, activate=False)

    def _build_statusbar(self) -> None:
        bar = Frame(self, bg=theme.SIDEBAR, bd=0, height=theme.s(34),
                    highlightthickness=0)
        bar.pack(fill="x", padx=theme.s(20), pady=(0, theme.s(12)))
        bar.pack_propagate(False)
        self.statusbar = Label(bar, text="", bg=theme.SIDEBAR, fg=theme.MUTED,
                               font=theme.font(9), anchor="w")
        self.statusbar.pack(side="left", fill="x", expand=True)
        Label(bar, text="关闭控制台将停止其托管的服务", bg=theme.SIDEBAR,
              fg=theme.MUTED, font=theme.font(9), anchor="e"
              ).pack(side="right", padx=(theme.s(12), 0))

    def select_tab(self, key: str, *, activate: bool = True) -> None:
        if key not in self.pages:
            key = "service"
        self.pages[key].tkraise()
        for name, btn in self._nav.items():
            btn.set_active(name == key)
        if activate and self.config.active_tab != key:
            self.config.active_tab = key
            self.config_store.save(self.config)
        self.pages[key].on_activate()

    def run_async(self, fn: Callable[[], Any],
                  on_done: Callable[[Any], None] | None = None,
                  on_error: Callable[[Exception], None] | None = None,
                  *, key: str | None = None, coalesce: bool = False) -> bool:
        return self.runner.run(fn, on_done, on_error or self._report_error,
                               key=key, coalesce=coalesce)

    def _report_error(self, exc: Exception) -> None:
        widgets.error(self, str(exc))

    def _handle_service_error(self, exc: Exception) -> None:
        if isinstance(exc, ServiceCancelled):
            self.refresh_status()
            return
        self._report_error(exc)

    def report_callback_exception(self, exc, val, tb) -> None:
        """Never swallow UI callback tracebacks inside a windowed EXE."""
        import traceback
        detail = traceback.format_exception(exc, val, tb)
        try:
            self.service.append_log("[client] 界面回调异常：" + detail[-1].strip())
        except Exception:
            pass
        widgets.error(self, str(val))

    def open_browser(self) -> None:
        status = webview.game_window_status()
        if status["level"] == "missing-runtime":
            if widgets.confirm(
                    self, "未检测到 Microsoft WebView2 Runtime，独立对弈窗口可能无法显示。\n"
                          "是否改用系统浏览器打开？"):
                self._open_in_system_browser()
                return
        try:
            self.service.open_browser()
        except Exception as exc:  # noqa: BLE001 - offer a working fallback
            if widgets.confirm(self, f"无法打开独立对弈窗口：{exc}\n\n是否改用系统浏览器打开？"):
                self._open_in_system_browser()
            else:
                widgets.error(self, f"无法打开对弈页面：{exc}")

    def _open_in_system_browser(self) -> None:
        url = self.service.api.base_url + "/"
        try:
            browser.open_external(url)
            self.service.append_log(f"[client] 已改用系统浏览器打开：{url}")
            self.show_toast("已在系统浏览器中打开对弈页面")
        except Exception as exc:  # noqa: BLE001 - surfaced in-app
            widgets.error(self, f"无法打开系统浏览器：{exc}")

    def refresh_game_window(self) -> None:
        """Close and reopen the WebView2 window so it reloads the latest state."""
        if self.service.status not in ("running", "external"):
            widgets.error(self, "服务未运行，无法刷新对弈窗口")
            return
        try:
            self.service.close_viewer()
        except Exception:
            pass
        self.open_browser()
        self.show_toast("已刷新对弈窗口")

    def _toggle_service(self) -> None:
        if self.service.starting or self.service.status in ("running", "external", "starting"):
            self._stop_service()
        else:
            self._start_service()

    def _start_service(self) -> None:
        if self.service.starting or self.service.status == "starting":
            return
        self.run_async(self.service.start, on_done=lambda _: self.refresh_status(),
                       on_error=self._handle_service_error,
                       key="service:start", coalesce=True)

    def _stop_service(self) -> None:
        svc = self.service
        if svc.status == "external" and not widgets.confirm(
                self, "当前连接的是非本客户端启动的服务，确定要停止它吗？"):
            return
        self.run_async(lambda: svc.stop(include_external=True),
                       on_done=lambda _: self.refresh_status(),
                       on_error=self._handle_service_error,
                       key="service:stop", coalesce=True)

    def update_config(self, cfg: ClientConfig) -> None:
        self.config = cfg
        self.config_store.save(cfg)
        self.service.reconfigure(cfg)

    @property
    def api(self):
        return self.service.api

    def refresh_status(self) -> None:
        if self._closing:
            return
        if self.service.starting or self.service.status == "starting":
            # The start worker already polls /api/health; just reflect its state.
            self._sync_status()
            return
        if not self.run_async(self.service.probe, on_done=self._sync_status,
                              key="probe", coalesce=True):
            self._sync_status()

    def _sync_status(self, _health=None) -> None:
        if self._closing:
            return
        raw_status = self.service.status
        starting = bool(getattr(self.service, "starting", False))
        status = "starting" if starting and raw_status in ("stopped", "error") else raw_status
        health = self.service.health or {}
        engine = health.get("engine", "—")
        pid = self.service.pid or "—"
        warmup = (health.get("voice_warmup") or {}).get("state") if isinstance(health, dict) else None
        toast = self._toast_text if time.monotonic() < self._toast_until else ""
        sig = (status, engine, pid, warmup, self.service.api.base_url, toast)
        if sig != self._last_sig:
            self._last_sig = sig
            self._check_service_compat(health, status)
            short = {
                "running": "运行中", "external": "已连接外部服务",
                "starting": "启动中…", "stopped": "未启动", "error": "启动失败",
            }
            label = short.get(status, status)
            if status in ("running", "external") and warmup == "warming":
                label += " · 语音预热中"
            self.toolbar_status.set_status(status, label)
            self.nav_engine.configure(text=f"引擎  {engine}")
            self.statusbar.configure(
                text=(toast or
                      f"地址 {self.service.api.base_url}/   ·   PID {pid}   ·   引擎 {engine}"),
                fg=theme.OK if toast else theme.MUTED,
            )
            active = status in ("running", "external")
            self.btn_open.configure(state="normal" if active else "disabled")
            self.btn_refresh_game.configure(state="normal" if active else "disabled")
            if active:
                text, variant = "停止服务", "danger"
            elif status == "starting":
                text, variant = "取消启动", "danger"
            else:
                text, variant = "启动服务", "secondary"
            self.btn_toggle.configure(text=text, variant=variant, state="normal")
        if status != self._last_status:
            self._last_status = status
            for page in self.pages.values():
                page.on_service_change()

    def _check_service_compat(self, health: dict, status: str) -> None:
        """Log once when the attached service is older/newer than this client."""
        if status not in ("running", "external") or not isinstance(health, dict) or not health:
            return
        server_version = str(health.get("version") or "")
        if not server_version:
            if "no-version" not in self._version_warned:
                self._version_warned.add("no-version")
                self.service.append_log(
                    "[client] 所连接的服务未提供版本信息，可能版本较旧；如功能异常请重启服务。"
                )
        elif server_version != CLIENT_VERSION and server_version not in self._version_warned:
            self._version_warned.add(server_version)
            self.service.append_log(
                f"[client] 服务端版本 {server_version} 与客户端 {CLIENT_VERSION} 不一致，"
                "建议重启服务以保持一致。"
            )
        capabilities = health.get("capabilities")
        if isinstance(capabilities, list) and "diagnostics" not in capabilities:
            if "caps" not in self._version_warned:
                self._version_warned.add("caps")
                self.service.append_log("[client] 所连接的服务缺少诊断接口，请重启服务后再试。")

    def show_toast(self, message: str, ms: int = 2600, mark: str = "✓") -> None:
        """Non-modal success/status feedback shown briefly in the status bar."""
        if self._closing:
            return
        self._toast_text = f"{mark} {message}".strip()
        self._toast_until = time.monotonic() + ms / 1000.0
        self._sync_status()
        self.after(int(ms) + 50, self._clear_toast)

    def _clear_toast(self) -> None:
        if self._closing:
            return
        self._toast_text = ""
        self._toast_until = 0.0
        self._last_sig = None
        self._sync_status()

    def _tick(self) -> None:
        if self._closing:
            return
        self.refresh_status()
        for page in self.pages.values():
            page.on_tick()
        self.after(self._tick_delay(), self._tick)

    def _tick_delay(self) -> int:
        """Poll briskly while a service is starting, lazily when idle/minimized."""
        try:
            minimized = self.state() == "iconic"
        except Exception:
            minimized = False
        if minimized:
            return 5000
        status = self.service.status
        if status == "starting":
            return 400
        if status in ("running", "external"):
            return 1500
        return 2000

    def on_close(self) -> None:
        if self._closing:
            return
        svc = self.service
        running = svc.status in ("running", "external", "starting")
        will_stop = svc.owned or (svc.status == "external" and self.config.stop_external_on_close)
        if running and will_stop:
            if not widgets.confirm(
                    self, "服务仍在运行，关闭控制台将停止该服务并关闭对弈窗口。\n"
                          "未完成的对局会保留续盘快照，下次启动可继续；"
                          "如需收入历史，请先在「棋局记录」里保存当前对局。\n确定关闭吗？"):
                return
        self._closing = True
        try:
            self.protocol("WM_DELETE_WINDOW", lambda: None)
        except Exception:
            pass
        self.statusbar.configure(text="正在停止服务并保存配置…")
        self.update_idletasks()
        try:
            self.config_store.save(self.config)
        except Exception:
            pass
        self.after(15000, self._force_close)
        self.run_async(svc.shutdown, on_done=lambda _: self._finish_close(),
                       on_error=lambda _e: self._finish_close(), key="shutdown")

    def _finish_close(self) -> None:
        if self._closed_ui:
            return
        self._closed_ui = True
        try:
            self.runner.close()
        except Exception:
            pass
        try:
            self._lock.release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass

    def _force_close(self) -> None:
        if not self._closed_ui:
            self._finish_close()
