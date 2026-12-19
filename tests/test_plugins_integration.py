"""Plugins through the Council and through the HTTP API: workers only ask, the operator decides, the coordinator runs."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from nexus.api import create_app
from nexus.council import Gate, InMemoryThreadStore, Orchestrator
from nexus.model_catalog import load_catalog
from nexus.plugins import PluginBroker, ServerSpec
from nexus.store import Store
from tests.test_adaptive import ORDER, ScriptedRunner
from tests.test_plugins import FAKE

BLOCK = '```nexus-tool\n{"tool": "fake/echo", "args": {"text": "hello"}}\n```'


class LiveRunner(ScriptedRunner):
    simulated = False


class CouncilTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "n.db")
        self.broker = PluginBroker(self.store, discover=lambda: [ServerSpec("fake", sys.executable, (FAKE,), origins=("claude",))])
        self.broker.refresh()

    def run_message(self, texts: dict[str, str], *, simulate: bool = False, tools=True) -> tuple[dict, LiveRunner, Orchestrator]:
        runner = LiveRunner({p: (texts.get(p, "plain answer"), 0.0) for p in ORDER})
        orch = Orchestrator(InMemoryThreadStore(), live_runner=runner, sim_runner=runner, catalog=load_catalog(paths=[]),
                            provider_order=lambda: ORDER, eligible=lambda: set(ORDER), gate=lambda: Gate(True, ""),
                            tools=(lambda: self.broker) if tools else None)
        thread = orch.create_thread("demo", "t")
        accepted = orch.post_message(thread["id"], {"mode": "council", "prompt": "Compare three designs in depth and audit them", **({"simulate": True} if simulate else {})})
        return orch.wait(accepted["message_id"], timeout=20), runner, orch

    def test_members_see_the_catalog_as_fenced_data(self) -> None:
        _, runner, _ = self.run_message({})
        member_prompts = [c.prompt for c in runner.calls if c.role != "synthesizer"]
        self.assertTrue(member_prompts)
        for prompt in member_prompts:
            self.assertIn("<tool_catalog", prompt)
            self.assertIn("fake/echo", prompt)
            self.assertLess(prompt.index("<tool_catalog"), prompt.index("CURRENT REQUEST:"))

    def test_a_request_in_an_answer_becomes_a_pending_approval_and_runs_nothing(self) -> None:
        message, _, orch = self.run_message({"claude": "Here you go.\n" + BLOCK})
        (req,) = message["tool_requests"]
        self.assertEqual((req["tool"], req["state"]), ("fake/echo", "pending_approval"))
        self.assertTrue(req["requested_by"].startswith("claude"))
        pending = self.store.list_approvals(status="pending")
        self.assertEqual([a["action"] for a in pending], ["plugin_tool_call"])
        self.assertEqual(self.broker.describe(req["call_id"])["result"], None)  # nothing executed
        events = [e["event"] for e in orch.store.list_events(message["id"], 0)]
        self.assertIn("tool_requested", events)

    def test_duplicate_unknown_and_excess_requests(self) -> None:
        many = "\n".join(f'```nexus-tool\n{{"tool": "fake/echo", "args": {{"text": "t{i}"}}}}\n```' for i in range(6))
        message, _, _ = self.run_message({"claude": many, "codex": BLOCK, "antigravity": BLOCK})
        self.assertLessEqual(len(message["tool_requests"]), 3)
        message, _, _ = self.run_message({"claude": '```nexus-tool\n{"tool": "agent-bridge/x", "args": {}}\n```\n' + BLOCK + BLOCK})
        states = sorted(r["state"] for r in message["tool_requests"])
        self.assertEqual(states, ["pending_approval", "rejected"])  # the duplicate collapsed, the bridge was refused
        self.assertEqual(next(r for r in message["tool_requests"] if r["state"] == "rejected")["code"], "unknown_tool")

    def test_no_catalog_and_no_requests_for_simulated_or_toolless_runs(self) -> None:
        _, runner, _ = self.run_message({}, simulate=True)
        self.assertTrue(all("<tool_catalog" not in c.prompt for c in runner.calls))
        message, runner, _ = self.run_message({"claude": BLOCK}, simulate=True)
        self.assertNotIn("tool_requests", message)
        message, runner, _ = self.run_message({"claude": BLOCK}, tools=False)
        self.assertNotIn("tool_requests", message)
        self.assertTrue(all("<tool_catalog" not in c.prompt for c in runner.calls))

    def test_a_broken_broker_never_breaks_a_run(self) -> None:
        class Broken:
            def prompt_block(self) -> str:
                raise RuntimeError("boom")

            def request(self, *a, **k):
                raise RuntimeError("boom")

        runner = LiveRunner({p: (BLOCK, 0.0) for p in ORDER})
        orch = Orchestrator(InMemoryThreadStore(), live_runner=runner, catalog=load_catalog(paths=[]), provider_order=lambda: ORDER,
                            eligible=lambda: set(ORDER), gate=lambda: Gate(True, ""), tools=lambda: Broken())
        thread = orch.create_thread("demo", "t")
        message = orch.wait(orch.post_message(thread["id"], {"mode": "council", "prompt": "Compare three designs in depth and audit them"})["message_id"], timeout=20)
        self.assertEqual(message["status"], "done")


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        self.app = create_app(home / "n.sqlite3", require_auth=False)
        coordinator = self.app.state.coordinator if hasattr(self.app.state, "coordinator") else None
        self.assertIsNotNone(coordinator, "create_app must expose the coordinator for tests")
        coordinator._plugins = PluginBroker(
            coordinator.store, discover=lambda: [ServerSpec("fake", sys.executable, (FAKE,), origins=("claude", "codex")),
                                                 ServerSpec("agent-bridge", "node", ("x",), origins=("antigravity",))])
        self.client = TestClient(self.app)

    def approve(self, approval_id: str, decision: str = "approved") -> None:
        self.assertEqual(self.client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": decision}).status_code, 200)

    def test_full_flow(self) -> None:
        cat = self.client.get("/api/plugins").json()
        self.assertEqual({s["name"]: s["runnable"] for s in cat["servers"]}, {"fake": True, "agent-bridge": False})
        self.assertEqual(cat["tools"], [])  # nothing is started until the operator asks
        refreshed = self.client.post("/api/plugins/refresh", json={}).json()
        self.assertIn("fake/echo", {t["id"] for t in refreshed["tools"]})
        call = self.client.post("/api/plugins/calls", json={"tool": "fake/echo", "args": {"text": "yo"}})
        self.assertEqual(call.status_code, 202)
        call = call.json()
        self.assertEqual(call["requested_by"], "operator")
        early = self.client.post(f"/api/plugins/calls/{call['id']}/run")
        self.assertEqual((early.status_code, early.json()["error"]), (409, "approval_required"))
        self.approve(call["approval_id"])
        done = self.client.post(f"/api/plugins/calls/{call['id']}/run").json()
        self.assertEqual((done["state"], done["result"]["text"]), ("done", "yo"))
        self.assertEqual(self.client.post(f"/api/plugins/calls/{call['id']}/run").status_code, 409)
        self.assertEqual(len(self.client.get("/api/plugins/calls").json()["calls"]), 1)

    def test_errors_map_to_statuses(self) -> None:
        self.client.post("/api/plugins/refresh", json={})
        self.assertEqual(self.client.post("/api/plugins/calls", json={"tool": "fake/nope"}).status_code, 404)
        self.assertEqual(self.client.post("/api/plugins/calls", json={"tool": "fake/echo", "args": {}}).status_code, 422)
        self.assertEqual(self.client.post("/api/plugins/calls", json={"tool": 5}).status_code, 422)
        self.assertEqual(self.client.post("/api/plugins/refresh", json={"server": "agent-bridge"}).status_code, 403)
        self.assertEqual(self.client.post("/api/plugins/refresh", json={"server": "ghost"}).status_code, 404)
        self.assertEqual(self.client.post("/api/plugins/calls/call-nope/run").status_code, 404)
        call = self.client.post("/api/plugins/calls", json={"tool": "fake/echo", "args": {"text": "x"}}).json()
        self.approve(call["approval_id"], "denied")
        self.assertEqual(self.client.post(f"/api/plugins/calls/{call['id']}/run").status_code, 403)

    def test_requires_a_token_when_auth_is_on(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            client = TestClient(create_app(Path(d) / "n.sqlite3"))
            for method, path in (("get", "/api/plugins"), ("post", "/api/plugins/refresh"), ("post", "/api/plugins/calls"),
                                 ("post", "/api/plugins/calls/x/run")):
                self.assertEqual(getattr(client, method)(path).status_code, 401, path)


if __name__ == "__main__":
    unittest.main()
