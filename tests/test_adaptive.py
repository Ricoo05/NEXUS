"""Adaptive routing, consensus analysis and the latency paths of the council. No provider is ever launched."""
from __future__ import annotations

import threading
import time
import unittest

from nexus.adaptive import (
    analyze_consensus,
    build_synthesis_prompt,
    classify_task,
    pick_synthesizer,
    rank_chain,
    reliability,
    resolve_mode,
    similarity,
    tune_effort,
)
from nexus.council import AgentOutcome, AgentRequest, Gate, InMemoryThreadStore, Orchestrator
from nexus.model_catalog import load_catalog

ORDER = ("claude", "antigravity", "codex")
ALL = ["claude", "antigravity", "codex"]


class ScriptedRunner:
    """provider -> (text, delay_seconds). Synthesizer output is fixed so tests can tell it apart."""

    simulated = True

    def __init__(self, script: dict[str, tuple[str, float]], synth_text: str = "SYNTHESISED ANSWER"):
        self.script, self.synth_text = script, synth_text
        self.calls: list[AgentRequest] = []
        self._lock = threading.Lock()

    def run(self, request: AgentRequest, emit) -> AgentOutcome:
        with self._lock:
            self.calls.append(request)
        if request.role == "synthesizer":
            emit(self.synth_text, "text")
            return AgentOutcome(status="ok", text=self.synth_text, duration_ms=1)
        text, delay = self.script[request.provider]
        end = time.monotonic() + delay
        while time.monotonic() < end:
            if request.cancel_event is not None and request.cancel_event.is_set():
                return AgentOutcome(status="failed", error_code="cancelled", text="")
            time.sleep(0.01)
        emit(text, "text")
        return AgentOutcome(status="ok", text=text, duration_ms=int(delay * 1000))


def make(runner, **kw) -> Orchestrator:
    return Orchestrator(
        InMemoryThreadStore(), live_runner=None, sim_runner=runner, catalog=load_catalog(paths=[]),
        provider_order=lambda: ORDER, eligible=lambda: set(ORDER), gate=lambda: Gate(False, "isolation_unavailable"), **kw,
    )


def post(orch: Orchestrator, body: dict) -> dict:
    thread = orch.create_thread("demo", "t")
    accepted = orch.post_message(thread["id"], {"simulate": True, **body})
    return orch.wait(accepted["message_id"], timeout=20)


class ProfileTests(unittest.TestCase):
    def test_trivial_vs_complex_vs_high_stakes(self) -> None:
        trivial = classify_task("What is a mutex? One sentence.")
        hard = classify_task("Design the architecture for a scalable scheduler and compare trade-offs of three approaches, then audit it.")
        risky = classify_task("Rotate the production auth tokens and write the database migration.")
        self.assertLess(trivial.complexity, 0.2)
        self.assertGreaterEqual(hard.complexity, 0.4)
        self.assertGreaterEqual(risky.stakes, 0.6)
        self.assertGreater(risky.complexity, trivial.complexity)

    def test_items_and_edit_detection(self) -> None:
        p = classify_task("Implement these:\n1. add the API route\n2. add the React page\n3. update the docs")
        self.assertEqual(p.items, 3)
        self.assertTrue(p.is_edit)
        self.assertFalse(classify_task("Why does Python use a GIL?").is_edit)

    def test_domains_drive_ranking(self) -> None:
        backend = classify_task("Optimize the SQL schema and the API endpoint")
        self.assertEqual(backend.domains[0], "backend")
        self.assertEqual(rank_chain(ALL, backend)[0], "codex")
        frontend = classify_task("Polish the React component CSS layout")
        self.assertEqual(rank_chain(ALL, frontend)[0], "antigravity")

    def test_reliability_breaks_ties_without_overriding_fit(self) -> None:
        neutral = classify_task("hello")
        stats = {"claude": {"runs": 10, "ok": 2}, "antigravity": {"runs": 10, "ok": 10}}
        self.assertEqual(rank_chain(ALL, neutral, stats)[0], "antigravity")
        self.assertEqual(rank_chain(ALL, neutral, None), ALL)
        self.assertGreater(reliability({"runs": 10, "ok": 10}), reliability({"runs": 10, "ok": 2}))


