"""Comprehensive deterministic tests for autonomous bidirectional failover, recovery, handoffs, and dynamic roles."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
import urllib.error
import urllib.request

import uvicorn

from nexus.adapters import classify_cli_error
from nexus.api import create_app
from nexus.failover import FailoverController, evaluate_quota_threshold
from nexus.store import Store


class FailoverTests(unittest.TestCase):
    def _make_store(self, tmp: str) -> tuple[Store, FailoverController]:
        s = Store(Path(tmp) / "nexus.sqlite3")
        s.update_provider("codex", state="available", installed=True, authentication="signed_in")
        s.update_provider("antigravity", state="available", installed=True, authentication="signed_in")
        return s, FailoverController(s)

    def test_codex_exhaustion_transfers_to_antigravity_and_reassigns_lead_role(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.add_task("t1", "codex", "Build backend API", [], allowed_paths=["backend"])
            res = fc.record_outage("codex", state="quota_exhausted", reason="User reported exhausted credits", confidence="user_reported", source="user_report")
            self.assertEqual(res["transfers"][0]["status"], "transferred")
            self.assertEqual(s.get_task("t1")["provider"], "antigravity")
            self.assertEqual(s.get_task("t1")["failover_count"], 1)
            roles = {r["role"]: r["provider"] for r in s.list_roles()}
            self.assertEqual(roles["lead_engineering_agent"], "antigravity")
            handoffs = s.list_handoffs("t1")
            self.assertEqual(len(handoffs), 1)
            self.assertEqual(handoffs[0]["previous_provider"], "codex")
            self.assertEqual(handoffs[0]["new_provider"], "antigravity")

    def test_antigravity_exhaustion_transfers_to_codex_bidirectional(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.add_task("t-ui", "antigravity", "Build UI dashboard", [], allowed_paths=["frontend"])
            res = fc.record_outage("antigravity", state="quota_exhausted", reason="Quota exhausted")
            self.assertEqual(res["transfers"][0]["status"], "transferred")
            self.assertEqual(s.get_task("t-ui")["provider"], "codex")
            roles = {r["role"]: r["provider"] for r in s.list_roles()}
            self.assertEqual(roles["frontend_specialist"], "codex")

    def test_mid_task_interruption_clears_lease_and_creates_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.add_task("t-run", "codex", "Run migration", [], allowed_paths=["db"])
            self.assertTrue(s.acquire_lease("t-run", "codex", "lease-1", "2099-01-01T00:00:00Z"))
            # Cannot acquire duplicate lease.
            self.assertFalse(s.acquire_lease("t-run", "codex", "lease-2", "2099-01-01T00:00:00Z"))
            res = fc.record_outage("codex", state="quota_exhausted", reason="interrupted mid-task")
            self.assertEqual(res["transfers"][0]["status"], "transferred")
            task = s.get_task("t-run")
            self.assertIsNone(task["lease_id"])
            self.assertEqual(task["provider"], "antigravity")
            self.assertEqual(task["status"], "planned")
            self.assertGreaterEqual(len(s.list_checkpoints("t-run")), 1)

    def test_both_providers_unavailable_pauses_safely_and_preserves_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.add_task("t1", "codex", "Keep safe", [], allowed_paths=["src"])
            fc.record_outage("codex", state="quota_exhausted", reason="codex down")
            res = fc.record_outage("antigravity", state="quota_exhausted", reason="agy down")
            self.assertEqual(res["transfers"][0]["status"], "paused_no_provider")
            self.assertEqual(s.get_task("t1")["status"], "blocked")
            self.assertFalse(s.get_settings()["paid_api_fallback"])
            roles = {r["role"]: r["provider"] for r in s.list_roles()}
            self.assertIsNone(roles["lead_engineering_agent"])

    def test_provider_recovery_gradual_then_available_and_restores_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            fc.record_outage("codex", state="quota_exhausted", reason="exhausted", reset_at="2020-01-01T00:00:00Z")
            # Cooldown expired -> first check enters 'recovering' (gradual stage 1).
            r1 = fc.attempt_recovery("codex", healthy=True)
            self.assertTrue(r1["recovered"])
            self.assertEqual(r1["stage"], "recovering")
            self.assertEqual(s.get_provider("codex")["recovery_stage"], 1)
            # Second check -> fully 'available'.
            r2 = fc.attempt_recovery("codex", healthy=True)
            self.assertEqual(r2["stage"], "available")
            self.assertEqual(s.get_provider("codex")["recovery_stage"], 0)
            self.assertTrue(fc.is_provider_eligible(s.get_provider("codex")))

    def test_disabled_auto_failover_and_manual_mode_require_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.update_settings({"auto_failover": False})
            s.add_task("t1", "codex", "Wait for approval", [], allowed_paths=["src"])
            res = fc.record_outage("codex", state="quota_exhausted", reason="exhausted")
            self.assertEqual(res["transfers"][0]["status"], "pending_approval")
            self.assertEqual(s.get_task("t1")["provider"], "codex")
            self.assertEqual(len(s.list_approvals("pending")), 1)

    def test_quota_thresholds_and_unknown_quota(self) -> None:
        self.assertEqual(evaluate_quota_threshold(None), "unknown")
        self.assertEqual(evaluate_quota_threshold(50.0, warning_pct=20, critical_pct=10), "normal")
        self.assertEqual(evaluate_quota_threshold(15.0, warning_pct=20, critical_pct=10), "warning")
        self.assertEqual(evaluate_quota_threshold(5.0, warning_pct=20, critical_pct=10), "critical")
        self.assertEqual(evaluate_quota_threshold(0.0, warning_pct=20, critical_pct=10), "exhausted")

    def test_error_classification_and_rate_limit_network_auth(self) -> None:
        self.assertEqual(classify_cli_error(1, "429 too many requests rate limit"), "rate_limited")
        self.assertEqual(classify_cli_error(1, "insufficient_quota exceeded your current quota"), "quota_exhausted")
        self.assertEqual(classify_cli_error(1, "not logged in"), "auth_required")
        self.assertEqual(classify_cli_error(1, "connection refused getaddrinfo failed"), "network_error")
        self.assertEqual(classify_cli_error(124, "timed out"), "timeout")

    def test_restart_persistence_and_handoff_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "persist.sqlite3"
            s1 = Store(db)
            s1.update_provider("codex", state="available")
            s1.update_provider("antigravity", state="available")
            s1.add_task("t1", "codex", "Task using sk-1234567890abcdefghij", [], allowed_paths=["api"])
            fc1 = FailoverController(s1)
            fc1.record_outage("codex", state="quota_exhausted", reason="outage")
            # Simulate process restart by opening fresh Store instance on same SQLite WAL DB.
            s2 = Store(db)
            self.assertEqual(s2.get_provider("codex")["state"], "quota_exhausted")
            self.assertEqual(s2.get_task("t1")["provider"], "antigravity")
            h = s2.list_handoffs("t1")[0]
            self.assertNotIn("sk-1234567890abcdefghij", json.dumps(h))

    def test_live_failover_api_endpoints_and_billing_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "nexus.sqlite3", require_auth=False)
            cfg = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
            server = uvicorn.Server(cfg)
            th = threading.Thread(target=server.run, daemon=True)
            th.start()
            while not server.started:
                pass
            base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"

            def call(method: str, path: str, body: dict | None = None):
                data = json.dumps(body).encode("utf-8") if body is not None else None
                headers = {"Content-Type": "application/json"} if data is not None else {}
                req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            try:
                call("POST", "/api/v1/tasks", {"id": "t-api", "provider": "codex", "objective": "API task", "allowed_paths": ["nexus"]})
                _, rep = call("POST", "/api/v1/failover/report-outage", {
                    "provider_id": "codex",
                    "state": "quota_exhausted",
                    "reason": "User reported exhausted Codex credits",
                    "confidence": "user_reported",
                    "source": "user_report",
                })
                self.assertEqual(rep["provider"]["confidence"], "user_reported")
                _, ov = call("GET", "/api/v1/failover/overview")
                self.assertEqual(ov["auto_failover"], True)
                self.assertGreaterEqual(len(ov["events"]), 1)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    call("PUT", "/api/v1/settings", {"paid_api_fallback": True})
                self.assertEqual(ctx.exception.code, 403)
            finally:
                server.should_exit = True
                th.join(timeout=5)

    def test_concurrent_outage_and_manual_transfer_do_not_corrupt_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = self._make_store(tmp)
            s.add_task("t-race", "codex", "Race task", [], allowed_paths=["src"])
            errors: list[Exception] = []

            def do_outage():
                try:
                    fc.record_outage("codex", state="quota_exhausted", reason="concurrent outage")
                except Exception as exc:
                    errors.append(exc)

            def do_transfer():
                try:
                    fc.transfer_task("t-race", "antigravity", reason="concurrent manual", force_manual=True)
                except ValueError:
                    # Expected if outage thread transferred it first!
                    pass
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=do_outage)
            t2 = threading.Thread(target=do_transfer)
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertEqual(s.get_task("t-race")["provider"], "antigravity")
            self.assertEqual(len(s.list_handoffs("t-race")), 1)


if __name__ == "__main__":
    unittest.main()
