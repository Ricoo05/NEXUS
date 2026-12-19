"""Findings from Codex's review: loopback guard, topic-history boundary, honest cleanup after a worker outlives the join timeout."""
from __future__ import annotations

import asyncio
import concurrent.futures
import tempfile
import threading
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from nexus.api import create_app
from nexus.council import AgentOutcome, ApiError
from nexus.localguard import LocalGuard, host_allowed, origin_allowed
from tests.test_adaptive import ORDER, ScriptedRunner, make, post


class GuardUnitTests(unittest.TestCase):
    def test_host_allowlist(self) -> None:
        for ok in ("127.0.0.1:8765", "localhost", "localhost:5173", "[::1]:8765", "LOCALHOST:1", "testserver"):
            self.assertTrue(host_allowed(ok), ok)
        for bad in ("", "evil.example", "evil.example:8765", "127.0.0.1.evil.example", "localhost.evil.example:80", "10.0.0.5:8765"):
            self.assertFalse(host_allowed(bad), bad)

    def test_origin_allowlist(self) -> None:
        for ok in ("http://127.0.0.1:8765", "http://localhost:5173", "http://127.0.0.1:8777", "tauri://localhost", "http://tauri.localhost"):
            self.assertTrue(origin_allowed(ok), ok)
        for bad in ("null", "https://evil.example", "http://127.0.0.1.evil.example", "http://localhost.evil.example:8765", "file://", ""):
            self.assertFalse(origin_allowed(bad), bad)


class GuardHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.tmp.name) / "n.sqlite3", require_auth=False))
        self.thread = self.client.post("/api/threads", json={"project_id": "demo", "title": "t"}).json()["id"]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_foreign_host_is_rejected_everywhere(self) -> None:
        self.assertEqual(self.client.get("/health", headers={"Host": "evil.example"}).status_code, 400)
        self.assertEqual(self.client.get("/api/threads", headers={"Host": "rebind.evil.example:8765"}).status_code, 400)
        self.assertEqual(self.client.get("/health", headers={"Host": "127.0.0.1:8765"}).status_code, 200)

    def test_cross_site_post_is_rejected_but_same_origin_works(self) -> None:
        body = {"prompt": "Plan a three day itinerary for Kyoto covering temples and gardens"}
        evil = self.client.post(f"/api/threads/{self.thread}/topic-check", json=body, headers={"Origin": "https://evil.example"})
        self.assertEqual(evil.status_code, 403)
        null = self.client.post(f"/api/threads/{self.thread}/topic-check", json=body, headers={"Origin": "null"})
        self.assertEqual(null.status_code, 403)
        ok = self.client.post(f"/api/threads/{self.thread}/topic-check", json=body, headers={"Origin": "http://127.0.0.1:8765"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.client.get("/api/threads", headers={"Origin": "https://evil.example"}).status_code, 200)  # reads are not state changes

    def test_oversized_bodies_are_rejected(self) -> None:
        big = "x" * (2 * 1024 * 1024)
        r = self.client.post(f"/api/threads/{self.thread}/topic-check", json={"prompt": big})
        self.assertEqual(r.status_code, 413)

    def test_chunked_body_without_length_is_capped(self) -> None:
        def gen():
            for _ in range(40):
                yield b"a" * 65536
        r = self.client.post(f"/api/threads/{self.thread}/topic-check", content=gen(), headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 413)

    def test_topic_check_input_validation(self) -> None:
        url = f"/api/threads/{self.thread}/topic-check"
        self.assertEqual(self.client.post(url, json={"prompt": "x" * 70_000}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"prompt": "valid prompt about kyoto temples and gardens", "project_id": {"a": 1}}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"prompt": "valid prompt about kyoto temples and gardens", "project_id": "p" * 201}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"prompt": 5}).status_code, 422)

    def test_guard_lets_websocket_and_lifespan_through_untouched(self) -> None:
        seen: list[str] = []

        async def inner(scope, receive, send):
            seen.append(scope["type"])

        guard = LocalGuard(inner)
        asyncio.run(guard({"type": "lifespan"}, None, None))
        self.assertEqual(seen, ["lifespan"])


