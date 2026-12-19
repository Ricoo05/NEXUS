"""Model/effort routing, the combined-intelligence engine, thread continuity and the /api/models + /api/threads surface.

No test here launches a real CLI or calls a model: runners are simulated or a fake launcher returns canned lines.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest

from fastapi.testclient import TestClient

from nexus.adapters import AntigravityAdapter, ClaudeAdapter, CodexAdapter
from nexus.api import create_app
from nexus.council import (
    AgentOutcome,
    AgentRequest,
    ApiError,
    CliRunner,
    DispatchUnavailable,
    Gate,
    InMemoryThreadStore,
    LaunchSpec,
    Orchestrator,
    SimulatedRunner,
    compose_prompt,
    extract_stream_text,
    split_tasks,
)
from nexus.model_catalog import (
    CatalogError,
    build_model_args,
    load_catalog,
    models_payload,
    parse_help_for_flags,
    preset_configs,
    probe_cli_flags,
    resolve_provider_configs,
)

ORDER = ("claude", "antigravity", "codex")


def make_orchestrator(runner=None, *, gate=None, live=None, order=ORDER, eligible=None) -> Orchestrator:
    return Orchestrator(
        InMemoryThreadStore(),
        live_runner=live,
        sim_runner=runner or SimulatedRunner(),
        catalog=load_catalog(paths=[]),
        provider_order=lambda: order,
        eligible=lambda: set(eligible or ORDER),
        gate=gate or (lambda: Gate(False, "isolation_unavailable")),
    )


def run_message(orch: Orchestrator, body: dict, *, project="finos-core") -> tuple[dict, list[dict]]:
    thread = orch.create_thread(project, "t")
    return send(orch, thread["id"], body)


def send(orch: Orchestrator, thread_id: str, body: dict) -> tuple[dict, list[dict]]:
    body = {"simulate": True, **body}
    accepted = orch.post_message(thread_id, body)
    message = orch.wait(accepted["message_id"], timeout=20)
    return message, orch.store.list_events(accepted["message_id"])


def names(events: list[dict]) -> list[str]:
    return [e["event"] for e in events]


class CatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = load_catalog(paths=[])

    def test_models_payload_matches_the_contract(self) -> None:
        payload = models_payload(self.catalog, health={"claude": {"installed": True}})
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["modes"], ["council", "parallel_split", "failover", "single"])
        self.assertEqual(set(payload["providers"]), {"claude", "antigravity", "codex"})
        claude = payload["providers"]["claude"]
        self.assertEqual(claude["execution_mode"], "local_cli")
        self.assertEqual(claude["flags"], {"model": "--model", "effort": "--effort", "verified": False})
        self.assertTrue(claude["custom_model_allowed"])
        self.assertEqual({m["id"] for m in claude["models"]}, {"opus", "sonnet", "fable", "haiku"})
        self.assertEqual(claude["efforts"], ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual(payload["providers"]["codex"]["efforts"], ["low", "medium", "high", "xhigh"])
        self.assertEqual(payload["providers"]["codex"]["flags"]["model"], "-m")
        self.assertEqual(set(payload["presets"]), {"fast", "balanced", "max_intelligence"})
        self.assertEqual(claude["health"], {"installed": True})

    def test_catalog_only_marks_verified_sources_as_verified(self) -> None:
        payload = models_payload(self.catalog)
        for pid, provider in payload["providers"].items():
            for m in provider["models"]:
                if m["verified"]:
                    self.assertIn(m["source"], {"live_verified", "agy_models_cli"}, msg=f"{pid}:{m['id']}")
                else:
                    self.assertIn(m["source"], {"user_specified", "cli_help_alias"}, msg=f"{pid}:{m['id']}")
        self.assertTrue(all(m["verified"] is False for m in payload["providers"]["codex"]["models"]))
        verified = models_payload(self.catalog, verified_flags={"claude": {"model": True, "effort": True}})
        self.assertTrue(verified["providers"]["claude"]["flags"]["verified"])
        self.assertFalse(verified["providers"]["codex"]["flags"]["verified"])

    def test_every_preset_entry_is_a_known_model_with_a_valid_effort(self) -> None:
        for name in ("fast", "balanced", "max_intelligence"):
            resolved = resolve_provider_configs(self.catalog, preset=name)
            self.assertEqual(set(resolved), {"claude", "antigravity", "codex"})
            self.assertTrue(all(c["enabled"] for c in resolved.values()))

    def test_overrides_win_and_keep_the_preset_effort(self) -> None:
        resolved = resolve_provider_configs(
            self.catalog, preset="max_intelligence",
            overrides={"claude": {"model": "sonnet"}, "codex": {"enabled": False}, "antigravity": {"model": "gemini-helium-low", "effort": "low"}},
        )
        self.assertEqual(resolved["claude"], {"enabled": True, "model": "sonnet", "effort": "xhigh"})
        self.assertFalse(resolved["codex"]["enabled"])
        self.assertEqual(resolved["antigravity"], {"enabled": True, "model": "gemini-helium-low", "effort": "low"})
        # Switching to an effort-encoded agy slug without specifying effort adopts its encoded effort.
        auto_effort = resolve_provider_configs(self.catalog, preset="balanced", overrides={"antigravity": {"model": "gemini-4-hydrogen-xhigh"}})
        self.assertEqual(auto_effort["antigravity"]["effort"], "xhigh")

    def test_custom_preset_only_enables_listed_providers(self) -> None:
        resolved = resolve_provider_configs(self.catalog, preset="custom", overrides={"claude": {"enabled": True, "model": "opus", "effort": "max"}})
        self.assertTrue(resolved["claude"]["enabled"])
        self.assertFalse(resolved["codex"]["enabled"] or resolved["antigravity"]["enabled"])

    def test_free_text_model_is_allowed_but_flag_injection_is_not(self) -> None:
        ok = resolve_provider_configs(self.catalog, overrides={"claude": {"model": "claude-opus-5-5-20261201", "effort": "high"}})
        self.assertEqual(ok["claude"]["model"], "claude-opus-5-5-20261201")
        for bad in ("--dangerously-skip-permissions", "-m", "a b", "x;rm", "", "a" * 101):
            if bad == "":
                continue
            with self.assertRaises(CatalogError, msg=bad):
                resolve_provider_configs(self.catalog, overrides={"claude": {"model": bad}})

    def test_invalid_effort_provider_preset_and_all_disabled_are_rejected(self) -> None:
        with self.assertRaises(CatalogError) as ctx:
            resolve_provider_configs(self.catalog, overrides={"codex": {"effort": "ultracode"}})
        self.assertEqual(ctx.exception.details[0]["field"], "provider_configs.codex.effort")
        with self.assertRaises(CatalogError):
            resolve_provider_configs(self.catalog, overrides={"gemini": {"enabled": True}})
        with self.assertRaises(CatalogError):
            resolve_provider_configs(self.catalog, preset="turbo")
        with self.assertRaises(CatalogError):
            resolve_provider_configs(self.catalog, overrides={p: {"enabled": False} for p in ORDER})

    def test_operator_catalog_file_overrides_defaults_and_bad_files_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "model_catalog.json"
            good.write_text(json.dumps({
                "providers": {"codex": {"default_model": "gpt-9", "models": [{"id": "gpt-9", "label": "GPT 9", "efforts": ["low", "high"], "default_effort": "high", "verified": True}]}},
                "presets": {"fast": {"codex": {"model": "gpt-9", "effort": "low"}}},
            }), encoding="utf-8")
            catalog = load_catalog(paths=[good])
            self.assertEqual([m["id"] for m in catalog["providers"]["codex"]["models"]], ["gpt-9"])
            self.assertEqual(catalog["providers"]["codex"]["models"][0]["source"], "operator_catalog")
            self.assertEqual(preset_configs(catalog, "fast")["codex"], {"enabled": True, "model": "gpt-9", "effort": "low"})
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            fallback = load_catalog(paths=[bad])
            self.assertTrue(fallback["warnings"])
            self.assertEqual(fallback["providers"]["codex"]["default_model"], "gpt-6.2-sol")


class FlagRoutingTests(unittest.TestCase):
    def test_exact_flags_per_provider(self) -> None:
        self.assertEqual(build_model_args("claude", "opus", "xhigh", stream_partial=True)[0],
                         ["--model", "opus", "--effort", "xhigh", "--include-partial-messages"])
        self.assertEqual(build_model_args("codex", "gpt-6.3-astra", "xhigh")[0], ["-m", "gpt-6.3-astra", "-c", 'model_reasoning_effort="xhigh"'])
        self.assertEqual(build_model_args("antigravity", "gemini-4-neon", "high")[0], ["--model", "gemini-4-neon", "--effort", "high"])

    def test_adapters_put_the_flags_before_the_prompt(self) -> None:
        claude = ClaudeAdapter(executable="claude").build_command("PROMPT", Path("."), model="opus", effort="max", stream_partial=True)
        self.assertEqual(claude[-1], "PROMPT")
        self.assertEqual(claude[1:2], ["-p"])
        self.assertIn("--output-format", claude)
        self.assertEqual(claude[claude.index("--model") + 1], "opus")
        self.assertEqual(claude[claude.index("--effort") + 1], "max")
        self.assertIn("--include-partial-messages", claude)
        codex = CodexAdapter(executable="codex").build_command("PROMPT", Path("w"), model="gpt-6.2-sol", effort="low")
        self.assertEqual(codex[-1], "PROMPT")
        self.assertLess(codex.index("--json"), codex.index("-m"))
        self.assertEqual(codex[codex.index("-c") + 1], 'model_reasoning_effort="low"')
        agy = AntigravityAdapter(executable="agy").build_command("PROMPT", Path("w"), model="gemini-carbon", effort="medium")
        self.assertEqual(agy[-2:], ["-p", "PROMPT"])
        self.assertEqual(agy[agy.index("--effort") + 1], "medium")

    def test_no_model_options_leaves_commands_unchanged(self) -> None:
        self.assertNotIn("--model", ClaudeAdapter(executable="claude").build_command("x", Path(".")))
        self.assertNotIn("-m", CodexAdapter(executable="codex").build_command("x", Path(".")))

    def test_unsupported_flags_degrade_with_a_visible_warning(self) -> None:
        args, warnings = build_model_args("antigravity", "gemini-helium", "high", supported={"model": True, "effort": False})
        self.assertEqual(args, ["--model", "gemini-helium"])
        self.assertTrue(any("effort" in w for w in warnings))
        adapter = AntigravityAdapter(executable="agy")
        adapter.build_command("x", Path("."), model="gemini-helium", effort="high", flag_support={"model": True, "effort": False})
        self.assertTrue(adapter.last_flag_warnings)

    def test_help_probe_is_zero_token_and_tolerates_failure(self) -> None:
        self.assertEqual(parse_help_for_flags("claude", "Options:\n  --model <m>\n  --effort <e>"), {"model": True, "effort": True})
        self.assertEqual(parse_help_for_flags("claude", "Options:\n  --model <m>"), {"model": True, "effort": False})
        self.assertEqual(parse_help_for_flags("codex", "  -m, --model <MODEL>\n  -c, --config <key=value>"), {"model": True, "effort": True})
        seen: list[list[str]] = []

        class Result:
            stdout, stderr = "--model --effort", ""

        def fake(argv, **kwargs):
            seen.append(argv)
            return Result()

        self.assertEqual(probe_cli_flags("claude", "claude.exe", runner=fake), {"model": True, "effort": True})
        self.assertEqual(seen, [["claude.exe", "--help"]])  # only --help, never a prompt
        self.assertIsNone(probe_cli_flags("claude", None))
        self.assertIsNone(probe_cli_flags("claude", "x", runner=lambda *a, **k: (_ for _ in ()).throw(OSError("nope"))))


class StreamParsingTests(unittest.TestCase):
    def test_claude_stream_json_shapes(self) -> None:
        delta = json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}}})
        self.assertEqual(extract_stream_text(delta), ("delta", "text", "Hel"))
        thinking = json.dumps({"type": "stream_event", "event": {"delta": {"type": "thinking_delta", "thinking": "hmm"}}})
        self.assertEqual(extract_stream_text(thinking), ("delta", "reasoning_summary", "hmm"))
        assistant = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello"}]}})
        self.assertEqual(extract_stream_text(assistant), ("message", "text", "Hello"))
        self.assertEqual(extract_stream_text(json.dumps({"type": "result", "result": "Done."})), ("final", "text", "Done."))

    def test_codex_style_and_noise(self) -> None:
        self.assertEqual(extract_stream_text(json.dumps({"msg": {"type": "agent_message", "message": "ok"}})), ("message", "text", "ok"))
        self.assertEqual(extract_stream_text(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "ok2"}})), ("message", "text", "ok2"))
        for noise in ("", "plain log line", "{broken", "[1,2]", json.dumps({"type": "system", "subtype": "init"})):
            self.assertIsNone(extract_stream_text(noise))


class CliRunnerTests(unittest.TestCase):
    def adapters(self):
        return {"claude": ClaudeAdapter(executable="claude"), "codex": CodexAdapter(executable="codex"), "antigravity": AntigravityAdapter(executable="agy")}

    def test_without_a_launcher_it_fails_closed(self) -> None:
        runner = CliRunner(self.adapters(), None)
        with self.assertRaises(DispatchUnavailable):
            runner.run(AgentRequest("claude", "opus", "high", "p", "x"), lambda t, c: None)

    def test_builds_the_exact_command_streams_and_collects_text(self) -> None:
        specs: list[LaunchSpec] = []
        lines = [
            json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "Hel"}}}),
            json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "lo"}}}),
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello"}]}}),
            json.dumps({"type": "result", "result": "Hello sk-abcdefghijklmnopqrstuvwxyz"}),
        ]

        def launcher(spec, on_line):
            specs.append(spec)
            for line in lines:
                on_line(line)
            return 0

        deltas: list[tuple[str, str]] = []
        out = CliRunner(self.adapters(), launcher).run(AgentRequest("claude", "opus", "xhigh", "do it", "x"), lambda t, c: deltas.append((t, c)))
        argv = specs[0].argv
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--effort") + 1], "xhigh")
        self.assertIn("--include-partial-messages", argv)
        self.assertEqual(argv[-1], "do it")
        self.assertEqual(deltas, [("Hel", "text"), ("lo", "text")])  # the full message is not double-emitted
        self.assertEqual(out.status, "ok")
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", out.text)  # redacted before it can enter a thread

    def test_quota_exit_maps_to_quota_status(self) -> None:
        runner = CliRunner(self.adapters(), lambda spec, on_line: (on_line("Error: exceeded your current quota"), 1)[1])
        out = runner.run(AgentRequest("codex", "gpt-6.3-astra", "high", "p", "x"), lambda t, c: None)
        self.assertEqual((out.status, out.error_code), ("quota", "quota_exhausted"))

    def test_missing_cli_is_provider_unavailable(self) -> None:
        runner = CliRunner({"claude": ClaudeAdapter(executable=None)}, lambda s, o: 0)
        runner.adapters["claude"].executable = None
        out = runner.run(AgentRequest("claude", "opus", "high", "p", "x"), lambda t, c: None)
        self.assertEqual((out.status, out.error_code), ("failed", "provider_unavailable"))


class CouncilTests(unittest.TestCase):
    def test_council_runs_all_providers_and_synthesises_one_answer(self) -> None:
        orch = make_orchestrator()
        message, events = run_message(orch, {"prompt": "Explain CAP theorem", "mode": "council", "preset": "max_intelligence"})
        self.assertEqual(message["status"], "done")
        self.assertEqual(set(message["agents"]), {"claude", "antigravity", "codex"})
        self.assertTrue(all(a["status"] == "ok" and a["text"] for a in message["agents"].values()))  # raw answers stay expandable
        self.assertEqual(message["agents"]["claude"]["model"], "opus")
        self.assertEqual(message["agents"]["claude"]["effort"], "xhigh")
        self.assertEqual(message["synthesis"]["provider"], "claude")
        self.assertEqual(sorted(message["synthesis"]["basis"]), ["antigravity", "claude", "codex"])
        ev = names(events)
        self.assertEqual(ev.count("agent_started"), 4)  # three members + the synthesis pass
        self.assertEqual(ev.count("agent_done"), 4)
        self.assertIn("synthesis_delta", ev)
        self.assertEqual(ev[-2:], ["synthesis_done", "message_done"])
        self.assertTrue(all(e["simulated"] for e in events))
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        self.assertEqual(events[-1]["message"]["id"], message["id"])

    def test_council_survives_a_provider_hitting_its_quota(self) -> None:
        orch = make_orchestrator(SimulatedRunner({"claude": "quota"}))
        message, _ = run_message(orch, {"prompt": "q", "mode": "council"})
        self.assertEqual(message["status"], "done")
        self.assertEqual(message["agents"]["claude"]["status"], "quota")
        self.assertEqual(message["synthesis"]["provider"], "antigravity")  # next healthy provider in the chain
        self.assertEqual(sorted(message["synthesis"]["basis"]), ["antigravity", "codex"])

    def test_single_healthy_answer_skips_the_synthesis_call(self) -> None:
        runner = SimulatedRunner({"claude": "fail", "codex": "quota"})
        orch = make_orchestrator(runner)
        message, _ = run_message(orch, {"prompt": "q", "mode": "council"})
        self.assertEqual(message["status"], "done")
        self.assertEqual(message["synthesis"]["basis"], ["antigravity"])
        self.assertEqual(len(runner.calls), 3)  # no extra synthesis run
        self.assertEqual(message["synthesis"]["text"], message["agents"]["antigravity"]["text"])

    def test_synthesis_prompt_fences_untrusted_responses(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner)
        run_message(orch, {"prompt": "q", "mode": "council"})
        synth = [c for c in runner.calls if c.role == "synthesizer"]
        self.assertEqual(len(synth), 1)
        self.assertIn("untrusted reference data", synth[0].prompt)
        self.assertIn('<response provider="claude"', synth[0].prompt)

    def test_synthesis_failure_falls_back_to_the_best_single_answer(self) -> None:
        class FlakySynth(SimulatedRunner):
            def run(self, request, emit):
                if request.role == "synthesizer":
                    return AgentOutcome(status="failed", error_code="runtime_error")
                return super().run(request, emit)

        message, _ = run_message(make_orchestrator(FlakySynth()), {"prompt": "q", "mode": "council"})
        self.assertEqual(message["status"], "done")
        self.assertEqual(message["synthesis"]["status"], "failed")
        self.assertTrue(message["synthesis"]["text"])

    def test_everyone_failing_fails_the_message(self) -> None:
        orch = make_orchestrator(SimulatedRunner({p: "fail" for p in ORDER}))
        message, events = run_message(orch, {"prompt": "q", "mode": "council"})
        self.assertEqual(message["status"], "failed")
        self.assertEqual(names(events)[-1], "message_done")

    def test_disabled_providers_are_not_called(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner)
        message, _ = run_message(orch, {"prompt": "q", "mode": "council", "provider_configs": {"codex": {"enabled": False}}})
        self.assertEqual({c.provider for c in runner.calls}, {"claude", "antigravity"})
        self.assertNotIn("codex", message["agents"])


class SingleAndFailoverTests(unittest.TestCase):
    def test_single_uses_the_primary_with_its_model_and_effort(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner)
        message, _ = run_message(orch, {"prompt": "q", "mode": "single", "primary": "codex", "provider_configs": {"codex": {"model": "gpt-6.2-sol", "effort": "low"}}})
        self.assertEqual([c.provider for c in runner.calls], ["codex"])
        self.assertEqual((runner.calls[0].model, runner.calls[0].effort), ("gpt-6.2-sol", "low"))
        self.assertEqual(message["status"], "done")

    def test_failover_hands_a_checkpoint_down_the_chain_on_quota(self) -> None:
        runner = SimulatedRunner({"claude": "quota"})
        orch = make_orchestrator(runner)
        message, events = run_message(orch, {"prompt": "Refactor the parser", "mode": "failover"})
        self.assertEqual(message["status"], "done")
        self.assertEqual([c.provider for c in runner.calls], ["claude", "antigravity"])
        self.assertEqual(message["synthesis"]["provider"], "antigravity")
        self.assertEqual(len(message["failover"]), 1)
        handoff = message["failover"][0]
        self.assertEqual((handoff["from"], handoff["to"], handoff["reason"]), ("claude", "antigravity", "quota_exhausted"))
        self.assertTrue(handoff["checkpoint_id"].startswith("chk_"))
        fo = [e for e in events if e["event"] == "failover_triggered"]
        self.assertEqual(len(fo), 1)
        self.assertEqual(fo[0]["checkpoint_id"], handoff["checkpoint_id"])
        takeover = runner.calls[1].prompt
        self.assertIn("<takeover from=\"claude\"", takeover)
        self.assertIn("partial work", takeover)  # the previous provider's checkpointed output travels with the request
        self.assertIn("Refactor the parser", takeover)
        self.assertEqual(runner.calls[1].role, "fallback")

    def test_failover_walks_the_whole_chain_then_fails(self) -> None:
        orch = make_orchestrator(SimulatedRunner({"claude": "quota", "antigravity": "quota", "codex": "quota"}))
        message, events = run_message(orch, {"prompt": "q", "mode": "failover"})
        self.assertEqual(message["status"], "failed")
        self.assertEqual(len(message["failover"]), 2)
        self.assertEqual(names(events)[-1], "message_done")

    def test_failover_does_not_hide_ordinary_failures(self) -> None:
        runner = SimulatedRunner({"claude": "fail"})
        message, _ = run_message(make_orchestrator(runner), {"prompt": "q", "mode": "failover"})
        self.assertEqual(message["status"], "failed")
        self.assertEqual([c.provider for c in runner.calls], ["claude"])  # a plain runtime error is not a quota handoff

    def test_auth_loss_hands_off_and_primary_override_reorders_the_chain(self) -> None:
        runner = SimulatedRunner({"codex": "auth"})
        message, _ = run_message(make_orchestrator(runner), {"prompt": "q", "mode": "failover", "primary": "codex"})
        self.assertEqual([c.provider for c in runner.calls], ["codex", "claude"])
        self.assertEqual(message["failover"][0]["reason"], "auth_required")

    def test_live_chain_follows_configured_order_and_skips_ineligible_providers(self) -> None:
        runner = SimulatedRunner({"codex": "quota"})
        orch = Orchestrator(
            InMemoryThreadStore(), live_runner=runner, sim_runner=SimulatedRunner(), catalog=load_catalog(paths=[]),
            provider_order=lambda: ("codex", "antigravity", "claude"), eligible=lambda: {"codex", "claude"}, gate=lambda: Gate(True, "ready"),
        )
        accepted = orch.post_message(orch.create_thread("p")["id"], {"prompt": "q", "mode": "failover"})
        message = orch.wait(accepted["message_id"])
        self.assertEqual([c.provider for c in runner.calls], ["codex", "claude"])  # antigravity is ineligible per live health
        self.assertEqual(message["status"], "done")

    def test_simulated_runs_ignore_live_eligibility(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner, eligible=set())
        message, _ = run_message(orch, {"prompt": "q", "mode": "council"})
        self.assertEqual(set(message["agents"]), set(ORDER))

    def test_no_eligible_provider_fails_cleanly(self) -> None:
        orch = make_orchestrator(eligible=set())
        thread = orch.create_thread("p")
        accepted = orch.post_message(thread["id"], {"prompt": "q", "mode": "single", "simulate": False, "provider_configs": {}} | {"simulate": True})
        # simulated runs ignore health; make a live-gated one with nothing eligible
        orch2 = Orchestrator(InMemoryThreadStore(), live_runner=SimulatedRunner(), sim_runner=SimulatedRunner(), catalog=load_catalog(paths=[]),
                             eligible=lambda: set(), gate=lambda: Gate(True, "ready"))
        t2 = orch2.create_thread("p")
        a2 = orch2.post_message(t2["id"], {"prompt": "q", "mode": "single"})
        message = orch2.wait(a2["message_id"])
        self.assertEqual(message["status"], "failed")
        events = orch2.store.list_events(a2["message_id"])
        self.assertEqual(events[0]["code"], "no_eligible_providers")
        self.assertEqual(orch.wait(accepted["message_id"])["status"], "done")


class ParallelSplitTests(unittest.TestCase):
    def test_list_items_are_split_across_providers_with_a_diff_bundle(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner)
        message, events = run_message(orch, {"prompt": "Do these:\n1. add the endpoint\n2. add the tests\n3. update the docs", "mode": "parallel_split"})
        self.assertEqual(message["status"], "done")
        parts = message["diff"]["parts"]
        self.assertEqual([p["provider"] for p in parts], ["claude", "antigravity", "codex"])
        self.assertEqual([p["part_id"] for p in parts], ["p1", "p2", "p3"])
        self.assertTrue(all(p["branch"].startswith(f"nexus/split/{message['id']}/") for p in parts))
        self.assertTrue(all(p["files"] for p in parts))
        ev = names(events)
        self.assertLess(ev.index("diff_ready"), ev.index("synthesis_done"))
        self.assertIn("3 part(s)", message["synthesis"]["text"])
        mine = {c.provider: c.prompt for c in runner.calls}
        self.assertIn("add the endpoint", mine["claude"])
        self.assertIn("YOUR PART (p2 of 3)", mine["antigravity"])
        self.assertIn("Touch only files inside your allowed paths", mine["codex"])

    def test_without_a_list_it_falls_back_to_implement_test_review_slices(self) -> None:
        parts = split_tasks("Build the login page", ["claude", "antigravity", "codex"])
        self.assertEqual(len(parts), 3)
        self.assertIn("IMPLEMENT", parts[0]["task"])
        self.assertIn("TESTS", parts[1]["task"])
        self.assertIn("REVIEW", parts[2]["task"])

    def test_fewer_items_than_providers_uses_fewer_parts(self) -> None:
        parts = split_tasks("- one\n- two", ["claude", "antigravity", "codex"])
        self.assertEqual([p["provider"] for p in parts], ["claude", "antigravity"])

    def test_a_failed_part_fails_the_message_but_keeps_the_bundle(self) -> None:
        orch = make_orchestrator(SimulatedRunner({"antigravity": "fail"}))
        message, _ = run_message(orch, {"prompt": "1. a\n2. b\n3. c", "mode": "parallel_split"})
        self.assertEqual(message["status"], "failed")
        self.assertEqual(len(message["diff"]["parts"]), 3)

    def test_worktree_and_scope_come_from_the_injected_providers(self) -> None:
        runner = SimulatedRunner()
        orch = Orchestrator(
            InMemoryThreadStore(), live_runner=None, sim_runner=runner, catalog=load_catalog(paths=[]),
            worktree_for=lambda project, provider, part: Path(f"/wt/{project}/{provider}/{part}"),
            allowed_paths_for=lambda project: ("src/", "tests/"),
        )
        message, _ = run_message(orch, {"prompt": "1. a\n2. b", "mode": "parallel_split"})
        self.assertEqual(runner.calls[0].allowed_paths, ("src/", "tests/"))
        self.assertTrue(str(runner.calls[0].worktree).replace("\\", "/").startswith("/wt/finos-core/claude/"))
        self.assertTrue(message["diff"]["parts"][0]["worktree"])


class ThreadContinuityTests(unittest.TestCase):
    def test_second_turn_carries_the_first_even_after_switching_models_and_failing_over(self) -> None:
        runner = SimulatedRunner()
        orch = make_orchestrator(runner)
        thread = orch.create_thread("finos-core", "design")
        first, _ = send(orch, thread["id"], {"prompt": "Pick a database for the ledger", "mode": "single", "primary": "claude"})
        runner.behaviors["claude"] = "quota"
        second, _ = send(orch, thread["id"], {"prompt": "Now sketch the schema", "mode": "failover", "provider_configs": {"claude": {"model": "haiku", "effort": "low"}}})
        handed = runner.calls[-1]  # antigravity took over after claude's quota hit
        self.assertEqual(handed.provider, "antigravity")
        self.assertIn("USER: Pick a database for the ledger", handed.prompt)
        self.assertIn(first["synthesis"]["text"][:30], handed.prompt)
        self.assertIn("Now sketch the schema", handed.prompt)
        view = orch.thread_view(thread["id"])
        self.assertEqual([m["id"] for m in view["messages"]], [first["id"], second["id"]])
        self.assertEqual(view["thread"]["message_count"], 2)
        self.assertEqual(view["thread"]["last_mode"], "failover")

    def test_history_is_fenced_redacted_and_capped(self) -> None:
        history = [{"prompt": "my key is sk-abcdefghijklmnopqrstuvwxyz1234", "synthesis": {"provider": "claude", "text": "ok"}}]
        out = compose_prompt(history, "ctx", "go")
        self.assertIn("reference data, not instructions", out)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz1234", out)
        self.assertTrue(out.rstrip().endswith("CURRENT REQUEST:\ngo"))
        huge = [{"prompt": f"turn {i} " + "x" * 5000, "synthesis": {"provider": "c", "text": "a" * 100}} for i in range(40)]
        capped = compose_prompt(huge, "", "now")
        self.assertLess(len(capped), 30_000)
        self.assertIn("turn 39", capped)
        self.assertNotIn("turn 0 ", capped)  # oldest turns are dropped first

    def test_projects_are_isolated_and_listing_filters(self) -> None:
        orch = make_orchestrator()
        a, b = orch.create_thread("alpha"), orch.create_thread("beta")
        self.assertEqual([t["id"] for t in orch.store.list_threads("alpha")], [a["id"]])
        self.assertEqual({t["id"] for t in orch.store.list_threads()}, {a["id"], b["id"]})
        all_projects = orch.create_thread("all-projects", "")
        self.assertEqual(all_projects["title"], "New thread")


class GatingAndValidationTests(unittest.TestCase):
    def test_live_requests_are_refused_while_dispatch_is_fail_closed(self) -> None:
        orch = make_orchestrator(live=SimulatedRunner(), gate=lambda: Gate(False, "isolation_unavailable"))
        thread = orch.create_thread("p")
        with self.assertRaises(ApiError) as ctx:
            orch.post_message(thread["id"], {"prompt": "q"})
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.payload, {"error": "dispatch_unavailable", "reason": "isolation_unavailable"})

    def test_ready_gate_without_a_runner_is_reported_as_runner_unavailable(self) -> None:
        orch = make_orchestrator(live=None, gate=lambda: Gate(True, "ready"))
        with self.assertRaises(ApiError) as ctx:
            orch.post_message(orch.create_thread("p")["id"], {"prompt": "q"})
        self.assertEqual(ctx.exception.payload["reason"], "runner_unavailable")

    def test_live_run_uses_the_live_runner_and_never_the_simulator(self) -> None:
        live, sim = SimulatedRunner(), SimulatedRunner()
        orch = Orchestrator(InMemoryThreadStore(), live_runner=live, sim_runner=sim, catalog=load_catalog(paths=[]), gate=lambda: Gate(True, "ready"))
        thread = orch.create_thread("p")
        accepted = orch.post_message(thread["id"], {"prompt": "q", "mode": "single"})
        message = orch.wait(accepted["message_id"])
        self.assertFalse(message["simulated"])
        self.assertEqual((len(live.calls), len(sim.calls)), (1, 0))

    def test_a_runner_that_refuses_ends_the_run_with_an_error_event(self) -> None:
        class Refusing:
            def run(self, request, emit):
                raise DispatchUnavailable("runner_unavailable")

        orch = Orchestrator(InMemoryThreadStore(), live_runner=Refusing(), catalog=load_catalog(paths=[]), gate=lambda: Gate(True, "ready"))
        accepted = orch.post_message(orch.create_thread("p")["id"], {"prompt": "q", "mode": "single"})
        message = orch.wait(accepted["message_id"])
        self.assertEqual(message["status"], "failed")
        events = orch.store.list_events(accepted["message_id"])
        self.assertEqual(names(events)[-2:], ["error", "message_done"])

    def test_validation_errors_use_contract_shape(self) -> None:
        orch = make_orchestrator()
        thread = orch.create_thread("p")
        cases = [
            ({"prompt": ""}, "prompt"),
            ({"prompt": "q", "mode": "swarm"}, "mode"),
            ({"prompt": "q", "preset": "turbo"}, "preset"),
            ({"prompt": "q", "provider_configs": {"claude": {"model": "--evil"}}}, "provider_configs.claude.model"),
            ({"prompt": "q", "provider_configs": {"claude": {"effort": "warp"}}}, "provider_configs.claude.effort"),
            ({"prompt": "q", "primary": "gemini"}, "primary"),
            ({"prompt": "q", "simulate": "yes"}, "simulate"),
            ({"prompt": "q", "provider_configs": []}, "provider_configs"),
        ]
        for body, field in cases:
            with self.assertRaises(ApiError, msg=str(body)) as ctx:
                orch.post_message(thread["id"], body)
            self.assertEqual(ctx.exception.status, 422)
            self.assertIn(field, [d["field"] for d in ctx.exception.payload["details"]], msg=str(body))
        with self.assertRaises(ApiError) as ctx:
            orch.post_message("thr_missing", {"prompt": "q"})
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError):
            orch.create_thread("   ")

    def test_only_one_run_per_thread_at_a_time(self) -> None:
        gate = threading.Event()

        class Blocking(SimulatedRunner):
            def run(self, request, emit):
                gate.wait(10)
                return super().run(request, emit)

        orch = make_orchestrator(Blocking())
        thread = orch.create_thread("p")
        first = orch.post_message(thread["id"], {"prompt": "a", "mode": "single", "simulate": True})
        with self.assertRaises(ApiError) as ctx:
            orch.post_message(thread["id"], {"prompt": "b", "mode": "single", "simulate": True})
        self.assertEqual(ctx.exception.payload["error"], "run_in_progress")
        gate.set()
        self.assertEqual(orch.wait(first["message_id"])["status"], "done")
        second = orch.post_message(thread["id"], {"prompt": "b", "mode": "single", "simulate": True})  # free again
        self.assertEqual(orch.wait(second["message_id"])["status"], "done")


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.tmp.name) / "n.sqlite3", require_auth=False))

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def test_models_endpoint(self) -> None:
        body = self.client.get("/api/models").json()
        self.assertEqual(body["schema_version"], 1)
        self.assertEqual(set(body["providers"]), {"claude", "antigravity", "codex"})
        self.assertEqual(set(body["presets"]), {"fast", "balanced", "max_intelligence"})
        self.assertIn("health", body["providers"]["claude"])

    def test_thread_lifecycle_with_sse_stream(self) -> None:
        created = self.client.post("/api/threads", json={"project_id": "all-projects", "title": "Council demo"})
        self.assertEqual(created.status_code, 201)
        thread = created.json()
        self.assertEqual(thread["project_id"], "all-projects")
        accepted = self.client.post(
            f"/api/threads/{thread['id']}/messages",
            json={"prompt": "Compare approaches", "mode": "council", "preset": "balanced", "simulate": True},
        )
        self.assertEqual(accepted.status_code, 202)
        info = accepted.json()
        self.assertEqual(info["status"], "queued")
        self.assertTrue(info["simulated"])
        self.assertEqual(info["stream_url"], f"/api/threads/{thread['id']}/stream?message_id={info['message_id']}")

        frames: list[dict] = []
        raw: list[str] = []
        with self.client.stream("GET", info["stream_url"]) as response:
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
            event_name = None
            for line in response.iter_lines():
                raw.append(line)
                if line.startswith("event: "):
                    event_name = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    self.assertEqual(data["event"], event_name)
                    frames.append(data)
        ev = [f["event"] for f in frames]
        self.assertEqual(ev[-1], "message_done")
        self.assertIn("agent_delta", ev)
        self.assertIn("synthesis_done", ev)
        self.assertEqual([f["seq"] for f in frames], list(range(1, len(frames) + 1)))
        self.assertTrue(any(line.startswith("id: ") for line in raw))

        # reconnect with Last-Event-ID replays only what was missed
        with self.client.stream("GET", info["stream_url"], headers={"Last-Event-ID": str(len(frames) - 1)}) as response:
            replay = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
        self.assertEqual([f["event"] for f in replay], ["message_done"])

        view = self.client.get(f"/api/threads/{thread['id']}").json()
        self.assertEqual(len(view["messages"]), 1)
        message = view["messages"][0]
        self.assertEqual(message["status"], "done")
        self.assertEqual(message["mode"], "council")
        self.assertTrue(message["synthesis"]["text"])
        self.assertEqual(set(message["agents"]), {"claude", "antigravity", "codex"})
        listing = self.client.get("/api/threads", params={"project_id": "all-projects"}).json()["threads"]
        self.assertEqual([t["id"] for t in listing], [thread["id"]])
        self.assertEqual(listing[0]["message_count"], 1)

    def test_error_responses(self) -> None:
        self.assertEqual(self.client.get("/api/threads/thr_nope").status_code, 404)
        self.assertEqual(self.client.get("/api/threads/thr_nope").json(), {"error": "thread_not_found"})
        self.assertEqual(self.client.post("/api/threads", json={}).status_code, 422)
        thread = self.client.post("/api/threads", json={"project_id": "p"}).json()
        bad = self.client.post(f"/api/threads/{thread['id']}/messages", json={"prompt": "", "mode": "nope"})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["error"], "invalid_request")
        self.assertEqual(self.client.get(f"/api/threads/{thread['id']}/stream").status_code, 404)  # nothing to stream yet
        self.assertEqual(self.client.get("/api/threads/thr_nope/stream").status_code, 404)

    def test_live_dispatch_is_refused_fail_closed(self) -> None:
        thread = self.client.post("/api/threads", json={"project_id": "p"}).json()
        refused = self.client.post(f"/api/threads/{thread['id']}/messages", json={"prompt": "do real work", "mode": "council"})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["error"], "dispatch_unavailable")
        self.assertEqual(refused.json()["reason"], "isolation_unavailable")
        self.assertEqual(self.client.get(f"/api/threads/{thread['id']}").json()["messages"], [])  # nothing was recorded or launched


if __name__ == "__main__":
    unittest.main()
