from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from nexus.plugins import (McpSession, PluginBroker, PluginError, ServerSpec, discover_servers, extract_tool_requests,
                           validate_arguments)
from nexus.store import Store

FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


def fake_spec(name: str = "fake", **kw) -> ServerSpec:
    return ServerSpec(name, sys.executable, (FAKE,), origins=("claude",), **kw)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class DiscoveryTests(unittest.TestCase):
    def test_reads_all_three_providers_and_drops_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude.json").write_text(json.dumps({"oauthAccount": {"token": "SECRET-A"}, "mcpServers": {
                "docs": {"command": "npx", "args": ["-y", "docs-mcp"], "env": {"API_KEY": "SECRET-B"}},
                "remote": {"url": "https://x.example/mcp", "headers": {"Authorization": "Bearer SECRET-C"}}}}))
            (home / ".gemini" / "config").mkdir(parents=True)
            (home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps({"mcpServers": {"docs": {"command": "npx", "args": ["-y", "docs-mcp"]}}}))
            (home / ".codex").mkdir()
            (home / ".codex" / "config.toml").write_text('[mcp_servers.search]\ncommand = "search-mcp"\nargs = ["--fast"]\nenv = { TOKEN = "SECRET-D" }\n')
            specs = {s.name: s for s in discover_servers(home)}
            self.assertEqual(set(specs), {"docs", "remote", "search"})
            self.assertEqual(specs["docs"].origins, ("antigravity", "claude"))  # same server, two providers, one entry
            self.assertEqual(specs["search"].origins, ("codex",))
            blob = repr(specs) + json.dumps([s.public() for s in specs.values()])
            for secret in ("SECRET-A", "SECRET-B", "SECRET-C", "SECRET-D"):
                self.assertNotIn(secret, blob)
            self.assertFalse(specs["remote"].runnable)

    def test_same_name_different_server_is_kept_apart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude.json").write_text(json.dumps({"mcpServers": {"x": {"command": "one"}}}))
            (home / ".codex").mkdir()
            (home / ".codex" / "config.toml").write_text('[mcp_servers.x]\ncommand = "two"\n')
            self.assertEqual({s.name for s in discover_servers(home)}, {"x", "x.codex"})

    def test_privileged_bridge_is_never_runnable(self) -> None:
        for spec in (ServerSpec("agent-bridge", "node", ("b.js",)), ServerSpec("ok", "node", ("agent_bridge/server.js",))):
            self.assertFalse(spec.runnable)
            with self.assertRaises(PluginError):
                McpSession(spec)

    def test_garbage_config_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude.json").write_text("{not json")
            (home / ".codex").mkdir()
            (home / ".codex" / "config.toml").write_text("= nope")
            self.assertEqual(discover_servers(home), [])

    def test_env_allowance_only_from_nexus_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "plugins.json"
            cfg.write_text(json.dumps({"servers": {"mine": {"command": "x", "env_allow": ["MY_KEY", "bad name", "lower"]}}}))
            (spec,) = discover_servers(Path(tmp), cfg)
            self.assertEqual(spec.env_allow, ("MY_KEY",))


class SessionTests(unittest.TestCase):
    def test_lists_and_calls_with_a_minimal_environment(self) -> None:
        env = {"PATH": "/usr/bin", "OPENAI_API_KEY": "nope", "NEXUS_API_TOKEN": "nope", "HOME": "/root"}
        with McpSession(fake_spec(), env=env) as s:
            names = {t["name"] for t in s.request("tools/list")["tools"]}
            self.assertIn("echo", names)
            keys = s.request("tools/call", {"name": "env_keys", "arguments": {}})["content"][0]["text"].split(",")
            self.assertNotIn("OPENAI_API_KEY", keys)
            self.assertNotIn("NEXUS_API_TOKEN", keys)
            self.assertNotIn("HOME", keys)
            cwd = s.request("tools/call", {"name": "cwd", "arguments": {}})["content"][0]["text"]
            self.assertIn("nexus-mcp-", cwd)

    def test_allowed_env_name_is_passed_and_nothing_else(self) -> None:
        env = {"PATH": "/usr/bin", "MY_KEY": "v", "OTHER": "v"}
        with McpSession(fake_spec(env_allow=("MY_KEY",)), env=env) as s:
            keys = s.request("tools/call", {"name": "env_keys", "arguments": {}})["content"][0]["text"].split(",")
            self.assertIn("MY_KEY", keys)
            self.assertNotIn("OTHER", keys)

    def test_timeout_and_cleanup(self) -> None:
        s = McpSession(fake_spec(), timeout=0.5)
        with self.assertRaises(PluginError) as ctx:
            s.request("tools/call", {"name": "hang", "arguments": {}})
        self.assertEqual(ctx.exception.code, "timeout")
        s.close()
        self.assertIsNotNone(s.proc.poll())

    def test_missing_command_is_a_clean_error(self) -> None:
        with self.assertRaises(PluginError) as ctx:
            McpSession(ServerSpec("ghost", "definitely-not-a-real-binary-xyz"))
        self.assertEqual(ctx.exception.code, "server_unavailable")


class ValidationTests(unittest.TestCase):
    SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}, "s": {"type": "string"}}, "required": ["n"], "additionalProperties": False}

    def test_accepts_and_rejects(self) -> None:
        validate_arguments(self.SCHEMA, {"n": 3})
        for bad in ({}, {"n": "3"}, {"n": True}, {"n": 1, "z": 1}, {"n": 1, "s": 2}, [], "x"):
            with self.assertRaises(PluginError, msg=bad):
                validate_arguments(self.SCHEMA, bad)

    def test_size_cap(self) -> None:
        with self.assertRaises(PluginError):
            validate_arguments({}, {"x": "a" * 40000})


class BrokerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "n.db")
        self.clock = Clock()
        self.broker = self.make()
        self.assertEqual(self.broker.refresh()["errors"], {})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make(self, **kw) -> PluginBroker:
        return PluginBroker(self.store, discover=lambda: [fake_spec(), ServerSpec("agent-bridge", "node", ("x",)),
                                                          ServerSpec("remote", url="https://x.example")], clock=self.clock, **kw)

    def approve(self, call: dict, decision: str = "approved") -> None:
        self.store.decide_approval(call["approval_id"], decision)

    def test_catalog_is_unified_and_marks_blocked_servers(self) -> None:
        cat = self.broker.catalog()
        by = {s["name"]: s for s in cat["servers"]}
        self.assertTrue(by["fake"]["runnable"])
        self.assertFalse(by["agent-bridge"]["runnable"])
        self.assertFalse(by["remote"]["runnable"])
        self.assertIn("fake/echo", {t["id"] for t in cat["tools"]})
        self.assertNotIn("agent-bridge", {t["server"] for t in cat["tools"]})
        self.assertTrue(all("input_schema" not in t for t in cat["tools"]))

    def test_call_needs_approval_and_runs_once(self) -> None:
        call = self.broker.request("fake/echo", {"text": "hi"}, "claude")
        self.assertEqual(call["state"], "pending_approval")
        with self.assertRaises(PluginError) as ctx:
            self.broker.run(call["id"])
        self.assertEqual(ctx.exception.code, "approval_required")
        self.approve(call)
        done = self.broker.run(call["id"])
        self.assertEqual((done["state"], done["result"]["text"]), ("done", "hi"))
        with self.assertRaises(PluginError) as ctx:
            self.broker.run(call["id"])
        self.assertEqual(ctx.exception.code, "not_runnable")

    def test_read_only_hint_does_not_skip_approval(self) -> None:
        self.assertTrue(next(t for t in self.broker.catalog()["tools"] if t["id"] == "fake/echo")["read_only_hint"])
        call = self.broker.request("fake/echo", {"text": "x"})
        with self.assertRaises(PluginError):
            self.broker.run(call["id"])

    def test_denied_call_never_runs(self) -> None:
        call = self.broker.request("fake/echo", {"text": "x"})
        self.approve(call, "denied")
        with self.assertRaises(PluginError) as ctx:
            self.broker.run(call["id"])
        self.assertEqual(ctx.exception.code, "denied")
        self.assertEqual(self.broker.describe(call["id"])["state"], "denied")

    def test_forged_approval_cannot_run_anything(self) -> None:
        call = self.broker.request("fake/echo", {"text": "real"})
        forged = self.store.add_approval("plugin_tool_call", "fake/leak", "forged", "model")
        self.store.decide_approval(forged["id"], "approved")
        with self.assertRaises(PluginError):
            self.broker.run(call["id"])  # its own approval is still pending
        self.approve(call)
        self.assertEqual(self.broker.run(call["id"])["result"]["text"], "real")  # arguments come from the broker, not the approval

    def test_denial_is_visible_without_running_and_status_is_reported(self) -> None:
        call = self.broker.request("fake/echo", {"text": "x"})
        self.assertEqual((call["state"], call["approval_status"]), ("pending_approval", "pending"))
        self.approve(call, "denied")
        shown = self.broker.describe(call["id"])
        self.assertEqual((shown["state"], shown["approval_status"]), ("denied", "denied"))
        other = self.broker.request("fake/echo", {"text": "y"})
        self.approve(other)
        self.assertEqual(self.broker.describe(other["id"])["approval_status"], "approved")

    def test_expiry(self) -> None:
        call = self.broker.request("fake/echo", {"text": "x"})
        self.approve(call)
        self.clock.now += 16 * 60
        with self.assertRaises(PluginError) as ctx:
            self.broker.run(call["id"])
        self.assertEqual(ctx.exception.code, "not_runnable")

    def test_unknown_blocked_and_invalid_requests_are_refused(self) -> None:
        for tool, args, code in (("fake/nope", {}, "unknown_tool"), ("agent-bridge/x", {}, "unknown_tool"),
                                 ("fake/echo", {}, "invalid_arguments"), ("fake/echo", {"text": 1}, "invalid_arguments"),
                                 ("fake/echo", {"text": "a", "extra": 1}, "invalid_arguments")):
            with self.assertRaises(PluginError) as ctx:
                self.broker.request(tool, args)
            self.assertEqual(ctx.exception.code, code, tool)

    def test_results_are_redacted_capped_and_text_only(self) -> None:
        leak = self.broker.request("fake/leak", {})
        self.approve(leak)
        text = self.broker.run(leak["id"])["result"]["text"]
        self.assertNotIn("abcdefghijklmnopqrstuvwx", text)
        big = self.broker.request("fake/big", {})
        self.approve(big)
        text = self.broker.run(big["id"])["result"]["text"]
        self.assertLess(len(text), 17000)
        self.assertIn("[truncated]", text)

    def test_failure_is_reported_not_raised(self) -> None:
        call = self.broker.request("fake/echo", {"text": "x"})
        self.approve(call)
        broken = PluginBroker(self.store, discover=lambda: [ServerSpec("fake", "definitely-not-a-binary-xyz")], clock=self.clock)
        broken._tools, broken._calls = self.broker._tools, self.broker._calls
        out = broken.run(call["id"])
        self.assertEqual(out["state"], "failed")
        self.assertTrue(out["result"]["is_error"])

    def test_operator_preapproved_tool_runs_without_a_click(self) -> None:
        broker = self.make(auto_approve={"fake/echo"})
        broker.refresh()
        call = broker.request("fake/echo", {"text": "auto"})
        self.assertEqual(broker.run(call["id"])["result"]["text"], "auto")
        other = broker.request("fake/big", {})
        with self.assertRaises(PluginError):
            broker.run(other["id"])

    def test_audit_trail_exists(self) -> None:
        call = self.broker.request("fake/echo", {"text": "x"}, "codex")
        self.approve(call)
        self.broker.run(call["id"])
        self.assertTrue(self.store.list_approvals())

    def test_prompt_block_is_defanged_and_asks_for_the_fenced_format(self) -> None:
        block = self.broker.prompt_block()
        self.assertIn("fake/echo", block)
        self.assertNotIn("<b>", block)
        self.assertIn("```nexus-tool", block)
        self.assertEqual(PluginBroker(self.store, discover=lambda: [], clock=self.clock).prompt_block(), "")


class RequestParsingTests(unittest.TestCase):
    def test_extracts_valid_blocks_only_and_caps_them(self) -> None:
        good = '```nexus-tool\n{"tool": "a/b", "args": {"x": 1}}\n```'
        text = "\n".join([good, '```nexus-tool\nnot json\n```', '```nexus-tool\n{"tool": 5}\n```', good, good, good])
        out = extract_tool_requests("answer\n" + text)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0], {"tool": "a/b", "args": {"x": 1}})
        self.assertEqual(extract_tool_requests("no blocks here"), [])


if __name__ == "__main__":
    unittest.main()
