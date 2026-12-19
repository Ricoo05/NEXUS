"""Opt-in Windows integration test. No provider binaries, API calls or real projects."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from nexus.council import AgentOutcome, Orchestrator
from nexus.isolation import (
    _require_unpacked_worker, _system_tool, appcontainer_profile, build_worker_env, find_foreign_appcontainer_aces,
    run_in_appcontainer, scoped_project_acl,
)
from nexus.model_catalog import load_catalog
from nexus.store import Store, StoreThreadStore


# Keep the listener and a grandchild alive past cancellation. A hard stop
# bounds the fixture even when running this test against a broken runner.
_WORKER = """
import os, socket, subprocess, sys, time
listener = socket.socket()
listener.bind(('127.0.0.1', 0))
listener.listen()
child = subprocess.Popen([sys.argv[1], '-NoProfile', '-NonInteractive', '-Command', 'Start-Sleep -Seconds 15'])
print(os.getpid(), child.pid, listener.getsockname()[1], flush=True)
time.sleep(20)
"""


def listening(pid, port):
    output = subprocess.check_output([_system_tool("netstat.exe"), "-ano", "-p", "tcp"], timeout=3)
    return any(len(fields) == 5 and fields[1] == f"127.0.0.1:{port}".encode()
               and fields[-1] == str(pid).encode() for fields in map(bytes.split, output.splitlines()))


def standalone_python(project):
    """Use an unpackaged interpreter. Never change ACLs on the installed Python."""
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}{sys.version_info.minor}"
    for source in (base / "python.exe", base / f"{version}.dll", *base.glob("vcruntime*.dll"),
                   base / "DLLs" / "_socket.pyd", base / "DLLs" / "select.pyd"):
        shutil.copyfile(source, project / source.name)
    (project / f"{version}._pth").write_text(f".\n{base / 'Lib'}\n{base / 'DLLs'}\n", encoding="utf-8")
    return str(project / "python.exe")


class PackageGuardTests(unittest.TestCase):
    def test_only_explicit_no_package_is_allowed(self):
        from unittest.mock import Mock

        kernel = Mock()
        kernel.GetPackageFullName.return_value = 15700
        _require_unpacked_worker(kernel, 1)
        for status in (0, 122):
            kernel.GetPackageFullName.return_value = status
            with self.assertRaises(PermissionError):
                _require_unpacked_worker(kernel, 1)


@unittest.skipUnless(os.name == "nt" and os.environ.get("NEXUS_TEST_WINDOWS_CLEANUP") == "1",
                     "requires Windows AppContainer-compatible Python and NEXUS_TEST_WINDOWS_CLEANUP=1")
class CancelBoundaryTests(unittest.TestCase):
    def test_concurrent_grants_cannot_change_access_mode(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as root, \
                appcontainer_profile("nexus.access") as (_, _, sid):
            project = Path(root)
            with scoped_project_acl(project, sid):
                with scoped_project_acl(project, sid):
                    with self.assertRaises(PermissionError):
                        with scoped_project_acl(project, sid, mode="write"):
                            self.fail("read grant was elevated")
                self.assertIn(sid, find_foreign_appcontainer_aces(project, []))
            self.assertNotIn(sid, find_foreign_appcontainer_aces(project, []))

    def test_straggler_cleanup(self):
        self._exercise("codex", "Audit the production design and compare approaches.", "straggler_cut")

    def test_hedge_cleanup(self):
        self._exercise("claude", "What is a mutex? One sentence.", "hedge_lost")

    def _exercise(self, slow, prompt, expected):
        import _winapi
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        project = Path(temp.name) / "project"
        project.mkdir()
        python = standalone_python(project)
        store = Store(Path(temp.name) / "test.db")
        ready = threading.Event()
        handles = []
        evidence = {}
        snapshots = []

        def alive():
            return [_winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT for handle in handles]

        def observe(line):
            parent, child, port = map(int, line.split())
            for pid in (parent, child):
                handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
                handles.append(handle)
            evidence.update(parent=parent, port=port, live=alive(), listening=listening(parent, port))
            ready.set()

        def release_handles():
            for handle in handles:
                try:
                    _winapi.WaitForSingleObject(handle, 21000)
                finally:
                    _winapi.CloseHandle(handle)

        self.addCleanup(release_handles)

        class ObservedStore(StoreThreadStore):
            def append_event(self, message_id, event):
                if event["event"] == "message_done" and ready.is_set():
                    # Capture before writing the event, with no cleanup grace or retries.
                    snapshots.append((alive(), listening(evidence["parent"], evidence["port"]),
                                      find_foreign_appcontainer_aces(project, [])))
                return super().append_event(message_id, event)

        class FixtureRunner:
            simulated = True

            def run(self, request, emit):
                if request.provider != slow or request.role == "synthesizer":
                    if not ready.wait(10):
                        return AgentOutcome(status="failed", text="worker did not start")
                    return AgentOutcome(status="ok", text="A complete fixture answer with identical content.")
                try:
                    with appcontainer_profile("nexus.cancel") as (name, sid, sid_str), scoped_project_acl(project, sid_str):
                        evidence["access"] = sid_str in find_foreign_appcontainer_aces(project, [])
                        result = run_in_appcontainer(
                            [python, "-I", "-B", "-c", _WORKER,
                             _system_tool(r"WindowsPowerShell\v1.0\powershell.exe")],
                            project, profile_name=name, ac_sid=sid, sid_str=sid_str,
                            env=build_worker_env(worker_home=project.parent / "test-home"),
                            allow_internet=False, on_line=observe, timeout_seconds=15,
                            cancel_event=request.cancel_event,
                        )
                        evidence["exit"] = result.exit_code
                        if result.exit_code != 130:
                            evidence["stderr"] = result.stderr[:250]
                except Exception as exc:
                    evidence["error"] = str(exc)
                    raise
                return AgentOutcome(status="failed", text="", error_code="cancelled")

        orch = Orchestrator(ObservedStore(store), live_runner=None, sim_runner=FixtureRunner(),
                            catalog=load_catalog(paths=[]), provider_order=lambda: ("claude", "antigravity", "codex"))
        self.addCleanup(orch._pool.shutdown)
        self.addCleanup(orch._runs.shutdown)
        orch.STRAGGLER_GRACE_MIN_S = 0.25
        orch.HEDGE_MIN_S = 0.25
        orch._stats["claude"] = {"runs": 5.0, "ok": 5.0, "avg_ms": 25.0}
        thread = orch.create_thread("demo")
        accepted = orch.post_message(thread["id"], {"simulate": True, "mode": "auto", "prompt": prompt})
        msg = orch.wait(accepted["message_id"], timeout=35)
        self.assertNotIn("error", evidence, evidence)
        self.assertEqual(evidence.get("live"), [True, True], evidence)
        self.assertTrue(evidence["listening"] and evidence["access"])
        self.assertEqual(evidence.get("exit"), 130, evidence)
        self.assertEqual(msg["agents"][slow]["error_code"], expected)
        self.assertEqual(snapshots, [([False, False], False, [])])
        self.assertEqual(orch.store.list_events(msg["id"])[-1]["event"], "message_done")
