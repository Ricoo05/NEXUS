"""Tests for streaming event parsers, worker scope/completion harness, and benchmark."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from nexus.benchmark import run_benchmark
from nexus.events_parser import (
    parse_antigravity_stream_line,
    parse_codex_jsonl_line,
    parse_provider_stream,
)
from nexus.worker import build_completion_artifact, guard_real_dispatch, verify_scope_paths


class Wave2Tests(unittest.TestCase):
    def test_codex_and_antigravity_stream_parsers_redact_and_drop_reasoning(self) -> None:
        codex_stream = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thr-123"}),
            json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hidden"}}),
            json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "echo sk-1234567890abcdefghij"}}),
            json.dumps({"type": "error", "message": "429 rate limit exceeded", "reset_at": "2026-12-19T15:00:00Z"}),
            "not json at all",
        ])
        evs = parse_provider_stream("codex", codex_stream)
        self.assertEqual(len(evs), 4)  # reasoning dropped!
        self.assertEqual(evs[0].session_id, "thr-123")
        self.assertNotIn("sk-1234567890abcdefghij", evs[1].message)
        self.assertEqual(evs[2].error_class, "rate_limited")
        self.assertEqual(evs[2].reset_at, "2026-12-19T15:00:00Z")
        self.assertEqual(evs[3].event_type, "raw")

        agy_stream = "\n".join([
            json.dumps({"type": "thought", "text": "private thought"}),
            json.dumps({"type": "tool_call", "name": "edit_file", "conversation_id": "conv-9"}),
            json.dumps({"type": "result", "status": "error", "error": "quota exhausted for GEMINI_API_KEY=AIzaSyA12345678901234567890"}),
        ])
        aevs = parse_provider_stream("antigravity", agy_stream)
        self.assertEqual(len(aevs), 2)
        self.assertEqual(aevs[0].session_id, "conv-9")
        self.assertEqual(aevs[1].error_class, "quota_exhausted")
        self.assertNotIn("AIzaSyA12345678901234567890", aevs[1].message)
        self.assertIsNone(parse_codex_jsonl_line("   "))
        self.assertIsNone(parse_antigravity_stream_line(""))

    def test_worker_scope_verification_completion_and_fail_closed_guard(self) -> None:
        ok_res = verify_scope_paths(["frontend/src/App.tsx"], ["frontend"], ["frontend/secrets"])
        self.assertTrue(ok_res["ok"])
        bad_res = verify_scope_paths(["backend/api.py", "frontend/secrets/key.txt", "../escape"], ["frontend"], ["frontend/secrets"])
        self.assertFalse(bad_res["ok"])
        self.assertEqual(len(bad_res["out_of_scope"]), 2)
        self.assertEqual(bad_res["excluded_hits"], ["frontend/secrets/key.txt"])

        art = build_completion_artifact(
            task_id="t1",
            lease_id="l1",
            status="completed",
            summary="Done with sk-1234567890abcdefghij",
            artifacts=["frontend/dist"],
            verification=[{"name": "build", "result": "pass"}],
        )
        self.assertEqual(art["schema_version"], 1)
        self.assertNotIn("sk-1234567890abcdefghij", art["summary"])

        with self.assertRaises(ValueError):
            guard_real_dispatch(branch="main", in_container_auth_verified=True, isolation_boundary_ok=True)
        with self.assertRaises(PermissionError):
            guard_real_dispatch(branch="nexus/codex/t1", in_container_auth_verified=False, isolation_boundary_ok=True)
        with self.assertRaises(PermissionError):
            guard_real_dispatch(branch="nexus/codex/t1", in_container_auth_verified=True, isolation_boundary_ok=False)
        guard_real_dispatch(branch="nexus/codex/t1", in_container_auth_verified=True, isolation_boundary_ok=True)

    def test_benchmark_and_sample_plan_schema(self) -> None:
        report = run_benchmark(prompt_count=3)
        self.assertTrue(report["simulated"])
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["tasks_created"], 10)  # 3*3 + 1 failover-bench
        sample = json.loads((Path(__file__).resolve().parents[1] / "samples" / "demo-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(len(sample["tasks"]), 3)


if __name__ == "__main__":
    unittest.main()
