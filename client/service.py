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
from client.lock import pid_alive


STOPPED = "stopped"
STARTING = "starting"
RUNNING = "running"
EXTERNAL = "external"
ERROR = "error"

LOG_LIMIT = 400


class ServiceError(RuntimeError):
    pass


class ServiceCancelled(ServiceError):
    """The user stopped the service while it was still starting."""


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
    """Explicitly stop a service process the client did not spawn.

    Tries a graceful request first, then a forced kill, and reports whether the
    process is actually gone instead of trusting taskkill's exit code.
    """
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(["taskkill", "/PID", str(pid), "/T"],
                           creationflags=flags, capture_output=True, timeout=10, check=False)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and pid_alive(pid):
                time.sleep(0.1)
            if pid_alive(pid):
                subprocess.run(["taskkill", "/F", "/PID", str(pid), "/T"],
                               creationflags=flags, capture_output=True, timeout=10, check=False)
                time.sleep(0.2)
            return not pid_alive(pid)
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and pid_alive(pid):
            time.sleep(0.1)
        if pid_alive(pid):
            os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            time.sleep(0.2)
        return not pid_alive(pid)
    except (OSError, subprocess.SubprocessError):
        return False


class ManagedService:
    """Starts/stops `play.py` in a hidden process and polls `/api/health`.

    An already-listening app on the same port is treated as an external service:
    the client attaches read-only and never kills it unless explicitly told to.

    ``config`` is the address the user wants.  ``api`` always points at the
    address that is actually running (or being stopped).  Changing the port
    while a service is up therefore never loses track of the old process: the
    new address is adopted right after the old process is stopped and
    ``needs_restart`` tells the UI a restart is required.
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
        self._op_lock = threading.RLock()
        self._proc_lock = threading.RLock()
        self._starting = False
        # Set by stop() so a start() waiting for /api/health can abort promptly.
        self._cancel = threading.Event()
        # Only the start() that owns the current token may clear `_starting`;
        # stop()/restart() wait on `_start_done` so lifecycles never overlap.
        self._start_token = 0
        self._start_done = threading.Event()
        self._start_done.set()

    @property
    def starting(self) -> bool:
        return self._starting

    @property
    def needs_restart(self) -> bool:
        """True when the desired host/port differs from the live service."""
        active = (getattr(self.api, "host", None), getattr(self.api, "port", None))
        return self.status in (STARTING, RUNNING, EXTERNAL) and active != (self.config.host, self.config.port)

    def _use_config(self, config: ClientConfig) -> None:
        self.api = self._api_factory(config.host, config.port)

    def _sync_api_to_desired_if_idle(self) -> None:
        """Adopt the desired address only once nothing is running/starting."""
        if self._starting:
            return
        if self.process is not None or self._embedded_httpd is not None:
            return
        active = (getattr(self.api, "host", None), getattr(self.api, "port", None))
        if active != (self.config.host, self.config.port):
            self._use_config(self.config)

    def _mark_stopped(self) -> None:
        self.status = STOPPED
        self.health = None
        self.pid = None
        self.owned = False
        self.started_at = None

    def reconfigure(self, config: ClientConfig) -> None:
        """Apply new desired preferences.

        While a service is starting/running the active API is kept so the old
        process can still be probed and stopped; the new address is picked up
        once it is gone (or by the next start/restart).
        """
        self.config = config
        self._sync_api_to_desired_if_idle()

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
            except (OSError, ValueError):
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
        if self._starting:
            # A spawned service can run behind a venv launcher, so /api/health's
            # pid need not equal Popen.pid.  Any health response after we have
            # spawned (or once the embedded server is up) belongs to our start.
            if self.process is not None or self._embedded_httpd is not None:
                self.owned = True
                self.status = RUNNING
            else:
                # start()'s initial probe found someone else already listening.
                self.owned = False
                self.status = EXTERNAL
            return health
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
        with self._op_lock:
            if self._starting:
                raise ServiceError("服务正在启动中")
            self._start_token += 1
            token = self._start_token
            self._starting = True
            self._start_done.clear()
            self._cancel.clear()
            cfg = self.config
            self._use_config(cfg)
        try:
            existing = self.probe()
            if existing is not None:
                self._auto_open_game()
                return existing
            if self.embedded:
                return self._start_embedded(cfg)

            cmd = build_launch_command(self.project_root, resolve_python(self.project_root), cfg)
            env = build_launch_env(self.project_root)
            self.append_log(f"[client] 启动：{' '.join(cmd[1:])}")
            self.status = STARTING
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(self.project_root), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                    creationflags=_windows_hidden_flags(),
                )
            except OSError as exc:
                self.status = ERROR
                self.append_log(f"[client] 启动失败：{exc}")
                raise ServiceError(f"无法启动服务：{exc}") from exc

            with self._op_lock:
                self.process = proc
            self._log_thread = threading.Thread(
                target=self._reader_loop, args=(proc.stdout,), daemon=True
            )
            self._log_thread.start()

            deadline = time.monotonic() + self.ready_timeout
            while time.monotonic() < deadline:
                if self._cancel.is_set():
                    self.append_log("[client] 启动已取消")
                    self._terminate_process(proc)
                    self._mark_stopped()
                    raise ServiceCancelled("服务启动已取消")
                if proc.poll() is not None:
                    if self._cancel.is_set():
                        # stop() raced with the process exiting: report a
                        # user cancellation, not a startup failure.
                        self._cleanup_process(proc)
                        self._mark_stopped()
                        raise ServiceCancelled("服务启动已取消")
                    self.status = ERROR
                    self.append_log(f"[client] 服务进程提前退出（code={proc.returncode}）")
                    self._cleanup_process(proc)
                    raise ServiceError("服务启动失败，请查看日志")
                health = self.probe()
                if health is not None:
                    self.owned = True
                    self.status = RUNNING
                    self.pid = health.get("pid")
                    self.started_at = time.monotonic()
                    self.append_log(f"[client] 服务就绪：{self.api.base_url}/")
                    # A window from a previous run would show a dead page; close
                    # it so auto-open (or the next click) starts fresh.
                    self.close_viewer()
                    self._auto_open_game()
                    return health
                self._sleep(self.poll_interval)

            self.status = ERROR
            self.append_log("[client] 等待服务就绪超时")
            self._terminate_process(proc)
            raise ServiceError("等待服务就绪超时，请查看日志")
        finally:
            with self._op_lock:
                if self._start_token == token:
                    self._starting = False
                    self._start_done.set()
            self._sync_api_to_desired_if_idle()

    def _start_embedded(self, cfg: ClientConfig) -> dict[str, Any]:
        """Host the web service inside the frozen EXE (no child Python needed)."""
        try:
            from bandori_chess.server import BandoriChessApp, create_http_server
            app = BandoriChessApp(self.project_root)
            httpd = create_http_server(app, host=cfg.host, port=cfg.port)
        except Exception as exc:  # noqa: BLE001 - surfaced to UI
            self.status = ERROR
            self.append_log(f"[client] 内嵌服务启动失败：{exc}")
            raise ServiceError(f"内嵌服务启动失败：{exc}") from exc

        thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="bandori-http")
        with self._op_lock:
            self._embedded_app = app
            self._embedded_httpd = httpd
            self._embedded_thread = thread
        thread.start()
        self.append_log(f"[client] 内嵌服务已启动：{self.api.base_url}/  |  {app.engine.engine_name}")

        deadline = time.monotonic() + max(10.0, self.ready_timeout)
        while time.monotonic() < deadline:
            if self._cancel.is_set():
                self._stop_embedded()
                self._mark_stopped()
                raise ServiceCancelled("服务启动已取消")
            health = self.probe()
            if health is not None and health.get("pid") == os.getpid():
                self.owned = True
                self.status = RUNNING
                self.pid = health.get("pid")
                self.started_at = time.monotonic()
                if cfg.prewarm_local_voice:
                    try:
                        starter = getattr(app, "start_warmup_async", None)
                        if callable(starter):
                            starter(on_status=lambda msg: self.append_log(f"[Local TTS] {msg}"))
                    except Exception as exc:  # noqa: BLE001 - warmup is optional
                        self.append_log(f"[client] 本地语音预热失败：{exc}")
                self.close_viewer()
                self._auto_open_game()
                return health
            self._sleep(self.poll_interval)

        self.status = ERROR
        self._stop_embedded()
        raise ServiceError("内嵌服务未能响应健康检查")

    def _stop_embedded(self) -> bool:
        with self._op_lock:
            httpd, app, thread = self._embedded_httpd, self._embedded_app, self._embedded_thread
            self._embedded_httpd = None
            self._embedded_app = None
            self._embedded_thread = None
        if httpd is None:
            return False
        try:
            httpd.shutdown()
            httpd.server_close()
        finally:
            if app is not None:
                app.close()
            if thread is not None:
                thread.join(timeout=3)
        self.append_log("[client] 内嵌服务已停止")
        return True

    def _terminate_process(self, proc: subprocess.Popen | None) -> bool:
        with self._proc_lock:
            stopped = False
            if proc is not None:
                try:
                    alive = proc.poll() is None
                except Exception:
                    alive = False
                if alive:
                    signal_graceful_stop(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._force_kill_tree(proc)
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            pass
                    stopped = True
                self._cleanup_process(proc)
            return stopped

    @staticmethod
    def _force_kill_tree(proc: subprocess.Popen) -> None:
        """Kill a launcher and the interpreter it spawned (venv redirector)."""
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    capture_output=True, timeout=10, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass

    def _cleanup_process(self, proc: subprocess.Popen | None = None) -> None:
        with self._op_lock:
            current = self.process
            if proc is not None and current is not proc:
                detached = proc
            else:
                detached = current
                self.process = None
                self._log_thread = None
        if detached is not None and detached.stdout is not None:
            try:
                detached.stdout.close()
            except (OSError, ValueError):
                pass

    def stop(self, include_external: bool = False) -> bool:
        was_starting = self._starting
        if was_starting:
            self._cancel.set()
        if self.embedded:
            stopped = self._stop_embedded()
            if was_starting:
                self._start_done.wait(timeout=4.0)
            self._mark_stopped()
            self._sync_api_to_desired_if_idle()
            if stopped:
                self.close_viewer()
            return stopped

        with self._op_lock:
            proc = self.process
        service_pid = (self.health or {}).get("pid") if isinstance(self.health, dict) else None
        health = self.probe()
        stopped = False
        if proc is not None:
            stopped = self._terminate_process(proc)
            # On Windows the venv python.exe may be a launcher; make sure the
            # real interpreter it spawned is gone too.
            if (stopped and os.name == "nt" and service_pid
                    and int(service_pid) != proc.pid and pid_alive(int(service_pid))):
                stop_external_pid(int(service_pid))
        elif health is not None and include_external:
            stopped = stop_external_pid(int(health.get("pid") or 0))
            if stopped:
                self._sleep(self.poll_interval)
                self.probe()
        if was_starting:
            # Let the cancelling start() worker unwind before reporting state.
            self._start_done.wait(timeout=4.0)
        if stopped:
            self.close_viewer()
            self.append_log("[client] 服务已停止")
        self._mark_stopped()
        self._sync_api_to_desired_if_idle()
        return stopped

    def restart(self, include_external: bool | None = None) -> dict[str, Any]:
        if include_external is None:
            include_external = self.config.stop_external_on_close
        self.stop(include_external=include_external)
        self._start_done.wait(timeout=4.0)
        return self.start()

    def shutdown(self, stop_external: bool | None = None) -> None:
        include_external = (self.config.stop_external_on_close
                            if stop_external is None else stop_external)
        self.stop(include_external=include_external)

    def close_viewer(self) -> None:
        """Close the standalone game window so a restarted service opens fresh."""
        with self._viewer_lock:
            viewer = self._viewer
            self._viewer = None
        if viewer is None:
            return
        try:
            if viewer.poll() is None:
                viewer.terminate()
                try:
                    viewer.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    viewer.kill()
                    try:
                        viewer.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            self.append_log("[client] 已关闭对弈窗口")
        except Exception:
            pass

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
