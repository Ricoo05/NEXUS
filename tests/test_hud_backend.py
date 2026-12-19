"""Backend operations behind the HUD: dry-run failover, zero-token auth checks, failover_chain mode."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from nexus.api import create_app
from nexus.failover import FailoverController
from nexus.router import select_provider
from nexus.store import Store


def _ready_store(tmp: str) -> tuple[Store, FailoverController]:
    s = Store(Path(tmp) / "n.sqlite3")
    for pid in ("claude", "antigravity", "codex"):
        s.update_provider(pid, state="available", installed=True, authentication="signed_in")
    return s, FailoverController(s)


class DryRunTests(unittest.TestCase):
    def test_dry_run_reports_plan_and_mutates_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = _ready_store(tmp)
            s.add_task("t1", "codex", "generic work", [], allowed_paths=["x"])
            before = (s.get_provider("codex"), s.get_task("t1"), s.list_roles(), len(s.list_handoffs("t1")))
            plan = fc.simulate_outage("codex")
            after = (s.get_provider("codex"), s.get_task("t1"), s.list_roles(), len(s.list_handoffs("t1")))
            self.assertEqual(before, after)
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["mutations"], 0)
            self.assertEqual(plan["failover_order"], ["claude", "antigravity", "codex"])
            self.assertEqual(plan["task_plan"][0]["target_provider"], "claude")
            self.assertEqual(plan["eligible_after"], ["claude", "antigravity"])
            moved = {r["role"]: r["to"] for r in plan["role_plan"]}
            self.assertEqual(moved.get("backend_specialist"), "claude")

    def test_dry_run_with_no_peer_pauses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = _ready_store(tmp)
            s.update_provider("claude", state="quota_exhausted")
            s.update_provider("antigravity", state="quota_exhausted")
            s.add_task("t1", "codex", "work", [], allowed_paths=["x"])
            plan = fc.simulate_outage("codex")
            self.assertEqual(plan["task_plan"][0]["outcome"], "paused_no_provider")
            self.assertEqual(plan["eligible_after"], [])

    def test_endpoint_validates_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp) / "a.sqlite3", require_auth=False))
            self.assertEqual(client.post("/api/v1/failover/dry-run", json={"provider_id": "gpt"}).status_code, 400)
            self.assertEqual(client.post("/api/v1/failover/dry-run", json={"provider_id": "codex", "state": "bogus"}).status_code, 400)
            ok = client.post("/api/v1/failover/dry-run", json={"provider_id": "codex"})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["mutations"], 0)


class AuthCheckTests(unittest.TestCase):
    def test_reports_whitelisted_and_never_claim_copied_credentials(self) -> None:
        raw = {"provider": "claude", "authentication": "signed_in", "profile_name": "nexus.auth.claude",
               "appcontainer_sid": "S-1-15-2-1", "exit_code": 0, "timed_out": False,
               "credentials_copied": False, "paid_api_env_stripped": True, "accessToken": "sk-ant-oat01-LEAK"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch("nexus.auth_setup.probe_isolated_auth", return_value=raw):
            client = TestClient(create_app(Path(tmp) / "a.sqlite3", require_auth=False))
            self.assertEqual(client.get("/api/v1/providers/auth-reports").json()["reports"], {})
            out = client.post("/api/v1/providers/auth-check").json()["reports"]
            self.assertEqual(set(out), {"claude", "antigravity", "codex"})
            self.assertNotIn("LEAK", str(out))
            self.assertIs(out["claude"]["credentials_copied"], False)
            self.assertIs(out["claude"]["paid_api_env_stripped"], True)
            self.assertEqual(client.get("/api/v1/providers/auth-reports").json()["reports"].keys(), out.keys())

    def test_probe_failure_degrades_to_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch("nexus.auth_setup.probe_isolated_auth", side_effect=OSError("no windows")):
            client = TestClient(create_app(Path(tmp) / "a.sqlite3", require_auth=False))
            out = client.post("/api/v1/providers/auth-check").json()["reports"]
            for rep in out.values():
                self.assertEqual(rep["authentication"], "unknown")
                self.assertIs(rep["credentials_copied"], False)
                self.assertNotIn("paid_api_env_stripped", rep)  # never asserted without a real check


class ModeTests(unittest.TestCase):
    def test_failover_chain_picks_first_eligible_in_order(self) -> None:
        ps = [{"id": p, "state": "available", "paused": False, "installed": True} for p in ("codex", "antigravity", "claude")]
        self.assertEqual(select_provider("ui dashboard", ps, mode="failover_chain").provider, "claude")
        ps[2]["state"] = "quota_exhausted"
        self.assertEqual(select_provider("backend api", ps, mode="failover_chain").provider, "antigravity")


if __name__ == "__main__":
    unittest.main()
