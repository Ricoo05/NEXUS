"""Wave 3 tests: Coordinator wiring (dispatch guard, stream ingestion, scope verification, plan import, ledger export)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import urllib.request

import uvicorn

from nexus.api import create_app
from nexus.coordinator import Coordinator


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
    )


class Wave3CoordinatorTests(unittest.TestCase):
    def test_guard_dispatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "nexus.sqlite3")
            with self.assertRaisesRegex(PermissionError, "isolation_unavailable"):
                coord.guard_dispatch("nexus/codex/t1", isolation_boundary_ok=False)
            with self.assertRaisesRegex(PermissionError, "auth_unverified"):
                coord.guard_dispatch("nexus/codex/t1", isolation_boundary_ok=True)
            with self.assertRaises(ValueError):
                coord.guard_dispatch("main", isolation_boundary_ok=True)

            coord.store.update_settings({"emergency_stop": True})
            with self.assertRaisesRegex(PermissionError, "emergency_stop_active"):
                coord.guard_dispatch("nexus/codex/t1", isolation_boundary_ok=True)

    def test_ingest_provider_stream_redacts_drops_reasoning_and_fails_over(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "nexus.sqlite3")
            coord.store.update_provider("codex", state="available", installed=True, authentication="signed_in")
            coord.store.update_provider("antigravity", state="available", installed=True, authentication="signed_in")
            coord.store.add_task("t-stream", "codex", "Build endpoint", [], project_id="p1", allowed_paths=["api/"])

            raw = "\n".join([
                json.dumps({"type": "thread.started", "thread_id": "thr-1"}),
                json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hidden thought"}}),
                json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "echo sk-1234567890abcdefghij"}}),
                json.dumps({"type": "turn.failed", "message": "quota exhausted for subscription", "reset_at": "2026-12-20T00:00:00Z"}),
            ])
            res = coord.ingest_provider_stream("codex", raw, project_id="p1", task_id="t-stream")
            self.assertEqual(len(res["events"]), 3)  # reasoning item dropped
            joined = json.dumps(res["events"])
            self.assertNotIn("hidden thought", joined)
            self.assertNotIn("sk-1234567890abcdefghij", joined)
            self.assertEqual(len(res["outages"]), 1)
            self.assertEqual(coord.store.get_provider("codex")["state"], "quota_exhausted")
            self.assertEqual(coord.store.get_provider("codex")["confidence"], "cli_observed")
            self.assertEqual(coord.store.get_provider("codex")["source"], "stream_event")
            self.assertEqual(coord.store.get_task("t-stream")["provider"], "antigravity")

    def test_finalize_worktree_task_blocks_out_of_scope_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _git(repo, "init")
            (repo / "allowed.txt").write_text("base\n", encoding="utf-8")
            (repo / "other.txt").write_text("base\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "init")

            coord = Coordinator(root / "nexus.sqlite3")
            coord.store.add_task("t-scope", "antigravity", "Update allowed file", [], project_id="p1", allowed_paths=["allowed.txt"])

            (repo / "allowed.txt").write_text("updated\n", encoding="utf-8")
            ok_res = coord.finalize_worktree_task(
                task_id="t-scope",
                lease_id="lease-1",
                worktree=repo,
                status="completed",
                summary="Updated allowed.txt",
                verification=[{"check": "unit", "result": "pass"}],
            )
            self.assertTrue(ok_res["scope"]["ok"])
            self.assertEqual(ok_res["completion"]["schema_version"], 1)
            self.assertEqual(ok_res["completion"]["status"], "completed")

            (repo / "other.txt").write_text("unauthorized\n", encoding="utf-8")
            bad_res = coord.finalize_worktree_task(
                task_id="t-scope",
                lease_id="lease-1",
                worktree=repo,
                status="completed",
                summary="Touched extra file",
                verification=[{"check": "unit", "result": "pass"}],
            )
            self.assertFalse(bad_res["scope"]["ok"])
            self.assertIn("other.txt", bad_res["scope"]["out_of_scope"])
            self.assertEqual(bad_res["completion"]["status"], "blocked")

    def test_import_plan_and_export_ledger_http(self) -> None:
        sample_path = Path(__file__).resolve().parents[1] / "samples" / "demo-plan.json"
        plan = json.loads(sample_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "nexus.sqlite3", require_auth=False)
            config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                import time
                deadline = time.time() + 10
                while not server.started and time.time() < deadline:
                    time.sleep(0.05)
                port = server.servers[0].sockets[0].getsockname()[1]
                base = f"http://127.0.0.1:{port}"

                req = urllib.request.Request(
                    f"{base}/api/v1/plans/import",
                    data=json.dumps(plan).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    imported = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(imported["tasks"]), 3)
                self.assertFalse(imported["dispatch_ready"])

                with urllib.request.urlopen(f"{base}/api/v1/ledger/export", timeout=5) as resp:
                    snap = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(snap["schema_version"], 1)
                self.assertFalse(snap["paid_api_fallback"])
                self.assertEqual(len(snap["tasks"]), 3)
                self.assertEqual(len(snap["providers"]), 3)
                self.assertEqual(snap["providers"][0]["quota"], "unknown")
            finally:
                server.should_exit = True
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
