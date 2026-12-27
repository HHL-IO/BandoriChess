"""Headless tests for service lifecycle: port changes, cancellation, restart."""
from __future__ import annotations

from pathlib import Path
import threading
import time
import unittest
from unittest import mock

from client import service
from client.config import ClientConfig


class FakeStdout:
    def __init__(self):
        self.closed = False

    def readline(self):
        return ""

    def close(self):
        self.closed = True


class FakeProc:
    def __init__(self, pid, port, world):
        self.pid = pid
        self.port = port
        self.world = world
        self.returncode = None
        self.stdout = FakeStdout()
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self._die(0)

    def kill(self):
        self.killed = True
        self._die(1)

    def _die(self, code):
        self.returncode = code
        self.world.servers.pop(self.pid, None)

    def wait(self, timeout=None):
        return self.returncode if self.returncode is not None else 0


class FakeApi:
    def __init__(self, world, host, port):
        self.world = world
        self.host = host
        self.port = int(port)

    @property
    def base_url(self):
        return f"http://{self.host}:{self.port}"

    def health(self):
        return self.world.health(self.port)


class FakeWorld:
    """A tiny in-memory stand-in for spawned services and their ports."""

    def __init__(self, fail_ports=()):
        self.servers = {}
        self.next_pid = 4100
        self.fail_ports = set(fail_ports or ())
        self.commands = []

    def health(self, port):
        if port in self.fail_ports:
            return None
        for pid, info in self.servers.items():
            if info["port"] == port and info["alive"]:
                return {"ok": True, "app": "bandori-chess-web", "pid": pid,
                        "engine": "Mock", "has_stockfish": False}
        return None

    def factory(self, host, port):
        return FakeApi(self, host, port)

    def popen(self, cmd, **kwargs):
        self.commands.append(cmd)
        port = int(cmd[cmd.index("--port") + 1])
        pid = self.next_pid
        self.next_pid += 1
        proc = FakeProc(pid, port, self)
        self.servers[pid] = {"port": port, "alive": True, "proc": proc}
        return proc


class ServiceLifecycleTests(unittest.TestCase):
    def make(self, world, **cfg):
        port = cfg.pop("port", 19001)
        config = ClientConfig(port=port, auto_open_browser=False, **cfg)
        return service.ManagedService(
            Path("D:/tmp/BandoriChess"), config,
            api_factory=world.factory, ready_timeout=1.0,
            poll_interval=0.01, sleep=lambda _seconds: None,
        )

    def test_changing_port_while_running_keeps_old_process_until_restart(self):
        world = FakeWorld()
        svc = self.make(world)
        with mock.patch.object(service.subprocess, "Popen", side_effect=world.popen), \
                mock.patch.object(service, "signal_graceful_stop",
                                  side_effect=lambda p: p.terminate()):
            health = svc.start()
            self.assertEqual(health["pid"], 4100)
            self.assertEqual(svc.status, service.RUNNING)
            self.assertTrue(svc.owned)
            self.assertEqual(svc.api.port, 19001)
            first = svc.process
            self.assertIsNotNone(first)

            svc.reconfigure(ClientConfig(port=19002, auto_open_browser=False))
            # Still tracking the running service on its original port.
            self.assertEqual(svc.api.port, 19001)
            self.assertTrue(svc.needs_restart)
            self.assertEqual(svc.status, service.RUNNING)
            self.assertEqual(svc.probe()["pid"], 4100)

            self.assertTrue(svc.stop())
            self.assertTrue(first.terminated)
            self.assertEqual(svc.status, service.STOPPED)
            self.assertEqual(svc.api.port, 19002)
            self.assertFalse(svc.needs_restart)

            health = svc.start()
            self.assertEqual(health["pid"], 4101)
            self.assertEqual(svc.api.port, 19002)
            self.assertEqual(svc.status, service.RUNNING)
            self.assertTrue(svc.owned)
            cmd = world.commands[-1]
            self.assertEqual(cmd[cmd.index("--port") + 1], "19002")
        self.assertEqual(svc.status, service.RUNNING)

    def test_stop_cancels_a_start_still_waiting_for_health(self):
        world = FakeWorld(fail_ports={19003})
        svc = self.make(world, port=19003)
        svc.ready_timeout = 5.0
        result = {}

        def run_start():
            try:
                result["health"] = svc.start()
            except Exception as exc:  # noqa: BLE001 - asserted below
                result["error"] = exc

        with mock.patch.object(service.subprocess, "Popen", side_effect=world.popen), \
                mock.patch.object(service, "signal_graceful_stop",
                                  side_effect=lambda p: p.terminate()):
            thread = threading.Thread(target=run_start, daemon=True)
            thread.start()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and svc.process is None:
                time.sleep(0.005)
            self.assertIsNotNone(svc.process)
            self.assertEqual(svc.status, service.STARTING)
            self.assertTrue(svc.stop())
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            self.assertIsInstance(result.get("error"), service.ServiceCancelled)
            self.assertEqual(svc.status, service.STOPPED)
            self.assertFalse(svc.owned)
            self.assertIsNone(svc.process)
            self.assertEqual(len(world.commands), 1)

    def test_reconfigure_while_stopped_switches_immediately(self):
        world = FakeWorld()
        svc = self.make(world, port=19010)
        self.assertEqual(svc.api.port, 19010)
        svc.reconfigure(ClientConfig(port=19011, auto_open_browser=False))
        self.assertEqual(svc.api.port, 19011)
        self.assertFalse(svc.needs_restart)

    def test_restart_external_service_replaces_it_when_confirmed(self):
        world = FakeWorld()
        world.servers[1234] = {"port": 19020, "alive": True, "proc": None}
        cfg = ClientConfig(port=19020, auto_open_browser=False, stop_external_on_close=False)
        svc = service.ManagedService(
            Path("D:/tmp/BandoriChess"), cfg,
            api_factory=world.factory, ready_timeout=1.0,
            poll_interval=0.01, sleep=lambda _seconds: None,
        )
        with mock.patch.object(service.subprocess, "Popen", side_effect=world.popen), \
                mock.patch.object(service, "signal_graceful_stop",
                                  side_effect=lambda p: p.terminate()), \
                mock.patch.object(
                    service, "stop_external_pid",
                    side_effect=lambda pid: world.servers.pop(pid, None) is not None,
                ) as kill:
            health = svc.start()
            self.assertEqual(health["pid"], 1234)
            self.assertEqual(svc.status, service.EXTERNAL)
            self.assertFalse(svc.owned)
            self.assertEqual(kill.call_count, 0)
            health = svc.restart(include_external=True)
            kill.assert_called_once_with(1234)
            self.assertEqual(health["pid"], 4100)
            self.assertEqual(svc.status, service.RUNNING)
            self.assertTrue(svc.owned)

    def test_stop_external_pid_stops_a_real_child_process(self):
        import subprocess
        import sys

        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])

        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

        self.addCleanup(cleanup)
        self.assertTrue(service.stop_external_pid(proc.pid))
        self.assertIsNotNone(proc.poll())
        self.assertFalse(service.pid_alive(proc.pid))


if __name__ == "__main__":
    unittest.main()