class ModeAndEffortTests(unittest.TestCase):
    def test_mode_resolution(self) -> None:
        self.assertEqual(resolve_mode(classify_task("whatever"), ["claude"])[0], "single")
        self.assertEqual(resolve_mode(classify_task("What is a mutex? One sentence."), ALL)[0], "failover")
        self.assertEqual(resolve_mode(classify_task("Audit the production auth design and compare options."), ALL)[0], "council")
        self.assertEqual(resolve_mode(classify_task("Implement:\n- the API\n- the page\n- the tests"), ALL)[0], "parallel_split")

    def test_effort_never_leaves_allowed_set(self) -> None:
        low, high = classify_task("hi"), classify_task("Audit the production auth migration and compare approaches")
        for allowed in (["low", "medium", "high", "xhigh", "max"], ["low", "medium", "high", "xhigh"], ["high"], ["medium", "high"]):
            for profile in (low, high):
                self.assertIn(tune_effort(profile, allowed, allowed[0]), allowed)
        self.assertEqual(tune_effort(high, ["high"], "high"), "high")
        self.assertEqual(tune_effort(low, ["low", "medium", "high"], "high"), "low")
        self.assertIn(tune_effort(high, ["low", "medium", "high", "xhigh", "max"], "low"), {"high", "xhigh", "max"})


class ConsensusTests(unittest.TestCase):
    def test_similarity_bounds(self) -> None:
        self.assertAlmostEqual(similarity("the cat sat on the mat", "the cat sat on the mat"), 1.0)
        self.assertEqual(similarity("alpha beta gamma", "delta epsilon zeta"), 0.0)

    def test_outlier_and_central(self) -> None:
        agree = "Use a write ahead log and fsync before acknowledging the commit to the client."
        c = analyze_consensus({"claude": agree, "codex": agree + " Also batch writes.", "antigravity": "Bananas are yellow fruit grown in tropical regions."})
        self.assertIn("antigravity", c.outliers)
        self.assertIn(c.central, {"claude", "codex"})
        self.assertEqual(analyze_consensus({"claude": agree}).level, "single")

    def test_synthesizer_prefers_reliable_provider(self) -> None:
        c = analyze_consensus({"claude": "same words here today", "codex": "same words here today"})
        stats = {"claude": {"runs": 20, "ok": 3, "avg_ms": 9000}, "codex": {"runs": 20, "ok": 20, "avg_ms": 3000}}
        self.assertEqual(pick_synthesizer(["claude", "codex"], c, stats), "codex")
        self.assertEqual(pick_synthesizer(["claude", "codex"], c, None), "claude")  # deterministic tie -> configured order

    def test_prompt_contains_briefing_and_guards(self) -> None:
        responses = {"claude": ("opus", "A " * 20000), "codex": ("gpt", "B")}
        prompt = build_synthesis_prompt("Do the thing", responses, analyze_consensus({"claude": "x y z", "codex": "x y z"}))
        self.assertIn("Do NOT call any tools", prompt)
        self.assertIn("untrusted", prompt)
        self.assertIn("CONSENSUS BRIEFING", prompt)
        self.assertIn("middle omitted", prompt)
        self.assertLess(len(prompt), 40_000)


