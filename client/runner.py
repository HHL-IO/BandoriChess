"""Thread-offload runner for the desktop console.

Workers never touch Tk directly.  Each worker appends its completion to a queue
and the Tk main thread drains it from a lightweight ``root.after`` pump.  That
keeps callbacks on the UI thread, makes a destroyed window harmless, and means
one slow task (a service start, a settings save) can no longer silently swallow
every other click.  The module intentionally has no tkinter import so the task
scheduling rules can be unit-tested headlessly.
"""
from __future__ import annotations

from collections import deque
import sys
import threading
import traceback
from typing import Any, Callable


class AsyncRunner:
    """Run blocking work on daemon threads and deliver callbacks on the Tk thread."""

    def __init__(self, root: Any, *, pump_ms: int = 40):
        self.root = root
        self._pump_ms = max(10, int(pump_ms))
        self._pending = 0
        self._lanes: dict[str, int] = {}
        self._completions: deque[tuple[str | None, str, Any, Callable | None, Callable | None]] = deque()
        self._closed = False
        self._pump_scheduled = False
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def is_running(self, key: str) -> bool:
        """True while a task registered under ``key`` has not completed yet."""
        return self._lanes.get(key, 0) > 0

    def run(
        self,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        *,
        key: str | None = None,
        coalesce: bool = False,
    ) -> bool:
        """Start ``fn`` on a worker thread.

        Returns False only when the runner is closed or a ``coalesce=True`` task
        with the same ``key`` is already in flight.  Unrelated tasks always run
        concurrently, so a long service start never blocks a Stop or Save.
        """
        if self._closed:
            return False
        if key is not None:
            if coalesce and self._lanes.get(key, 0) > 0:
                return False
            self._lanes[key] = self._lanes.get(key, 0) + 1
        self._pending += 1
        self._schedule_pump()

        def worker() -> None:
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001 - delivered to the UI callback
                self._complete(key, "error", exc, on_done, on_error)
            else:
                self._complete(key, "ok", result, on_done, on_error)

        try:
            threading.Thread(target=worker, daemon=True, name="bandori-client-task").start()
        except Exception as exc:  # pragma: no cover - thread exhaustion is exotic
            self._complete(key, "error", exc, on_done, on_error)
        return True

    def _complete(
        self,
        key: str | None,
        kind: str,
        payload: Any,
        on_done: Callable | None,
        on_error: Callable | None,
    ) -> None:
        # Called from worker threads; only touches the locked queue.
        with self._lock:
            self._completions.append((key, kind, payload, on_done, on_error))

    def _schedule_pump(self) -> None:
        if self._closed or self._pump_scheduled:
            return
        self._pump_scheduled = True
        try:
            self.root.after(self._pump_ms, self._pump)
        except Exception:
            self._pump_scheduled = False
            self._closed = True

    def _report(self, exc: BaseException) -> None:
        reporter = getattr(self.root, "report_callback_exception", None)
        if callable(reporter):
            try:
                reporter(type(exc), exc, exc.__traceback__)
                return
            except Exception:
                pass
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)

    def _pump(self) -> None:
        self._pump_scheduled = False
        if self._closed:
            return
        try:
            with self._lock:
                items = []
                while self._completions:
                    items.append(self._completions.popleft())
            for key, kind, payload, on_done, on_error in items:
                self._pending = max(0, self._pending - 1)
                if key is not None:
                    remaining = self._lanes.get(key, 0) - 1
                    if remaining > 0:
                        self._lanes[key] = remaining
                    else:
                        self._lanes.pop(key, None)
                callback = on_done if kind == "ok" else on_error
                try:
                    if callback is not None:
                        callback(payload)
                    elif kind == "error":
                        self._report(payload)
                except Exception as exc:  # noqa: BLE001 - keep draining the queue
                    self._report(exc)
            if self._pending > 0 and not self._closed:
                self._schedule_pump()
        except Exception as exc:  # pragma: no cover - defensive: never kill the pump
            self._report(exc)
            if self._pending > 0 and not self._closed:
                self._schedule_pump()

    def close(self) -> None:
        """Stop delivering callbacks (the window is going away)."""
        self._closed = True
        self._pump_scheduled = False
        self._pending = 0
        self._lanes.clear()
        with self._lock:
            self._completions.clear()