class TopicRunner(ScriptedRunner):
    """Answers on-topic, so the detector sees realistic conversation text (the answer follows the question being asked)."""

    SQLITE = "The write ahead log appends changes to a separate file and checkpoints merge them back into the database file."
    KYOTO = "Day one: wander the temples and gardens of Kyoto, then browse the food markets in the evening."

    def run(self, request, emit):
        if request.role == "synthesizer":
            return super().run(request, emit)
        with self._lock:
            self.calls.append(request)
        text = self.KYOTO if "Kyoto" in request.prompt[-400:] else self.SQLITE
        emit(text, "text")
        return AgentOutcome(status="ok", text=text, duration_ms=1)


class TopicBoundaryTests(unittest.TestCase):
    def test_old_topic_does_not_return_on_a_later_follow_up(self) -> None:
        runner = TopicRunner({})
        orch = make(runner)
        thread = orch.create_thread("demo", "t")

        def send(prompt: str):
            accepted = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": prompt})
            return accepted, orch.wait(accepted["message_id"], timeout=20)

        send("Explain how the SQLite write ahead log works and how checkpoints interact with readers in the database")
        a2, _ = send("Plan a three day itinerary for Kyoto covering temples, food markets and gardens")
        self.assertTrue(a2.get("new_thread_suggested"))
        a3, _ = send("Which temples in Kyoto are best on the first day alongside the gardens and food markets?")
        self.assertNotIn("new_thread_suggested", a3)           # a genuine follow-up of the Kyoto topic
        last = [c.prompt for c in runner.calls if c.role != "synthesizer"][-1]
        self.assertIn("Kyoto", last)                            # keeps the new topic's context
        self.assertNotIn("SQLite", last)                        # but never drags the old topic back

    def test_boundary_ignored_when_the_feature_is_off(self) -> None:
        runner = TopicRunner({})
        orch = make(runner)
        thread = orch.create_thread("demo", "t")
        orch.fresh_topic = lambda: True
        first = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "Explain how the SQLite write ahead log works and how checkpoints interact with readers in the database"})
        orch.wait(first["message_id"], timeout=20)
        second = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "Plan a three day itinerary for Kyoto covering temples, food markets and gardens"})
        orch.wait(second["message_id"], timeout=20)
        orch.fresh_topic = lambda: False                         # user switches the feature off: full history again
        third = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "Summarise everything we discussed in this conversation please"})
        orch.wait(third["message_id"], timeout=20)
        last = [c.prompt for c in runner.calls if c.role != "synthesizer"][-1]
        self.assertIn("SQLite", last)


