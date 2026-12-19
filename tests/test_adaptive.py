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
