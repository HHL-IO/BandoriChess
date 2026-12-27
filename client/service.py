"""Ownership-aware lifecycle management for the local web service."""
from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from client import browser
from client.api import APP_ID, ChessApi
from client.config import ClientConfig


STOPPED = "stopped"
STARTING = "starting"
RUNNING = "running"
EXTERNAL = "external"
ERROR = "error"

LOG_LIMIT = 400


class ServiceError(RuntimeError):
    pass


def resolve_python(project_root: Path) -> Path:
    candidate = project_root / ".venv" / "Scripts" / "python.exe"
    if candidate.is_file():
        return candidate
    return Path(sys.executable)


def build_launch_command(project_root: Path, python_exe: Path, cfg: ClientConfig) -> list[str]:
    cmd = [str(python_exe), "-B", "-X", "utf8", "play.py", "--port", str(cfg.port)]
    cmd.append("--no-browser")
    if not cfg.prewarm_local_voice:
        cmd.append("--no-warmup")
    return cmd


def build_launch_env(project_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    return env


def _windows_hidden_flags() -> int:
    flags = 0
    if os.name == "nt":
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return flags


def signal_graceful_stop(proc: subprocess.Popen) -> None:
    """Ask a child console process to exit cleanly (play.py handles KeyboardInterrupt)."""
    if os.name == "nt":
        try:
            import ctypes
            # CTRL_BREAK_EVENT = 2; works with CREATE_NEW_PROCESS_GROUP even when hidden.
            if ctypes.windll.kernel32.GenerateConsoleCtrlEvent(2, proc.pid):
                return
        except Exception:
            pass
    proc.terminate()


def stop_external_pid(pid: int) -> bool:
    """Explicitly stop a service process the client did not spawn."""
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T"],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           capture_output=True, timeout=10, check=False)
        else:
            os.kill(pid, signal.SIGTERM)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


class ManagedService:
    """Starts/stops `play.py` in a hidden process and polls `/api/health`.

    An already-listening app on the same port is treated as an external service:
    the client attaches read-only and never kills it unless explicitly told to.
    """

    def __init__(self, project_root: Path, config: ClientConfig,
                 api_factory: Callable[[str, int], ChessApi] | None = None,
                 ready_timeout: float = 60.0, poll_interval: float = 0.25,
                 sleep: Callable[[float], None] = time.sleep,
                 embedded: bool | None = None):
        self.project_root = Path(project_root)
        self.config = config
        self._api_factory = api_factory or (lambda host, port: ChessApi(host, port))
        self.api = self._api_factory(config.host, config.port)
        self.ready_timeout = float(ready_timeout)
        self.poll_interval = float(poll_interval)
        self._sleep = sleep
        self.embedded = bool(getattr(sys, "frozen", False)) if embedded is None else embedded
        self._embedded_app: Any = None
        self._embedded_httpd: Any = None
        self._embedded_thread: threading.Thread | None = None
        self.status = STOPPED
        self.health: dict[str, Any] | None = None
        self.pid: int | None = None
        self.owned = False
        self.started_at: float | None = None
        self.process: subprocess.Popen | None = None
        self.logs: deque[str] = deque(maxlen=LOG_LIMIT)
        self._log_thread: threading.Thread | None = None
        self._viewer: subprocess.Popen | None = None
        self._viewer_lock = threading.Lock()

    def reconfigure(self, config: ClientConfig) -> None:
        """Apply new host/port; caller must restart the service if port changed."""
        self.config = config
        self.api = self._api_factory(config.host, config.port)

    def append_log(self, line: str) -> None:
        text = line.rstrip("\r\n")
        if text:
            self.logs.append(text)

    def clear_logs(self) -> None:
        self.logs.clear()

    def _reader_loop(self, stream: Any) -> None:
        try:
            for line in iter(stream.readline, ""):
                self.append_log(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def probe(self) -> dict[str, Any] | None:
        health = self.api.health()
        self.health = health
        if health is None:
            if self.status not in (STARTING,):
                self.status = STOPPED
                self.pid = None
                self.owned = False
            return None
        self.pid = health.get("pid")
        if self.embedded and health.get("pid") == os.getpid():
            self.owned = True
        if self.owned and (self.embedded
                           or (self.process is not None and self.process.poll() is None)):
            self.status = RUNNING
        else:
            self.owned = False
            self.status = EXTERNAL
        return health

    def start(self) -> dict[str, Any]:
        existing = self.probe()
        if existing is not None:
            self._auto_open_game()
            return existing
        if self.embedded:
            return self._start_embedded()

        cmd = build_launch_command(self.project_root, resolve_python(self.project_root), self.config)
        env = build_launch_env(self.project_root)
        self.append_log(f"[client] 启动：{' '.join(cmd[1:])}")
        self.status = STARTING
        try:
            self.process = subprocess.Popen(
                cmd, cwd=str(self.project_root), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=_windows_hidden_flags(),
            )
        except OSError as exc:
            self.status = ERROR
            self.append_log(f"[client] 启动失败：{exc}")
            raise ServiceError(f"无法启动服务：{exc}") from exc

        self._log_thread = threading.Thread(
            target=self._reader_loop, args=(self.process.stdout,), daemon=True
        )
        self._log_thread.start()

        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.status = ERROR
                self.append_log(f"[client] 服务进程提前退出（code={self.process.returncode}）")
                self._cleanup_process()
                raise ServiceError("服务启动失败，请查看日志")
            health = self.probe()
            if health is not None:
                self.owned = True
                self.status = RUNNING
                self.pid = health.get("pid")
                self.started_at = time.monotonic()
                self.append_log(f"[client] 服务就绪：{self.api.base_url}/")
                self._auto_open_game()
                return health
            self._sleep(self.poll_interval)

        self.status = ERROR
        self.append_log("[client] 等待服务就绪超时")
        self.stop()
        raise ServiceError("等待服务就绪超时，请查看日志")

    def _start_embedded(self) -> dict[str, Any]:
        """Host the web service inside the frozen EXE (no child Python needed)."""
        try:
            from bandori_chess.server import BandoriChessApp, create_http_server
            app = BandoriChessApp(self.project_root)
            if self.config.prewarm_local_voice:
                try:
                    app.warmup_voice(on_status=self.append_log)
                except Exception as exc:  # noqa: BLE001 - warmup is optional
                    self.append_log(f"[client] 本地语音预热失败：{exc}")
            httpd = create_http_server(app, host=self.config.host, port=self.config.port)
        except Exception as exc:  # noqa: BLE001 - surfaced to UI
            self.status = ERROR
            self.append_log(f"[client] 内嵌服务启动失败：{exc}")
            raise ServiceError(f"内嵌服务启动失败：{exc}") from exc

        self._embedded_app = app
        self._embedded_httpd = httpd
        self._embedded_thread = threading.Thread(
            target=httpd.serve_forever, daemon=True, name="bandori-http"
        )
        self._embedded_thread.start()
        self.append_log(f"[client] 内嵌服务已启动：{self.api.base_url}/  |  {app.engine.engine_name}")
        deadline = time.monotonic() + max(10.0, self.ready_timeout)
        while time.monotonic() < deadline:
            health = self.probe()
            if health is not None:
                self.owned = True
                self.status = RUNNING
                self.pid = health.get("pid")
                self.started_at = time.monotonic()
                self._auto_open_game()
                return health
            self._sleep(self.poll_interval)
        self.status = ERROR
        self.stop()
        raise ServiceError("内嵌服务未能响应健康检查")

    def stop(self, include_external: bool = False) -> bool:
        if self.embedded and self._embedded_httpd is not None:
            httpd, app, thread = self._embedded_httpd, self._embedded_app, self._embedded_thread
            self._embedded_httpd = None
            self._embedded_app = None
            self._embedded_thread = None
            try:
                httpd.shutdown()
                httpd.server_close()
            finally:
                if app is not None:
                    app.close()
                if thread is not None:
                    thread.join(timeout=3)
            self.status = STOPPED
            self.health = None
            self.pid = None
            self.owned = False
            self.started_at = None
            self.append_log("[client] 内嵌服务已停止")
            return True
        health = self.probe()
        stopped = False
        proc = self.process
        if proc is not None:
            if proc.poll() is None:
                signal_graceful_stop(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
                stopped = True
            self._cleanup_process()
        elif health is not None and include_external:
            stopped = stop_external_pid(int(health.get("pid") or 0))
            if stopped:
                self._sleep(self.poll_interval)
                self.probe()
        self.status = STOPPED
        self.health = None
        self.pid = None
        self.owned = False
        self.started_at = None
        if stopped:
            self.append_log("[client] 服务已停止")
        return stopped

    def restart(self) -> dict[str, Any]:
        self.stop(include_external=self.config.stop_external_on_close)
        return self.start()

    def shutdown(self, stop_external: bool | None = None) -> None:
        include_external = (self.config.stop_external_on_close
                            if stop_external is None else stop_external)
        self.stop(include_external=include_external)

    def _auto_open_game(self) -> None:
        if self.config.auto_open_browser:
            try:
                self.open_browser()
            except (OSError, ValueError):
                pass  # Already recorded; the local service is still usable.

    def open_browser(self) -> None:
        url = self.api.base_url + "/"
        with self._viewer_lock:
            if self._viewer is not None and self._viewer.poll() is None:
                browser.activate_game(self._viewer.pid)
                return
            try:
                self._viewer = browser.open_game(url, self.project_root)
                self.append_log(f"[client] 已请求打开独立对弈窗口：{url}")
            except (OSError, ValueError) as exc:
                self.append_log(f"[client] 打开对弈窗口失败：{exc}")
                raise

    def _cleanup_process(self) -> None:
        proc = self.process
        self.process = None
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        self._log_thread = None