class CleanupQuarantineTests(unittest.TestCase):
    def test_join_reports_unfinished_and_quarantine_lifts_itself(self) -> None:
        orch = make(ScriptedRunner({}))
        thread = orch.create_thread("demo", "t")
        straggler: concurrent.futures.Future = concurrent.futures.Future()
        orch._cut_futures["msg_x"] = [straggler]
        pending = orch._join_cut("msg_x", timeout=0.05)
        self.assertEqual(pending, [straggler])
        orch._quarantine_until_done("demo", pending)
        with self.assertRaises(ApiError) as ctx:                 # live run in the same project is refused while it is still exiting
            orch.post_message(thread["id"], {"mode": "single", "prompt": "do something real now please"})
        self.assertEqual((ctx.exception.status, ctx.exception.payload["error"]), (409, "cleanup_pending"))
        simulated = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "simulated runs never touch the project"})
        orch.wait(simulated["message_id"], timeout=20)           # simulations are not blocked
        straggler.set_result(None)                               # the worker finally exits
        self.assertEqual(orch._quarantine, {})
        with self.assertRaises(ApiError) as ctx2:                # no longer cleanup_pending (fail-closed dispatch gate answers instead)
            orch.post_message(thread["id"], {"mode": "single", "prompt": "do something real now please"})
        self.assertNotEqual(ctx2.exception.payload["error"], "cleanup_pending")

    def test_run_that_outlives_the_join_timeout_is_marked_incomplete(self) -> None:
        release = threading.Event()

        class Stuck(ScriptedRunner):
            def run(self, request, emit):
                if request.provider == "codex" and request.role != "synthesizer":
                    while not request.cancel_event.is_set():
                        time.sleep(0.01)
                    release.wait(5)                              # cancelled, but its cleanup hangs
                    return AgentOutcome(status="failed", error_code="cancelled", text="")
                return super().run(request, emit)

        orch = make(Stuck({"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.05)}))
        orch.STRAGGLER_GRACE_MIN_S = 0.2
        orch.JOIN_CUT_TIMEOUT_S = 0.3
        try:
            msg = post(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
            self.assertEqual(msg["cleanup"]["status"], "incomplete")
            self.assertIn("cleanup_incomplete", [e["event"] for e in orch.store.list_events(msg["id"])])
            self.assertIn("demo", orch._quarantine)
        finally:
            release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and orch._quarantine:
            time.sleep(0.02)
        self.assertEqual(orch._quarantine, {})


if __name__ == "__main__":
    unittest.main()


def make_live(runner):
    """An orchestrator whose messages are NOT simulated (dispatch gate ready), so teardown failures count."""
    from nexus.council import Gate, InMemoryThreadStore, Orchestrator
    from nexus.model_catalog import load_catalog
    return Orchestrator(InMemoryThreadStore(), live_runner=runner, sim_runner=runner, catalog=load_catalog(paths=[]),
                        provider_order=lambda: ORDER, eligible=lambda: set(ORDER), gate=lambda: Gate(True, ""))


def post_live(orch, body):
    thread = orch.create_thread("demo", "t")
    accepted = orch.post_message(thread["id"], body)
    return thread, orch.wait(accepted["message_id"], timeout=20)


class FailedTeardownTests(unittest.TestCase):
    """Codex: a failed teardown must not be muted as an ordinary cut outcome; the project fails closed until an operator clears it."""

    class RaisingOnCancel(ScriptedRunner):
        def __init__(self, script, exc):
            super().__init__(script)
            self.exc = exc

        def run(self, request, emit):
            if request.provider == "codex" and request.role != "synthesizer":
                while not request.cancel_event.is_set():
                    time.sleep(0.01)
                raise self.exc  # the isolation layer raises when ACL revocation / job draining fails
            return super().run(request, emit)

    SCRIPT = {"claude": ("alpha beta gamma delta " * 5, 0.0), "antigravity": ("one two three four " * 5, 0.05)}

    def _cut_run(self, exc):
        orch = make_live(self.RaisingOnCancel(self.SCRIPT, exc))
        orch.STRAGGLER_GRACE_MIN_S = 0.2
        thread, msg = post_live(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        return orch, thread, msg

    def test_failed_acl_revocation_on_a_cut_worker_quarantines_the_project(self) -> None:
        orch, thread, msg = self._cut_run(PermissionError("AppContainer access remains after revocation"))
        self.assertEqual(msg["agents"]["codex"]["error_code"], "straggler_cut")            # still reported neutrally to the user
        self.assertEqual(msg["cleanup"]["status"], "failed")                                # but the failure is NOT muted
        self.assertEqual(msg["cleanup"]["failures"][0]["provider"], "codex")
        self.assertIn("cleanup_failed", [e["event"] for e in orch.store.list_events(msg["id"])])
        self.assertIn("demo", orch.quarantine_status()["failed"])
        with self.assertRaises(ApiError) as ctx:
            orch.post_message(thread["id"], {"mode": "single", "prompt": "do something real now please"})
        self.assertEqual((ctx.exception.status, ctx.exception.payload["error"]), (409, "cleanup_failed"))
        sim = orch.post_message(thread["id"], {"simulate": True, "mode": "single", "prompt": "simulations never touch the project"})
        orch.wait(sim["message_id"], timeout=20)                                            # simulated runs are not blocked
        self.assertTrue(orch.clear_quarantine("demo"))                                      # operator verified access is gone
        self.assertFalse(orch.clear_quarantine("demo"))
        again = orch.post_message(thread["id"], {"mode": "single", "prompt": "now a real run is allowed again"})
        self.assertEqual(orch.wait(again["message_id"], timeout=20)["status"], "done")

    def test_timeout_and_cleanup_error_codes_also_count(self) -> None:
        orch, _thread, msg = self._cut_run(TimeoutError("AppContainer job still has active processes"))
        self.assertEqual(msg["cleanup"]["status"], "failed")

        class CodeRunner(ScriptedRunner):
            def run(self, request, emit):
                return AgentOutcome(status="failed", error_code="acl_cleanup_failed", text="")

        orch2 = make_live(CodeRunner({}))
        _t, msg2 = post_live(orch2, {"prompt": "a single focused request please", "mode": "single", "primary": "claude"})
        self.assertEqual(msg2["cleanup"]["status"], "failed")

    def test_ordinary_runner_errors_do_not_quarantine(self) -> None:
        class Broken(ScriptedRunner):
            def run(self, request, emit):
                raise ValueError("cannot parse provider output")  # not an isolation/teardown error

        orch = make_live(Broken({}))
        _t, msg = post_live(orch, {"prompt": "a single focused request please", "mode": "single", "primary": "claude"})
        self.assertNotIn("cleanup", msg)
        self.assertEqual(orch.quarantine_status()["failed"], {})

    def test_simulated_runs_never_quarantine(self) -> None:
        orch = make(self.RaisingOnCancel(self.SCRIPT, PermissionError("x")))
        orch.STRAGGLER_GRACE_MIN_S = 0.2
        post(orch, {"prompt": "Audit the production design and compare approaches.", "mode": "auto"})
        self.assertEqual(orch.quarantine_status()["failed"], {})


class QuarantineApiTests(unittest.TestCase):
    def test_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp) / "n.sqlite3", require_auth=False))
            status = client.get("/api/v1/quarantine").json()
            self.assertEqual((status["failed"], status["pending"]), ({}, {}))
            self.assertEqual(client.post("/api/v1/quarantine/clear", json={"project_id": "demo"}).json(), {"project_id": "demo", "cleared": False})
            self.assertEqual(client.post("/api/v1/quarantine/clear", json={"project_id": 7}).status_code, 422)
            self.assertEqual(client.post("/api/v1/quarantine/clear", json={}, headers={"Origin": "https://evil.example"}).status_code, 403)


class LongAnswerRunner(ScriptedRunner):
    """Every part answers with one long line, so a fixed-width cut would land mid-word."""

    LINE = ("Implemented the endpoint with validation, structured error responses, pagination support and a thorough "
            "set of regression checks covering unicode input, oversized payloads and concurrent writers sharing one project.")

    def run(self, request, emit):
        with self._lock:
            self.calls.append(request)
        emit(self.LINE, "text")
        return AgentOutcome(status="ok", text=self.LINE, duration_ms=1, files=["a.py"])


class SummaryClippingTests(unittest.TestCase):
    def test_clip_words_never_splits_a_word(self) -> None:
        from nexus.council import clip_words
        text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda " * 6
        for limit in (20, 37, 80, 160):
            out = clip_words(text, limit)
            self.assertLessEqual(len(out), limit)
            self.assertTrue(out.endswith("…"))
            kept = out[:-1].split()
            self.assertTrue(all(w in text.split() for w in kept), (limit, out))

    def test_clip_words_keeps_short_text_and_hard_cuts_a_single_huge_token(self) -> None:
        from nexus.council import clip_words
        self.assertEqual(clip_words("  short answer  "), "short answer")
        self.assertEqual(clip_words("", 10), "")
        out = clip_words("x" * 500, 50)
        self.assertEqual(len(out), 50)
        self.assertTrue(out.endswith("…"))

    def test_clip_words_exact_boundary_is_not_clipped(self) -> None:
        from nexus.council import clip_words
        text = ("word " * 40).strip()[:159]
        self.assertEqual(len(text), 159)
        self.assertEqual(clip_words(text, 160), text)
        self.assertEqual(clip_words(text + "!", 160), text + "!")  # exactly the limit: kept whole

    def test_parallel_split_summary_lines_end_on_a_word_with_an_ellipsis(self) -> None:
        orch = make(LongAnswerRunner({}))
        thread = orch.create_thread("demo", "t")
        accepted = orch.post_message(thread["id"], {"simulate": True, "mode": "parallel_split", "prompt": "1. add the endpoint\n2. add the tests\n3. update the docs"})
        message = orch.wait(accepted["message_id"], timeout=20)
        lines = [ln for ln in message["synthesis"]["text"].splitlines() if ln.startswith("- p")]
        self.assertEqual(len(lines), 3)
        for ln in lines:
            body = ln.split(": ", 1)[1]
            self.assertLessEqual(len(body), 160)
            self.assertTrue(body.endswith("…"), body)
            self.assertIn(body[:-1].split()[-1], [w.strip(",.") for w in LongAnswerRunner.LINE.split()])
