"""Headless tests for the desktop console's single-instance lock."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from client import lock


class SingleInstanceLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "client.lock"

    @staticmethod
    def _stop_process(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass

    def _dead_pid(self) -> int:
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=30)
        return proc.pid

    def _live_process(self) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(self._stop_process, proc)
        deadline = time.monotonic() + 5
        while not lock.pid_alive(proc.pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        return proc

    # ── Public contract ────────────────────────────────────────────────────
    def test_sequential_acquire_release_contract(self):
        first = lock.SingleInstanceLock(self.path)
        second = lock.SingleInstanceLock(self.path)
        try:
            self.assertTrue(first.acquire())
            self.assertTrue(self.path.is_file())
            self.assertEqual(self.path.read_text("utf-8").strip(), str(os.getpid()))
            self.assertFalse(second.acquire())
            self.assertTrue(lock.pid_alive(os.getpid()))
            first.release()
            self.assertFalse(self.path.exists())
            self.assertTrue(second.acquire())
            second.release()
            self.assertFalse(self.path.exists())
        finally:
            first.release()
            second.release()

    def test_acquire_is_idempotent_within_one_instance(self):
        holder = lock.SingleInstanceLock(self.path)
        self.addCleanup(holder.release)
        self.assertTrue(holder.acquire())
        self.assertTrue(holder.acquire())
        self.assertFalse(lock.SingleInstanceLock(self.path).acquire())
        holder.release()
        holder.release()
        self.assertFalse(self.path.exists())

    def test_creates_missing_parent_directory(self):
        nested = Path(self._tmp.name) / "nested" / "runtime" / "client.lock"
        holder = lock.SingleInstanceLock(nested)
        try:
            self.assertTrue(holder.acquire())
            self.assertTrue(nested.is_file())
        finally:
            holder.release()
        self.assertFalse(nested.exists())

    # ── Concurrency ────────────────────────────────────────────────────────
    def _assert_single_winner(self) -> None:
        workers = 12
        barrier = threading.Barrier(workers)
        results: list[bool | None] = [None] * workers
        held: list[lock.SingleInstanceLock] = []

        def attempt(index: int) -> None:
            instance = lock.SingleInstanceLock(self.path)
            barrier.wait(timeout=15)
            ok = instance.acquire()
            results[index] = ok
            if ok:
                held.append(instance)

        threads = [
            threading.Thread(target=attempt, args=(i,), daemon=True)
            for i in range(workers)
        ]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=25)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(results.count(True), 1, results)
            self.assertEqual(len(held), 1)
        finally:
            for instance in held:
                instance.release()

    def test_concurrent_acquire_has_exactly_one_winner(self):
        self._assert_single_winner()
        self.assertFalse(self.path.exists())

    def test_concurrent_file_fallback_has_exactly_one_winner(self):
        with mock.patch.object(lock.SingleInstanceLock, "_acquire_mutex",
                               return_value=None):
            self._assert_single_winner()
        self.assertFalse(self.path.exists())

    # ── Stale / corrupt lock files ─────────────────────────────────────────
    def test_dead_pid_lock_file_is_taken_over(self):
        self.path.write_text(str(self._dead_pid()), encoding="utf-8")
        holder = lock.SingleInstanceLock(self.path)
        try:
            self.assertTrue(holder.acquire())
            self.assertEqual(self.path.read_text("utf-8").strip(), str(os.getpid()))
        finally:
            holder.release()
        self.assertFalse(self.path.exists())

    def test_corrupt_lock_file_is_replaced(self):
        self.path.write_text("not-a-pid\n", encoding="utf-8")
        holder = lock.SingleInstanceLock(self.path)
        try:
            self.assertTrue(holder.acquire())
            self.assertEqual(self.path.read_text("utf-8").strip(), str(os.getpid()))
        finally:
            holder.release()
        self.assertFalse(self.path.exists())

    def test_file_fallback_takes_over_dead_pid_and_corrupt_file(self):
        with mock.patch.object(lock.SingleInstanceLock, "_acquire_mutex",
                               return_value=None):
            for content in (str(self._dead_pid()), "garbage"):
                with self.subTest(content=content):
                    self.path.write_text(content, encoding="utf-8")
                    holder = lock.SingleInstanceLock(self.path)
                    try:
                        self.assertTrue(holder.acquire())
                        self.assertEqual(
                            self.path.read_text("utf-8").strip(), str(os.getpid())
                        )
                    finally:
                        holder.release()
                    self.assertFalse(self.path.exists())

    def test_live_file_fallback_owner_blocks_second_instance(self):
        with mock.patch.object(lock.SingleInstanceLock, "_acquire_mutex",
                               return_value=None):
            foreign = self._live_process()
            self.path.write_text(str(foreign.pid), encoding="utf-8")
            contender = lock.SingleInstanceLock(self.path)
            self.assertFalse(contender.acquire())
            self.assertEqual(self.path.read_text("utf-8").strip(), str(foreign.pid))
            self.assertFalse(contender.acquired)

    # ── Release must not steal another owner's file ────────────────────────
    def test_release_does_not_remove_foreign_lock(self):
        holder = lock.SingleInstanceLock(self.path)
        self.assertTrue(holder.acquire())
        foreign = self._live_process()
        self.path.write_text(str(foreign.pid), encoding="utf-8")
        try:
            holder.release()
            self.assertTrue(self.path.is_file())
            self.assertEqual(self.path.read_text("utf-8").strip(), str(foreign.pid))
            # Releasing an unacquired instance is a no-op.
            lock.SingleInstanceLock(self.path).release()
            self.assertTrue(self.path.is_file())
        finally:
            self.path.unlink(missing_ok=True)

    def test_file_fallback_release_does_not_remove_foreign_lock(self):
        with mock.patch.object(lock.SingleInstanceLock, "_acquire_mutex",
                               return_value=None):
            holder = lock.SingleInstanceLock(self.path)
            self.assertTrue(holder.acquire())
            foreign = self._live_process()
            self.path.write_text(str(foreign.pid), encoding="utf-8")
            try:
                holder.release()
                self.assertTrue(self.path.is_file())
                self.assertEqual(self.path.read_text("utf-8").strip(), str(foreign.pid))
            finally:
                self.path.unlink(missing_ok=True)

    # ── pid_alive helper ───────────────────────────────────────────────────
    def test_pid_alive_reports_live_and_dead_processes(self):
        live = self._live_process()
        try:
            self.assertTrue(lock.pid_alive(os.getpid()))
            self.assertTrue(lock.pid_alive(live.pid))
            self.assertFalse(lock.pid_alive(0))
            self.assertFalse(lock.pid_alive(-5))
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait(timeout=30)
            self.assertFalse(lock.pid_alive(dead.pid))
        finally:
            self._stop_process(live)

    def test_pid_alive_treats_unreaped_zombie_as_dead(self):
        if os.name == "nt":
            self.skipTest("POSIX zombie semantics")
        proc = subprocess.Popen([sys.executable, "-c", "pass"])

        def reap():
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            except ChildProcessError:
                pass  # pid_alive already reaped our direct child

        self.addCleanup(reap)
        stat_path = Path(f"/proc/{proc.pid}/stat")
        deadline = time.monotonic() + 10
        saw_zombie = False
        while time.monotonic() < deadline:
            try:
                stat = stat_path.read_text(encoding="ascii", errors="replace")
                state = stat.rsplit(")", 1)[1].split()[0]
            except (OSError, IndexError):
                state = ""
            if state == "Z":
                saw_zombie = True
                break
            time.sleep(0.01)
        if not saw_zombie:
            self.skipTest("cannot observe /proc zombie state on this platform")
        # Deliberately do not poll()/wait(): an unreaped zombie still answers
        # kill(pid, 0), which used to make external-service shutdown spin for
        # two seconds and then report failure on Linux.
        self.assertFalse(lock.pid_alive(proc.pid))

    def test_posix_zombie_state_is_not_alive(self):
        # Cross-platform unit check for the Linux /proc parser: a zombie must
        # be rejected without ever calling os.kill(pid, 0).
        stat = "4242 (python) Z 1 4242 4242 0 -1 4194304 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0"
        with mock.patch.object(lock.os, "waitpid", side_effect=ChildProcessError), \
                mock.patch.object(lock.Path, "read_text", return_value=stat), \
                mock.patch.object(lock.os, "kill") as probe:
            self.assertFalse(lock._posix_pid_alive(4242))
        probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
