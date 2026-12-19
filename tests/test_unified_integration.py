"""Unified V2 integration tests covering the 4 merge seams (zero live provider calls)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from nexus import model_catalog
from nexus.coordinator import Coordinator
from nexus.execution_mode import ProviderExecutionMode
from nexus.store import StoreThreadStore


class UnifiedIntegrationTests(unittest.TestCase):
    def test_model_catalog_uses_execution_mode_enum_values(self) -> None:
        self.assertEqual(model_catalog.EXECUTION_MODES, tuple(m.value for m in ProviderExecutionMode))

    def test_adapters_declare_local_cli_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "nexus.sqlite3")
            for pid in ("claude", "antigravity", "codex"):
                self.assertEqual(coord.adapters[pid].mode, ProviderExecutionMode.LOCAL_CLI)

    def test_coordinator_uses_durable_sqlite_thread_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "nexus.sqlite3"
            c1 = Coordinator(db)
            self.assertIsInstance(c1.thread_store, StoreThreadStore)
            thr = c1.thread_store.create_thread("nexus", "Durable thread")
            c1.thread_store.save_message({
                "id": "msg_persist",
                "thread_id": thr["id"],
                "created_at": "2026-12-19T12:00:00Z",
                "status": "done",
                "prompt": "Hello",
                "project_id": "nexus",
                "mode": "council",
                "preset": "balanced",
                "simulated": True,
                "provider_configs": {},
                "agents": {},
                "synthesis": {"provider": "claude", "status": "ok", "text": "Hi", "basis": ["claude"]},
                "failover": [],
                "diff": None,
            })
            c2 = Coordinator(db)
            self.assertEqual(c2.thread_store.get_thread(thr["id"])["message_count"], 1)
            self.assertEqual(c2.thread_store.get_message("msg_persist")["synthesis"]["text"], "Hi")

    def test_enable_live_dispatch_respects_isolation_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coord = Coordinator(Path(tmp) / "nexus.sqlite3")
            self.assertFalse(coord.dispatch_ready)

            with mock.patch("nexus.isolation.verify_appcontainer_boundary", return_value={"ok": False}):
                report = coord.enable_live_dispatch_if_verified()
                self.assertFalse(report["ok"])
                self.assertFalse(coord.dispatch_ready)
                self.assertIsNone(coord._launcher)

            with mock.patch("nexus.isolation.verify_appcontainer_boundary", return_value={"ok": True}):
                report = coord.enable_live_dispatch_if_verified()
                self.assertTrue(report["ok"])
                self.assertTrue(coord.dispatch_ready)
                self.assertIsNotNone(coord._launcher)

    def test_agy_stream_json_and_effort_encoded_flags(self) -> None:
        from nexus.council import extract_stream_text

        delta = extract_stream_text('{"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"Hi "}}')
        self.assertEqual(delta, ("delta", "text", "Hi "))
        final = extract_stream_text('{"event":"result","result":{"status":"SUCCESS","response":"Hi there"}}')
        self.assertEqual(final, ("final", "text", "Hi there"))
        args, warnings = model_catalog.build_model_args("antigravity", "gemini-helium-low", "low")
        self.assertEqual(args, ["--model", "gemini-helium-low"])
        self.assertEqual(warnings, [])

    def test_effective_state_preserves_quota_and_pause(self) -> None:
        future = "2099-01-01T00:00:00Z"
        now = "2026-12-19T12:00:00Z"
        self.assertEqual(Coordinator._effective_state({"state": "quota_exhausted", "paused": False, "cooldown_until": None}, "available", now), "quota_exhausted")
        self.assertEqual(Coordinator._effective_state({"state": "rate_limited", "paused": False, "cooldown_until": future}, "available", now), "rate_limited")
        self.assertEqual(Coordinator._effective_state({"state": "available", "paused": True, "cooldown_until": None}, "available", now), "available")
        self.assertEqual(Coordinator._effective_state({"state": "unknown", "paused": False, "cooldown_until": None}, "auth_required", now), "auth_required")


if __name__ == "__main__":
    unittest.main()
