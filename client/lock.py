"""Single-instance lock for the desktop control panel.

Windows uses a named kernel mutex as the authoritative lock: the OS releases it
when the process exits, and it cannot be fooled by PID reuse.  A PID file is
still written for diagnostics.

Everywhere else (or if the Win32 API is unavailable) the lock file itself is
created atomically with ``O_CREAT | O_EXCL``.  A stale file whose PID is no
longer alive is removed and creation is retried; a file that was replaced by a
newer instance is never deleted.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import time

_STALE_GRACE_SEC = 0.2
_STALE_POLL_SEC = 0.01
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183


def pid_alive(pid: int) -> bool:
    """Return True when a process with this PID is currently alive.

    Zombies (exited children not yet reaped by their parent) still answer
    ``kill(pid, 0)`` on POSIX, but they are not alive and must not keep a
    single-instance lock or an external service stop waiting forever.
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        # Never probe with os.kill(pid, 0) on Windows: CPython may deliver a
        # console control event instead of only checking existence.
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            open_process.restype = wintypes.HANDLE
            get_exit_code = kernel32.GetExitCodeProcess
            get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            get_exit_code.restype = wintypes.BOOL
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = [wintypes.HANDLE]
            close_handle.restype = wintypes.BOOL

            # PROCESS_QUERY_LIMITED_INFORMATION (0x1000) also works for
            # elevated/protected processes we are not allowed to terminate.
            handle = open_process(0x1000, False, int(pid))
            if not handle:
                return bool(ctypes.get_last_error() == _ERROR_ACCESS_DENIED)
            try:
                code = wintypes.DWORD()
                if not get_exit_code(handle, ctypes.byref(code)):
                    return True
                return code.value == _STILL_ACTIVE
            finally:
                close_handle(handle)
        except Exception:
            # Conservative on Windows: never fall through to os.kill(pid, 0),
            # which may deliver a console control event instead of probing.
            return True
    return _posix_pid_alive(pid)


def _posix_pid_alive(pid: int) -> bool:
    """Portable POSIX probe; treats zombies and our own unreaped children as gone."""
    # If this is our own child, WNOHANG reaps a zombie and reports it gone.
    # For a live child it simply returns 0; for a non-child it raises.
    try:
        waited, _status = os.waitpid(pid, getattr(os, "WNOHANG", 0))
        if waited == pid:
            return False
    except (ChildProcessError, OSError):
        pass
    # A zombie whose parent is another process cannot be reaped by us; on
    # Linux /proc exposes its state. 'Z' = zombie, 'X'/'x' = dead.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        stat = ""
    if stat:
        try:
            state = stat.rsplit(")", 1)[1].split()[0]
        except (IndexError, ValueError):
            state = ""
        if state in ("Z", "X", "x"):
            return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _mutex_name(path: Path) -> str:
    normalized = os.path.normcase(os.path.abspath(str(path)))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]
    return f"Local\\BandoriChessConsole-{digest}"


class SingleInstanceLock:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.acquired = False
        self._mutex = None

    # ── Windows named mutex ────────────────────────────────────────────────
    def _acquire_mutex(self) -> bool | None:
        """True when acquired, False when held elsewhere, None if unavailable."""
        if os.name != "nt":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            create = kernel32.CreateMutexW
            create.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            create.restype = wintypes.HANDLE
            close = kernel32.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL

            handle = create(None, False, _mutex_name(self.path))
            if not handle:
                return None
            if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
                close(handle)
                return False
            self._mutex = handle
            return True
        except Exception:
            self._mutex = None
            return None

    def _release_mutex(self) -> None:
        handle, self._mutex = self._mutex, None
        if handle is None:
            return
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            close = kernel32.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL
            close(handle)
        except Exception:
            pass

    # ── PID file helpers ───────────────────────────────────────────────────
    def _read_pid(self) -> int:
        try:
            return int(self.path.read_text("utf-8").strip())
        except (OSError, ValueError):
            return 0

    def _read_pid_wait(self) -> int:
        """Read the PID, giving a just-created file a moment to be populated."""
        deadline = time.monotonic() + _STALE_GRACE_SEC
        while True:
            try:
                text = self.path.read_text("utf-8").strip()
                if text:
                    return int(text)
            except (OSError, ValueError):
                pass
            if time.monotonic() >= deadline:
                return 0
            time.sleep(_STALE_POLL_SEC)

    def _write_pid_file(self) -> None:
        """Best-effort diagnostics file; ownership on Windows is the mutex."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(str(os.getpid()), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    # ── Portable atomic file lock ──────────────────────────────────────────
    def _acquire_file(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        for _ in range(3):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                try:
                    st = self.path.stat()
                    signature = (st.st_ino, st.st_mtime_ns, st.st_size)
                except OSError:
                    continue  # file vanished; retry creation
                old = self._read_pid_wait()
                if old == os.getpid() or pid_alive(old):
                    return False
                # Only remove the stale file we actually inspected.  If another
                # process replaced it meanwhile, leave it alone and re-evaluate.
                try:
                    st2 = self.path.stat()
                    text = self.path.read_text("utf-8").strip()
                except OSError:
                    continue
                if (st2.st_ino, st2.st_mtime_ns, st2.st_size) != signature:
                    continue
                try:
                    current = int(text) if text else 0
                except ValueError:
                    current = 0
                if current and (current == os.getpid() or pid_alive(current)):
                    return False
                try:
                    self.path.unlink()
                except OSError:
                    return False
                continue
            except OSError:
                return False
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(str(os.getpid()))
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError:
                try:
                    self.path.unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            return True
        return False

    # ── Public API ─────────────────────────────────────────────────────────
    def acquire(self) -> bool:
        if self.acquired:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        via_mutex = self._acquire_mutex()
        if via_mutex is False:
            return False
        if via_mutex:
            self._write_pid_file()
            self.acquired = True
            return True
        if not self._acquire_file():
            return False
        self.acquired = True
        return True

    def release(self) -> None:
        if not self.acquired:
            return
        self.acquired = False
        # Remove our PID file while the mutex is still held so a new instance
        # cannot acquire and write its own PID in between.  A file that belongs
        # to someone else is never touched.
        try:
            if self.path.is_file() and self._read_pid() == os.getpid():
                self.path.unlink(missing_ok=True)
        except OSError:
            pass
        self._release_mutex()

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError("另一个 Bandori Chess 控制台实例正在运行")
        return self

    def __exit__(self, *_exc) -> None:
        self.release()

    def __del__(self):
        try:
            if getattr(self, "acquired", False):
                self.release()
        except Exception:
            pass
