"""Three-provider (claude, antigravity, codex) routing, failover, roles, coordinator and parsing."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from nexus.adapters import SimulatedAdapter
from nexus.api import create_app
from nexus.coordinator import Coordinator
from nexus.events_parser import parse_claude_stream_line, parse_provider_stream
from nexus.failover import FailoverController
from nexus.router import (
    DEFAULT_PROVIDER_ORDER,
    ROUTING_MODES,
    decompose_master_prompt,
    parse_provider_order,
    resolve_provider_order,
    select_provider,
)
from nexus.store import Store


def _prov(pid: str, **kw) -> dict:
    return {"id": pid, "state": "available", "paused": False, "installed": True, "observed_failures": 0, **kw}


def _store(tmp: str, ids=("claude", "antigravity", "codex")) -> tuple[Store, FailoverController]:
    s = Store(Path(tmp) / "n.sqlite3")
    for pid in ids:
        s.update_provider(pid, state="available", installed=True, authentication="signed_in")
    return s, FailoverController(s)


class OrderTests(unittest.TestCase):
    def test_default_and_precedence(self) -> None:
        self.assertEqual(DEFAULT_PROVIDER_ORDER, ("claude", "antigravity", "codex"))
        self.assertEqual(resolve_provider_order(env={}), DEFAULT_PROVIDER_ORDER)
        self.assertEqual(resolve_provider_order(settings_value=["codex", "claude"], env={}), ("codex", "claude", "antigravity"))
        self.assertEqual(resolve_provider_order(settings_value=["codex"], env={"NEXUS_PROVIDER_ORDER": "antigravity,codex,claude"}),
                         ("antigravity", "codex", "claude"))
        self.assertEqual(resolve_provider_order("codex,claude", settings_value=["claude"], env={"NEXUS_PROVIDER_ORDER": "claude"}),
                         ("codex", "claude", "antigravity"))

    def test_invalid_orders_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_provider_order("claude,gpt")
        with self.assertRaises(ValueError):
            parse_provider_order("claude,claude")


class RouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.all = [_prov("codex"), _prov("antigravity"), _prov("claude")]

    def test_modes_cover_all_providers(self) -> None:
        for p in ("claude", "antigravity", "codex"):
            self.assertIn(f"{p}_only", ROUTING_MODES)
            self.assertIn(f"{p}_priority", ROUTING_MODES)

    def test_only_and_priority(self) -> None:
        self.assertEqual(select_provider("x", self.all, mode="claude_only").provider, "claude")
        self.assertIsNone(select_provider("x", [_prov("claude", state="quota_exhausted")], mode="claude_only"))
        self.assertEqual(select_provider("x", self.all, mode="codex_priority").provider, "codex")
        down = [_prov("codex", state="quota_exhausted"), _prov("antigravity"), _prov("claude")]
        self.assertEqual(select_provider("x", down, mode="codex_priority").provider, "claude")  # default order

    def test_chain_follows_order_when_providers_drop(self) -> None:
        order = DEFAULT_PROVIDER_ORDER
        pick = lambda ps: select_provider("generic work", ps, mode="autonomous", order=order)
        self.assertEqual(pick(self.all).provider, "claude")
        self.assertEqual(pick([_prov("claude", state="quota_exhausted"), _prov("antigravity"), _prov("codex")]).provider, "antigravity")
        self.assertEqual(pick([_prov("claude", state="quota_exhausted"), _prov("antigravity", state="rate_limited", cooldown_until="2999-01-01T00:00:00Z"),
                               _prov("codex")]).provider, "codex")
        self.assertIsNone(pick([_prov(p, state="quota_exhausted") for p in order]))
        custom = select_provider("generic work", self.all, mode="autonomous", order=("codex", "claude", "antigravity"))
        self.assertEqual(custom.provider, "codex")

    def test_affinity_and_unverified_provider(self) -> None:
        self.assertEqual(select_provider("Build SQL schema api", self.all, mode="balanced").provider, "codex")
        self.assertEqual(select_provider("Build React dashboard ui", self.all, mode="balanced").provider, "antigravity")
        unverified = {"id": "claude", "state": "unknown", "installed": False, "paused": False}
        two = [_prov("codex"), _prov("antigravity"), unverified]
        self.assertNotEqual(select_provider("generic", two, mode="autonomous").provider, "claude")

    def test_load_balance_and_conservative(self) -> None:
        d = select_provider("generic", self.all, mode="max_throughput", active_counts={"claude": 2, "antigravity": 1, "codex": 0})
        self.assertEqual(d.provider, "codex")
        ps = [_prov("claude", observed_failures=3), _prov("antigravity", observed_failures=1), _prov("codex", observed_failures=1)]
        self.assertEqual(select_provider("g", ps, mode="conservative").provider, "antigravity")

    def test_decomposition_uses_independent_reviewer(self) -> None:
        providers = {t["id"].rsplit("-", 1)[1]: t["provider"] for t in decompose_master_prompt("p", "Add feature", eligible=["claude", "antigravity", "codex"])}
        self.assertEqual(providers, {"backend": "codex", "frontend": "antigravity", "review": "claude"})
        two = {t["id"].rsplit("-", 1)[1]: t["provider"] for t in decompose_master_prompt("p", "Add feature", eligible=["claude"])}
        self.assertEqual(set(two.values()), {"claude"})


class FailoverChainTests(unittest.TestCase):
    def test_codex_down_goes_to_claude_first_then_antigravity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = _store(tmp)
            s.add_task("t1", "codex", "generic work", [], allowed_paths=["x"])
            res = fc.record_outage("codex", state="quota_exhausted", reason="limit")
            self.assertEqual(res["transfers"][0]["target_provider"], "claude")
            res = fc.record_outage("claude", state="rate_limited", reason="429")
            self.assertEqual(s.get_task("t1")["provider"], "antigravity")
            self.assertEqual(s.get_task("t1")["failover_count"], 2)
            res = fc.record_outage("antigravity", state="quota_exhausted", reason="out")
            self.assertEqual(res["transfers"][0]["status"], "paused_no_provider")
            self.assertEqual(s.get_task("t1")["status"], "blocked")
            self.assertEqual(len(s.list_handoffs("t1")), 3)
            self.assertFalse(s.get_settings()["paid_api_fallback"])

    def test_configurable_order_changes_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, _ = _store(tmp)
            fc = FailoverController(s, "antigravity,codex,claude")
            s.add_task("t1", "codex", "generic work", [], allowed_paths=["x"])
            res = fc.record_outage("codex", state="quota_exhausted", reason="limit")
            self.assertEqual(res["transfers"][0]["target_provider"], "antigravity")

    def test_two_exhausted_providers_leave_claude_doing_the_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = _store(tmp)
            s.add_task("a", "codex", "backend api", [], allowed_paths=["b"])
            s.add_task("b", "antigravity", "ui dashboard", [], allowed_paths=["f"])
            fc.record_outage("codex", state="quota_exhausted", reason="x")
            fc.record_outage("antigravity", state="quota_exhausted", reason="x")
            self.assertEqual({t["provider"] for t in s.list_tasks()}, {"claude"})
            roles = {r["role"]: r["provider"] for r in s.list_roles()}
            self.assertEqual(set(roles.values()), {"claude"})

    def test_roles_follow_preferences_when_all_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, fc = _store(tmp)
            roles = {r["role"]: r["provider"] for r in s.list_roles()}
            self.assertEqual(roles["lead_engineering_agent"], "claude")
            self.assertEqual(roles["independent_reviewer"], "claude")
            self.assertEqual(roles["backend_specialist"], "codex")
            self.assertEqual(roles["frontend_specialist"], "antigravity")

    def test_unknown_quota_is_never_invented(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s, _ = _store(tmp)
            p = s.get_provider("claude")
            self.assertEqual((p["quota"], p["billing"]), ("unknown", "unknown"))
            self.assertIsNone(p["quota_remaining_pct"])


class CoordinatorThreeProviderTests(unittest.TestCase):
    def test_full_simulated_run_uses_all_three(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sims = {p: SimulatedAdapter(p, mode="success") for p in ("claude", "antigravity", "codex")}
            coord = Coordinator(Path(tmp) / "c.sqlite3", simulated_adapters=sims)
            coord.refresh_providers()
            coord.submit_master_prompt("p1", "Add feature")
            for _ in range(5):
                coord.run_simulated_step()
            by = coord.analytics()["by_provider"]
            self.assertEqual(by, {"claude": 1, "antigravity": 1, "codex": 1})
            self.assertTrue(all(t["status"] == "done" for t in coord.store.list_tasks()))

    def test_exhausted_peers_fail_over_to_claude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sims = {"claude": SimulatedAdapter("claude"), "antigravity": SimulatedAdapter("antigravity", mode="quota_exhausted"),
                    "codex": SimulatedAdapter("codex", mode="quota_exhausted")}
            coord = Coordinator(Path(tmp) / "c.sqlite3", simulated_adapters=sims)
            coord.refresh_providers()
            coord.submit_master_prompt("p1", "Add feature")
            for _ in range(8):
                coord.run_simulated_step()
            self.assertEqual({t["provider"] for t in coord.store.list_tasks()}, {"claude"})
            self.assertTrue(all(t["status"] == "done" for t in coord.store.list_tasks()))

    def test_simulation_never_probes_real_clis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "c.sqlite3",
                                simulated_adapters={p: SimulatedAdapter(p) for p in ("antigravity", "codex")})
            with mock.patch("subprocess.run", side_effect=AssertionError("real CLI probed")):
                coord.refresh_providers()
            self.assertEqual(coord.store.get_provider("claude")["state"], "offline")

    def test_real_refresh_maps_unsupported_auth_to_auth_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "c.sqlite3")
            health = {"installed": True, "authentication": "unsupported_auth_method", "version": "2.1.330", "quota": "unknown", "billing": "unknown"}
            with mock.patch.object(coord.claude_adapter, "health", return_value=health), \
                    mock.patch.object(coord.codex_adapter, "health", return_value={"installed": False}), \
                    mock.patch.object(coord.antigravity_adapter, "health", return_value={"installed": True, "authentication": "signed_in"}):
                out = {p["id"]: p for p in coord.refresh_providers()}
            self.assertEqual(out["claude"]["state"], "auth_required")
            self.assertEqual(out["codex"]["state"], "offline")
            self.assertEqual(out["antigravity"]["state"], "available")
            self.assertFalse(coord.dispatch_ready)  # production dispatch stays fail-closed


class ApiTests(unittest.TestCase):
    def test_settings_provider_order_validation(self) -> None:
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp) / "a.sqlite3", require_auth=False))
            ok = client.put("/api/v1/settings", json={"provider_order": ["codex", "claude"]})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["settings"]["provider_order"], ["codex", "claude", "antigravity"])
            self.assertEqual(client.put("/api/v1/settings", json={"provider_order": ["bogus"]}).status_code, 400)
            self.assertEqual({p["id"] for p in client.get("/api/v1/providers").json()["providers"]}, {"claude", "antigravity", "codex"})
            self.assertEqual(client.post("/api/v1/providers/claude/pause").status_code, 200)
            self.assertEqual(client.post("/api/v1/providers/gpt/pause").status_code, 404)


class ClaudeStreamTests(unittest.TestCase):
    def test_stream_events(self) -> None:
        lines = "\n".join([
            json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}),
            json.dumps({"type": "assistant", "session_id": "s-1", "message": {"content": [{"type": "thinking", "thinking": "SECRET"}]}}),
            json.dumps({"type": "assistant", "session_id": "s-1", "message": {"content": [{"type": "text", "text": "key sk-1234567890abcdefghij ok"}]}}),
            json.dumps({"type": "assistant", "session_id": "s-1", "message": {"content": [{"type": "tool_use", "name": "Edit"}]}}),
            json.dumps({"type": "user", "message": {"content": "tool result echo"}}),
            "not json",
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1", "total_cost_usd": 1.23}),
        ])
        evs = parse_provider_stream("claude", lines)
        self.assertEqual([e.event_type for e in evs], ["session", "message", "tool_call", "raw", "completion"])
        self.assertTrue(all(e.provider == "claude" for e in evs))
        blob = json.dumps([e.__dict__ for e in evs])
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("sk-1234567890abcdefghij", blob)
        self.assertEqual(evs[-1].metadata, {"quota": "unknown", "billing": "unknown"})
        self.assertNotIn("1.23", blob)

    def test_errors_and_rate_limit_events(self) -> None:
        err = parse_claude_stream_line(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                                                   "result": "Claude AI usage limit reached|1760000000"}))
        self.assertEqual((err.event_type, err.error_class), ("error", "quota_exhausted"))
        rl = parse_claude_stream_line(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1893456000}}))
        self.assertEqual((rl.error_class, rl.reset_at), ("rate_limited", "2030-01-01T00:00:00Z"))
        self.assertIsNone(parse_claude_stream_line(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}})))
        with self.assertRaises(ValueError):
            parse_provider_stream("gpt", "{}")


if __name__ == "__main__":
    unittest.main()
