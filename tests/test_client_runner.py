"""Headless tests for the client's Tk-thread callback runner."""
from __future__ import annotations

import threading
import time
import unittest

from client.runner import AsyncRunner


class FakeRoot:
    def __init__(self):
        self.pending = []
        self.reported = []
        self.closed = False

    def after(self, ms, fn):
        if self.closed:
            raise RuntimeError("root destroyed")
        self.pending.append(fn)
        return len(self.pending)

    def flush(self):
        # Mimic the Tk event loop: callbacks scheduled *during* this batch run
        # on a later turn, not re-entrantly inside the same flush.
        batch, self.pending = self.pending, []
        for fn in batch:
            fn()

    def report_callback_exception(self, exc_type, exc, tb):
        self.reported.append(exc)


def pump_until(root, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.flush()
        if predicate():
            return True
        time.sleep(0.005)
    root.flush()
    return predicate()


class RunnerTests(unittest.TestCase):
    def test_tasks_run_concurrently_and_both_callbacks_fire(self):
        root = FakeRoot()
        runner = AsyncRunner(root, pump_ms=10)
        first_started = threading.Event()
        release_first = threading.Event()
        first_done = []
        second_done = []

        def first():
            first_started.set()
            release_first.wait(2)
            return "first"

        self.assertTrue(runner.run(first, on_done=first_done.append))
        self.assertTrue(pump_until(root, first_started.is_set))
        self.assertTrue(runner.run(lambda: "second", on_done=second_done.append))
        self.assertTrue(pump_until(root, lambda: second_done == ["second"]))
        self.assertEqual(first_done, [])  # the long task never blocked the short one
        self.assertTrue(runner.busy)
        release_first.set()
        self.assertTrue(pump_until(root, lambda: first_done == ["first"]))
        self.assertFalse(runner.busy)
        runner.close()

    def test_coalesce_drops_duplicate_keyed_tasks(self):
        root = FakeRoot()
        runner = AsyncRunner(root, pump_ms=10)
        gate = threading.Event()
        calls = []
        done = []

        def slow():
            calls.append(1)
            gate.wait(2)
            return "done"

        self.assertTrue(runner.run(slow, on_done=done.append, key="probe", coalesce=True))
        self.assertFalse(runner.run(slow, on_done=done.append, key="probe", coalesce=True))
        self.assertTrue(runner.is_running("probe"))
        gate.set()
        self.assertTrue(pump_until(root, lambda: done == ["done"]))
        self.assertFalse(runner.is_running("probe"))
        self.assertEqual(calls, [1])
        # A new task on the same key is accepted after completion.
        self.assertTrue(runner.run(lambda: 2, on_done=done.append, key="probe", coalesce=True))
        self.assertTrue(pump_until(root, lambda: 2 in done))
        runner.close()

    def test_error_goes_to_on_error_or_reports_on_ui_thread(self):
        root = FakeRoot()
        runner = AsyncRunner(root, pump_ms=10)
        errors = []
        runner.run(lambda: 1 / 0, on_done=lambda _x: None, on_error=errors.append)
        self.assertTrue(pump_until(root, lambda: len(errors) == 1))
        self.assertIsInstance(errors[0], ZeroDivisionError)
        runner.run(lambda: 1 / 0)  # no handler -> report_callback_exception
        self.assertTrue(pump_until(root, lambda: len(root.reported) == 1))
        self.assertIsInstance(root.reported[0], ZeroDivisionError)
        runner.close()

    def test_worker_never_calls_tk_after_close(self):
        root = FakeRoot()
        runner = AsyncRunner(root, pump_ms=10)
        gate = threading.Event()
        done = []
        runner.run(lambda: gate.wait(2), on_done=done.append)
        runner.close()
        gate.set()
        time.sleep(0.05)
        root.flush()
        self.assertEqual(done, [])
        self.assertFalse(runner.run(lambda: 1))
        self.assertFalse(runner.busy)

    def test_callback_exception_does_not_stall_queue(self):
        root = FakeRoot()
        runner = AsyncRunner(root, pump_ms=10)
        seen = []

        def boom(_value):
            raise RuntimeError("ui callback failed")

        runner.run(lambda: 1, on_done=boom)
        runner.run(lambda: 2, on_done=seen.append)
        self.assertTrue(pump_until(root, lambda: seen == [2]))
        self.assertEqual(len(root.reported), 1)
        self.assertIsInstance(root.reported[0], RuntimeError)
        runner.close()


if __name__ == "__main__":
    unittest.main()