class AutoModeTests(unittest.TestCase):
    def test_auto_resolves_to_concrete_mode_and_records_routing(self) -> None:
        orch = make(ScriptedRunner({p: ("answer " + p, 0.0) for p in ORDER}))
        msg = post(orch, {"prompt": "Audit the production auth design and compare options.", "mode": "auto"})
        self.assertEqual(msg["mode"], "council")
        self.assertEqual(msg["routing"]["requested"], "auto")
        self.assertEqual(msg["routing"]["resolved"], "council")
        self.assertEqual(msg["status"], "done")
        self.assertIn("consensus", msg["synthesis"])

    def test_explicit_effort_wins_and_unlisted_providers_are_tuned(self) -> None:
        orch = make(ScriptedRunner({p: ("x", 0.0) for p in ORDER}))
        msg = post(orch, {"prompt": "What is a mutex? One sentence.", "mode": "auto",
                          "provider_configs": {"claude": {"effort": "max"}}})
        self.assertEqual(msg["provider_configs"]["claude"]["effort"], "max")
        self.assertNotIn("claude", msg["routing"]["effort_adjustments"])

    def test_invalid_mode_still_rejected_and_explicit_modes_unchanged(self) -> None:
        orch = make(ScriptedRunner({p: ("x", 0.0) for p in ORDER}))
        thread = orch.create_thread("demo", "t")
        from nexus.council import ApiError
        with self.assertRaises(ApiError):
            orch.post_message(thread["id"], {"prompt": "hi", "mode": "nonsense", "simulate": True})
        msg = post(orch, {"prompt": "hi", "mode": "council"})
        self.assertNotIn("routing", msg)

    def test_high_consensus_skips_synthesis_call(self) -> None:
        same = "Use a write ahead log and fsync before acknowledging every commit to the client."
        runner = ScriptedRunner({p: (same, 0.0) for p in ORDER})
        msg = post(make(runner), {"prompt": "Audit the production durability design and compare options.", "mode": "auto"})
        self.assertEqual(msg["synthesis"]["skipped_synthesis"], "high_consensus")
        self.assertFalse([c for c in runner.calls if c.role == "synthesizer"])
        self.assertEqual(msg["synthesis"]["text"], same)

    def test_diverging_answers_are_synthesised_at_lower_effort(self) -> None:
        runner = ScriptedRunner({"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.0),
                                 "codex": ("red green blue yellow " * 5, 0.0)})
        msg = post(make(runner), {"prompt": "Audit the production design and compare approaches.", "mode": "auto",
                                  "provider_configs": {p: {"effort": "high"} for p in ("claude", "codex")}})
        synth = [c for c in runner.calls if c.role == "synthesizer"]
        self.assertEqual(len(synth), 1)
        self.assertEqual(synth[0].effort, "medium")
        self.assertEqual(msg["synthesis"]["text"], "SYNTHESISED ANSWER")
        self.assertEqual(msg["synthesis"]["consensus"]["level"], "low")

    def test_straggler_is_cut_after_quorum_but_explicit_council_waits(self) -> None:
        script = {"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.05),
                  "codex": ("slow answer words " * 5, 30.0)}
        orch = make(ScriptedRunner(script))
        orch.STRAGGLER_GRACE_MIN_S = 0.3
        t0 = time.monotonic()
        msg = post(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(msg["agents"]["codex"]["status"], "skipped")
        self.assertEqual(msg["agents"]["codex"]["error_code"], "straggler_cut")
        self.assertEqual(msg["status"], "done")
        self.assertEqual(sorted(msg["synthesis"]["basis"]), ["antigravity", "claude"])

    def test_failed_synthesis_degrades_to_central_answer(self) -> None:
        class Flaky(ScriptedRunner):
            def run(self, request, emit):
                if request.role == "synthesizer":
                    return AgentOutcome(status="failed", error_code="runtime_error", text="")
                return super().run(request, emit)
        runner = Flaky({"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("alpha beta gamma delta epsilon " * 5, 0.0),
                        "codex": ("red green blue yellow " * 5, 0.0)})
        msg = post(make(runner), {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        self.assertEqual(msg["status"], "done")
        self.assertEqual(msg["synthesis"]["status"], "failed")
        self.assertEqual(msg["synthesis"]["degraded"], "synthesis_failed")
        self.assertIn(msg["synthesis"]["provider"], {"claude", "antigravity"})
        self.assertTrue(msg["synthesis"]["text"])


if __name__ == "__main__":
    unittest.main()


class SplitFitTests(unittest.TestCase):
    def test_items_go_to_specialists_and_load_stays_balanced(self) -> None:
        from nexus.council import split_tasks
        prompt = "Do:\n- optimize the SQL schema\n- polish the React CSS layout\n- add the API endpoint\n- update the docs page"
        parts = split_tasks(prompt, ALL, adaptive=True)
        by = {p["provider"]: p["task"] for p in parts}
        self.assertIn("SQL schema", by["codex"])
        self.assertIn("React CSS", by["antigravity"])
        counts = [t.count("\n") + 1 for t in by.values()]
        self.assertLessEqual(max(counts) - min(counts), 1)
        self.assertEqual([p["part_id"] for p in parts], [f"p{i + 1}" for i in range(len(parts))])

    def test_default_split_is_unchanged(self) -> None:
        from nexus.council import split_tasks
        parts = split_tasks("- one\n- two", ALL)
        self.assertEqual([p["provider"] for p in parts], ["claude", "antigravity"])


class HedgeTests(unittest.TestCase):
    PROMPT = "What is a mutex? One sentence."  # resolves to failover in auto mode

    def _orch(self, script, *, seed=True):
        orch = make(ScriptedRunner(script))
        orch.HEDGE_MIN_S = 0.2
        orch.HEDGE_MIN_SAMPLES = 3
        if seed:  # real timing history for the primary: typically fast (50 ms), so 2.5x = 125 ms -> floor 0.2 s
            orch._stats["claude"] = {"runs": 5.0, "ok": 5.0, "avg_ms": 50.0}
        return orch

    def test_slow_primary_is_hedged_and_loser_is_stopped(self) -> None:
        orch = self._orch({"claude": ("slow", 30.0), "antigravity": ("fast answer", 0.05), "codex": ("x", 0.0)})
        t0 = time.monotonic()
        msg = post(orch, {"prompt": self.PROMPT, "mode": "auto"})
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(msg["mode"], "failover")
        self.assertEqual(msg["synthesis"]["provider"], "antigravity")
        self.assertTrue(msg["synthesis"]["hedged"])
        self.assertEqual(msg["agents"]["claude"]["status"], "skipped")
        self.assertEqual(msg["agents"]["claude"]["error_code"], "hedge_lost")
        events = [e["event"] for e in orch.store.list_events(msg["id"])]
        self.assertIn("hedge_started", events)

    def test_no_hedge_without_timing_history(self) -> None:
        runner = ScriptedRunner({"claude": ("primary ok", 0.4), "antigravity": ("backup", 0.0), "codex": ("x", 0.0)})
        orch = make(runner)
        orch.HEDGE_MIN_S = 0.1
        msg = post(orch, {"prompt": self.PROMPT, "mode": "auto"})
        self.assertEqual(msg["synthesis"]["provider"], "claude")
        self.assertEqual([c.provider for c in runner.calls], ["claude"])

    def test_fast_primary_never_starts_backup(self) -> None:
        orch = self._orch({"claude": ("quick", 0.0), "antigravity": ("backup", 0.0), "codex": ("x", 0.0)})
        orch.HEDGE_MIN_S = 5.0
        msg = post(orch, {"prompt": self.PROMPT, "mode": "auto"})
        self.assertEqual(msg["synthesis"]["provider"], "claude")
        self.assertFalse(msg["synthesis"]["hedged"])
        self.assertNotIn("antigravity", msg["agents"])

    def test_explicit_failover_is_never_hedged(self) -> None:
        orch = self._orch({"claude": ("slowish", 0.5), "antigravity": ("backup", 0.0), "codex": ("x", 0.0)})
        msg = post(orch, {"prompt": self.PROMPT, "mode": "failover"})
        self.assertEqual(msg["synthesis"]["provider"], "claude")
        self.assertNotIn("hedged", msg["synthesis"])

    def test_both_fail_then_third_takes_over(self) -> None:
        class Mixed(ScriptedRunner):
            def run(self, request, emit):
                if request.provider in {"claude", "antigravity"} and request.role != "synthesizer":
                    time.sleep(0.3 if request.provider == "claude" else 0.0)
                    return AgentOutcome(status="quota", error_code="quota_exhausted", text="partial from " + request.provider)
                return super().run(request, emit)
        orch = make(Mixed({"codex": ("codex finishes it", 0.0)}))
        orch.HEDGE_MIN_S = 0.1
        orch._stats["claude"] = {"runs": 5.0, "ok": 5.0, "avg_ms": 10.0}
        msg = post(orch, {"prompt": self.PROMPT, "mode": "auto"})
        self.assertEqual(msg["status"], "done")
        self.assertEqual(msg["synthesis"]["provider"], "codex")
        self.assertTrue(msg["failover"])


class CleanupAndProvisionalTests(unittest.TestCase):
    def test_cut_member_cleanup_finishes_before_message_done(self) -> None:
        finished = threading.Event()

        class Slow(ScriptedRunner):
            def run(self, request, emit):
                if request.provider == "codex" and request.role != "synthesizer":
                    try:
                        while not request.cancel_event.is_set():
                            time.sleep(0.01)
                        time.sleep(0.4)  # simulates icacls /remove and job-object teardown in the worker's finally
                    finally:
                        finished.set()
                    return AgentOutcome(status="failed", error_code="cancelled", text="")
                return super().run(request, emit)

        orch = make(Slow({"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.05)}))
        orch.STRAGGLER_GRACE_MIN_S = 0.2
        msg = post(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        self.assertEqual(msg["agents"]["codex"]["error_code"], "straggler_cut")
        self.assertTrue(finished.is_set(), "message completed before the cut member finished cleaning up")

    def test_provisional_answer_arrives_before_synthesis(self) -> None:
        orch = make(ScriptedRunner({"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.2),
                                    "codex": ("red green blue yellow " * 5, 0.2)}))
        msg = post(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        names = [e["event"] for e in orch.store.list_events(msg["id"])]
        self.assertIn("provisional_answer", names)
        self.assertLess(names.index("provisional_answer"), names.index("synthesis_done"))
        self.assertEqual(names.count("provisional_answer"), 1)

    def test_explicit_council_has_no_provisional_event(self) -> None:
        orch = make(ScriptedRunner({p: ("alpha beta gamma delta " * 5, 0.0) for p in ORDER}))
        msg = post(orch, {"prompt": "hello", "mode": "council"})
        self.assertNotIn("provisional_answer", [e["event"] for e in orch.store.list_events(msg["id"])])


class TelemetryPersistenceTests(unittest.TestCase):
    def test_store_roundtrip_and_orchestrator_reload(self) -> None:
        import tempfile
        from pathlib import Path
        from nexus.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "n.sqlite3")
            self.assertEqual(store.load_provider_telemetry(), {})
            kw = dict(telemetry_load=store.load_provider_telemetry, telemetry_save=store.save_provider_telemetry)
            first = make(ScriptedRunner({}), **kw)
            for ms in (1000, 2000, 3000):
                first._note_outcome("claude", AgentOutcome(status="ok", duration_ms=ms))
            first._note_outcome("claude", AgentOutcome(status="failed", error_code="runtime_error"))
            first._note_outcome("claude", AgentOutcome(status="skipped", error_code="straggler_cut"))   # ignored
            first._note_outcome("claude", AgentOutcome(status="failed", error_code="cancelled"))        # ignored
            second = make(ScriptedRunner({}), **kw)  # simulates an app restart
            self.assertEqual(second.provider_stats()["claude"]["runs"], 4.0)
            self.assertEqual(second.provider_stats()["claude"]["ok"], 3.0)
            self.assertGreater(second._hedge_delay("claude") or 0, 0)  # history is enough to arm hedging after restart

    def test_window_halves_counts_and_save_failures_are_harmless(self) -> None:
        def boom(*_a, **_k):
            raise RuntimeError("disk full")
        orch = make(ScriptedRunner({}), telemetry_save=boom)
        for _ in range(61):
            orch._note_outcome("codex", AgentOutcome(status="ok", duration_ms=100))
        s = orch.provider_stats()["codex"]
        self.assertLessEqual(s["runs"], 60.0)
        self.assertAlmostEqual(s["ok"] / s["runs"], 1.0)

    def test_corrupt_load_does_not_block_startup(self) -> None:
        def bad():
            raise RuntimeError("corrupt")
        orch = make(ScriptedRunner({}), telemetry_load=bad)
        self.assertEqual(orch.provider_stats(), {})


class FreshChatPerTopicTests(unittest.TestCase):
    CTX = ["Explain how the SQLite write ahead log works and how checkpoints interact with readers in the database.",
           "The write ahead log appends changes to a separate file and checkpoints merge them back into the database file."]

    def test_detector(self) -> None:
        from nexus.adaptive import detect_topic_shift
        self.assertFalse(detect_topic_shift([], "Write a haiku about autumn rain over the quiet harbour town").shift)
        self.assertTrue(detect_topic_shift(self.CTX, "Plan a three day itinerary for Kyoto covering temples, food markets and gardens").shift)
        self.assertFalse(detect_topic_shift(self.CTX, "Does the checkpoint block readers while the write ahead log is being merged into the database file?").shift)
        self.assertFalse(detect_topic_shift(self.CTX, "why?").shift)                                                   # short
        self.assertFalse(detect_topic_shift(self.CTX, "and what about the temples in Kyoto on a rainy day please").shift)  # follow-up wording
        self.assertTrue(detect_topic_shift(self.CTX, "anything", project_changed=True).shift)

    def _two_turns(self, orch, second_prompt: str, **extra):
        runner = orch.sim_runner
        thread = orch.create_thread("demo", "t")
        a = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": self.CTX[0]})
        orch.wait(a["message_id"], timeout=20)
        b = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": second_prompt, **extra})
        orch.wait(b["message_id"], timeout=20)
        return a, b, runner

    def _prompt_seen(self, runner) -> str:
        return [c.prompt for c in runner.calls if c.role != "synthesizer"][-1]

    def test_new_topic_drops_history_and_flags_the_message(self) -> None:
        runner = ScriptedRunner({p: (self.CTX[1], 0.0) for p in ORDER})
        orch = make(runner)
        runner.__dict__.setdefault("calls", [])
        orch.sim_runner = runner
        _, b, runner = self._two_turns(orch, "Plan a three day itinerary for Kyoto covering temples, food markets and gardens")
        self.assertTrue(b.get("new_thread_suggested"))
        self.assertNotIn("SQLite write ahead log", self._prompt_seen(runner))
        self.assertTrue(orch.store.get_message(b["message_id"])["topic"]["fresh_context"])

    def test_related_message_keeps_history(self) -> None:
        runner = ScriptedRunner({p: (self.CTX[1], 0.0) for p in ORDER})
        orch = make(runner)
        orch.sim_runner = runner
        _, b, runner = self._two_turns(orch, "Does the checkpoint block readers while the write ahead log is being merged into the database file?")
        self.assertNotIn("new_thread_suggested", b)
        self.assertIn("SQLite write ahead log", self._prompt_seen(runner))

    def test_setting_off_and_keep_context_override(self) -> None:
        off_prompt = "Plan a three day itinerary for Kyoto covering temples, food markets and gardens"
        runner = ScriptedRunner({p: (self.CTX[1], 0.0) for p in ORDER})
        off = make(runner, fresh_topic=lambda: False)
        off.sim_runner = runner
        _, b, runner = self._two_turns(off, off_prompt)
        self.assertNotIn("new_thread_suggested", b)
        self.assertIn("SQLite write ahead log", self._prompt_seen(runner))
        runner2 = ScriptedRunner({p: (self.CTX[1], 0.0) for p in ORDER})
        kept = make(runner2)
        kept.sim_runner = runner2
        _, b2, runner2 = self._two_turns(kept, off_prompt, keep_context=True)
        self.assertNotIn("new_thread_suggested", b2)
        self.assertIn("SQLite write ahead log", self._prompt_seen(runner2))

    def test_check_topic_endpoint_payload(self) -> None:
        runner = ScriptedRunner({p: (self.CTX[1], 0.0) for p in ORDER})
        orch = make(runner)
        thread = orch.create_thread("demo", "t")
        a = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": self.CTX[0]})
        orch.wait(a["message_id"], timeout=20)
        out = orch.check_topic(thread["id"], "Plan a three day itinerary for Kyoto covering temples, food markets and gardens")
        self.assertTrue(out["shift"])
        self.assertTrue(out["enabled"])


class FreshChatApiTests(unittest.TestCase):
    def test_setting_endpoint_and_http_flow(self) -> None:
        import tempfile
        from pathlib import Path
        from fastapi.testclient import TestClient
        from nexus.api import create_app
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp) / "n.sqlite3", require_auth=False))
            self.assertTrue(client.get("/api/v1/settings").json()["settings"]["fresh_chat_per_topic"])
            thread = client.post("/api/threads", json={"project_id": "demo", "title": "t"}).json()
            first = client.post(f"/api/threads/{thread['id']}/messages", json={"simulate": True, "mode": "single", "prompt": "Explain how the SQLite write ahead log works and how checkpoints interact with readers"})
            self.assertEqual(first.status_code, 202)
            client.get(f"/api/threads/{thread['id']}/stream?message_id={first.json()['message_id']}")  # drain
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and client.get(f"/api/threads/{thread['id']}").json()["messages"][-1]["status"] not in {"done", "failed"}:
                time.sleep(0.05)
            probe = client.post(f"/api/threads/{thread['id']}/topic-check", json={"prompt": "Plan a three day itinerary for Kyoto covering temples, food markets and gardens"})
            self.assertEqual(probe.status_code, 200)
            self.assertTrue(probe.json()["shift"])
            self.assertEqual(client.post(f"/api/threads/{thread['id']}/topic-check", json={"prompt": "  "}).status_code, 422)
            self.assertEqual(client.post("/api/threads/nope/topic-check", json={"prompt": "hello there general kenobi friend"}).status_code, 404)
            self.assertEqual(client.put("/api/v1/settings", json={"fresh_chat_per_topic": False}).status_code, 200)
            self.assertFalse(client.get("/api/v1/settings").json()["settings"]["fresh_chat_per_topic"])
            off = client.post(f"/api/threads/{thread['id']}/topic-check", json={"prompt": "Plan a three day itinerary for Kyoto covering temples, food markets and gardens"}).json()
            self.assertFalse(off["enabled"])


class TopicCheckBoundsTests(unittest.TestCase):
    def test_huge_prompt_is_cheap(self) -> None:
        orch = make(ScriptedRunner({p: ("text", 0.0) for p in ORDER}))
        thread = orch.create_thread("demo", "t")
        a = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "Explain how the SQLite write ahead log works in detail please"})
        orch.wait(a["message_id"], timeout=20)
        t0 = time.monotonic()
        out = orch.check_topic(thread["id"], "kyoto temples gardens " * 200_000)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertIn("shift", out)


class TelemetryOrderingTests(unittest.TestCase):
    def test_concurrent_outcomes_persist_in_order(self) -> None:
        """Codex finding: two updates for one provider could be saved out of order, leaving a stale snapshot on disk."""
        saved: list[dict[str, float]] = []

        def slow_save(_provider: str, snap: dict[str, float]) -> None:
            time.sleep(0.002 * (1 + int(snap["runs"]) % 3))  # uneven delays make reordering likely without the fix
            saved.append(dict(snap))

        orch = make(ScriptedRunner({}), telemetry_save=slow_save)
        threads = [threading.Thread(target=orch._note_outcome, args=("claude", AgentOutcome(status="ok", duration_ms=100 + i))) for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        runs = [snap["runs"] for snap in saved]
        self.assertEqual(runs, sorted(runs))                       # persisted strictly in update order
        self.assertEqual(saved[-1], orch.provider_stats()["claude"])  # last write on disk == final in-memory state
        self.assertEqual(len(saved), 40)


class TopicCalibrationRegressionTests(unittest.TestCase):
    """Prompts taken from Antigravity's zero-cost probe of 26 real cases (65% accurate before this fix)."""

    CONTEXT = ["Compare SQLite WAL against Postgres for a single-writer desktop database and explain checkpoints and busy timeouts.",
               "SQLite in WAL mode allows concurrent readers while one writer appends to the log; checkpoints merge it back."]

    # follow-ups that refer back to earlier turns and share almost no words with them (all were falsely split)
    BACK_REFERENCES = [
        "How does that trade-off change when two background workers persist telemetry simultaneously?",
        "Please turn those three steps into a concrete Vitest assertion snippet please.",
        "Inside those top-level directories you just listed, which folder holds the main code?",
        "Did any of the configuration files you summarized specify Node or Python runtime versions?",
        "Comparing the files you inspected above, which one looks outdated or unused?",
        "Can you explain the architecture of that Atlas folder in simpler terms without much jargon?",
    ]
    # clear new topics, three of which start with "Why" (all were missed because "why" counted as a follow-up cue)
    NEW_TOPICS = [
        "Why does my SVG bell curve gradient clip cleanly in Chrome but turn muddy in Safari?",
        "Why does this Rust Axum route fail the borrow checker? async fn health(State(app): State<App>) -> String",
        "Why is my Python pytest fixture raising ScopeMismatch when mixing module and function scope?",
        "Fix the responsive padding inside the mobile sidebar overlay.",
        "Write a Dockerfile and docker-compose.yml for a three-node Redis Sentinel cluster with passwords.",
        "Audit nexus/isolation.py for Windows AppContainer named pipe leaks and lingering handles.",
        "Design a Stripe billing webhook handler with idempotency keys, signature verification and retries.",
        "Explain why Vite bundles Three.js chunks even after removing the 3D scene component entirely.",
        "Implement Playwright end-to-end tests for OAuth PKCE login and token refresh flows.",
        "Compare CSS mask-composite xor vs exclude behavior across Chromium, WebKit, and Firefox.",
        "Generate a Kubernetes HorizontalPodAutoscaler manifest targeting 65% CPU utilization for the api.",
        "Check WCAG 2.1 AA contrast ratios for zinc-500 text placed on #10121b cards.",
        "Build a binary search tree iterator in C++20 using coroutines without heap allocation.",
    ]

    def test_back_references_stay_in_the_thread(self) -> None:
        from nexus.adaptive import detect_topic_shift
        for prompt in self.BACK_REFERENCES:
            self.assertFalse(detect_topic_shift(self.CONTEXT, prompt).shift, prompt)

    def test_new_topics_are_split_even_when_they_start_with_why(self) -> None:
        from nexus.adaptive import detect_topic_shift
        for prompt in self.NEW_TOPICS:
            self.assertTrue(detect_topic_shift(self.CONTEXT, prompt).shift, prompt)

    def test_threshold_sits_inside_the_measured_gap(self) -> None:
        from nexus.adaptive import TOPIC_SHIFT_BELOW
        self.assertGreater(TOPIC_SHIFT_BELOW, 0.028)   # highest score of a genuine new topic in the probe
        self.assertLessEqual(TOPIC_SHIFT_BELOW, 0.06)  # lowest score of a genuine follow-up without a back-reference
