"""Comprehensive automated tests for NEXUS coordinator, routing, failover, security, and v1 API."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
import urllib.error
import urllib.request

import uvicorn

from nexus.adapters import AntigravityAdapter, CodexAdapter, SimulatedAdapter
from nexus.api import create_app
from nexus.coordinator import Coordinator
from nexus.redaction import redact_text
from nexus.router import compute_backoff_seconds, select_provider
from nexus.store import Store
from nexus.worktrees import inspect_repository, validate_branch_name


class PlatformTests(unittest.TestCase):
    def test_secret_redaction_strips_keys_and_tokens(self) -> None:
        raw = "OPENAI_API_KEY=sk-1234567890abcdefghij GEMINI_API_KEY=AIzaSyA12345678901234567890 Bearer abcdefghijklmnopqrstuv"
        cleaned = redact_text(raw)
        self.assertNotIn("sk-1234567890abcdefghij", cleaned)
        self.assertNotIn("AIzaSyA12345678901234567890", cleaned)
        self.assertNotIn("abcdefghijklmnopqrstuv", cleaned)

    def test_adapter_command_construction_and_safety(self) -> None:
        agy = AntigravityAdapter(executable="agy.exe")
        cmd = agy.build_command("test prompt", Path("."), session_id="conv-1", timeout_seconds=45)
        self.assertIn("--no-server", cmd)
        self.assertIn("--sandbox", cmd)
        self.assertIn("--conversation", cmd)
        self.assertEqual(agy.login_command(), ["agy.exe", "login", "--no-browser"])
        codex = CodexAdapter(executable="codex.exe")
        self.assertEqual(codex.login_command(), ["codex.exe", "login", "--device-auth"])
        self.assertEqual(codex.collect_usage().quota, "unknown")

    def test_routing_modes_and_backoff(self) -> None:
        providers = [
            {"id": "codex", "state": "available", "paused": False, "observed_failures": 2},
            {"id": "antigravity", "state": "available", "paused": False, "observed_failures": 0},
        ]
        self.assertEqual(select_provider("Build FastAPI SQL schema", providers, mode="balanced").provider, "codex")
        self.assertEqual(select_provider("Build React dashboard UI", providers, mode="balanced").provider, "antigravity")
        self.assertEqual(select_provider("Anything", providers, mode="conservative").provider, "antigravity")
        self.assertEqual(select_provider("Anything", providers, mode="codex_only").provider, "codex")
        self.assertEqual(select_provider("Anything", providers, mode="antigravity_only").provider, "antigravity")
        self.assertEqual(compute_backoff_seconds(0, 15, 300), 15)
        self.assertEqual(compute_backoff_seconds(10, 15, 300), 300)

    def test_simulated_parallel_dag_execution_and_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "nexus.sqlite3"
            codex = SimulatedAdapter("codex", mode="success")
            agy = SimulatedAdapter("antigravity", mode="success")
            coord = Coordinator(db, simulated_adapters={"codex": codex, "antigravity": agy})
            coord.refresh_providers()
            tasks = coord.submit_master_prompt("proj-1", "Build auth portal")
            self.assertEqual(len(tasks), 3)

            # First step runs backend (codex) and frontend (antigravity) in parallel; review waits!
            step1 = coord.run_simulated_step()
            self.assertEqual({x["provider"] for x in step1}, {"codex", "antigravity"})
            self.assertEqual(len(step1), 2)

            # Second step unlocks review after both dependencies complete.
            step2 = coord.run_simulated_step()
            self.assertEqual(len(step2), 1)
            self.assertTrue(step2[0]["task_id"].endswith("review"))

            analytics = coord.analytics()
            self.assertEqual(analytics["total_tasks"], 3)
            self.assertEqual(analytics["by_status"]["done"], 3)

    def test_simulated_quota_exhaustion_failover_and_double_failure_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "nexus.sqlite3"
            codex = SimulatedAdapter("codex", mode="quota_exhausted")
            agy = SimulatedAdapter("antigravity", mode="success")
            coord = Coordinator(db, simulated_adapters={"codex": codex, "antigravity": agy})
            coord.refresh_providers()
            coord.store.add_task("t1", "codex", "Implement backend API", [], allowed_paths=["backend"])

            # Codex exhausts quota -> task fails over automatically to Antigravity.
            step1 = coord.run_simulated_step()
            self.assertEqual(step1[0]["status"], "requeued_failover")
            self.assertEqual(step1[0]["provider"], "antigravity")
            self.assertEqual(coord.store.get_task("t1")["failover_count"], 1)

            # Antigravity completes the failed-over task.
            step2 = coord.run_simulated_step()
            self.assertEqual(step2[0]["status"], "done")
            self.assertEqual(step2[0]["provider"], "antigravity")

        # Both exhausted -> pauses safely as blocked.
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "nexus2.sqlite3"
            codex = SimulatedAdapter("codex", mode="quota_exhausted")
            agy = SimulatedAdapter("antigravity", mode="quota_exhausted")
            coord = Coordinator(db, simulated_adapters={"codex": codex, "antigravity": agy})
            coord.refresh_providers()
            coord.store.add_task("t2", "codex", "Task with no healthy peer", [], allowed_paths=["src"])
            step = coord.run_simulated_step()
            self.assertEqual(step[0]["status"], "blocked")

    def test_leases_prevent_duplicates_and_recover_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "nexus.sqlite3")
            store.add_task("t1", "codex", "Do work", [], allowed_paths=["src"])
            self.assertTrue(store.acquire_lease("t1", "codex", "lease-1", "2020-01-01T00:00:00Z"))
            self.assertFalse(store.acquire_lease("t1", "codex", "lease-2", "2099-01-01T00:00:00Z"))
            recovered = store.recover_expired_leases("2026-01-01T00:00:00Z")
            self.assertEqual(recovered, ["t1"])
            self.assertEqual(store.get_task("t1")["retries"], 1)
            self.assertEqual(store.get_task("t1")["status"], "planned")

    def test_branch_validation_and_readonly_git_inspect(self) -> None:
        with self.assertRaises(ValueError):
            validate_branch_name("main")
        with self.assertRaises(ValueError):
            validate_branch_name("nexus/codex/main")
        self.assertEqual(validate_branch_name("nexus/codex/task-001"), "nexus/codex/task-001")
        snap = inspect_repository(Path(__file__).resolve().parents[1])
        self.assertTrue(snap["available"])
        self.assertTrue(snap["read_only"])

    def test_live_v1_api_controls_approvals_and_fail_closed_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "nexus.sqlite3", require_auth=False)
            config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            while not server.started:
                pass
            port = server.servers[0].sockets[0].getsockname()[1]
            base = f"http://127.0.0.1:{port}"

            def req(method: str, path: str, body: dict | None = None):
                data = json.dumps(body).encode("utf-8") if body is not None else None
                headers = {"Content-Type": "application/json"} if data is not None else {}
                r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                with urllib.request.urlopen(r, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            try:
                # 1. Fail-closed dispatch gate!
                code, status = req("GET", "/api/v1/status")
                self.assertEqual(code, 200)
                self.assertFalse(status["dispatch_ready"])
                self.assertEqual(status["dispatch_reason"], "isolation_unavailable")
                self.assertFalse(status["paid_api_fallback"])

                # 2. Paid API fallback blocked with 403 and approval created!
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    req("PUT", "/api/v1/settings", {"paid_api_fallback": True})
                self.assertEqual(ctx.exception.code, 403)
                _, approvals = req("GET", "/api/v1/approvals")
                self.assertEqual(len(approvals["approvals"]), 1)

                # 3. Master prompt decomposition persists 3 tasks + events.
                _, plan = req("POST", "/api/v1/plans/submit", {"project_id": "demo", "prompt": "Add analytics page"})
                self.assertEqual(len(plan["tasks"]), 3)
                _, evs = req("GET", "/api/v1/events")
                self.assertGreaterEqual(len(evs["events"]), 3)

                # 4. Provider pause / resume + emergency stop.
                _, paused = req("POST", "/api/v1/providers/codex/pause")
                self.assertTrue(paused["paused"])
                _, resumed = req("POST", "/api/v1/providers/codex/resume")
                self.assertFalse(resumed["paused"])
                _, estop = req("POST", "/api/v1/control/emergency-stop")
                self.assertEqual(estop["dispatch_reason"], "emergency_stop_active")

                # 5. Memory search redacts secrets.
                req("POST", "/api/v1/memory", {"project_id": "demo", "category": "decision", "title": "Auth note", "content": "Never store sk-1234567890abcdefghij"})
                _, mem = req("GET", "/api/v1/memory?q=Auth")
                self.assertNotIn("sk-1234567890abcdefghij", mem["items"][0]["content"])

                # 6. Reviews and analytics.
                _, rev = req("POST", "/api/v1/reviews", {
                    "task_id": plan["tasks"][0]["id"],
                    "reviewing_provider": "antigravity",
                    "severity": "medium",
                    "location": "nexus/api.py:1",
                    "evidence": "Sample evidence",
                    "remediation": "Add pagination",
                })
                _, dec = req("POST", f"/api/v1/reviews/{rev['id']}/decide", {"status": "accepted"})
                self.assertEqual(dec["status"], "accepted")
                _, analytics = req("GET", "/api/v1/analytics")
                self.assertEqual(analytics["total_tasks"], 3)
                self.assertEqual(analytics["providers"][0]["quota"], "unknown")
            finally:
                server.should_exit = True
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
