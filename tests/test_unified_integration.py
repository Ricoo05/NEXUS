"""Unified V2 integration tests covering the 4 merge seams (zero live provider calls)."""
from __future__ import annotations

import sys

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

            with mock.patch("nexus.isolation.verify_appcontainer_boundary", return_value={"ok": True, "child_spawn_denied": True}) as probe:
                self.assertFalse(coord.enable_live_dispatch_if_verified()["ok"])
                probe.assert_not_called()
                coord.auth_reports = {p: dict(provider=p, profile_name="nexus.auth." + p, authentication="signed_in",
                                              exit_code=0, paid_api_env_stripped=True, credentials_copied=False,
                                              timed_out=False) for p in coord.adapters}
                report = coord.enable_live_dispatch_if_verified()
                self.assertEqual({call.kwargs["provider"] for call in probe.call_args_list}, set(coord.adapters))
                self.assertTrue(report["ok"])
                self.assertTrue(coord.dispatch_ready)
                self.assertIsNotNone(coord._launcher)
                probe.return_value = {"ok": True}
                self.assertFalse(coord.enable_live_dispatch_if_verified()["ok"])
                self.assertFalse(coord.dispatch_ready)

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

    @unittest.skipUnless(sys.platform == "win32", "asserts Windows %LOCALAPPDATA%\\Temp and drive-root semantics")
    def test_universal_project_context_and_safe_dir_guards(self) -> None:
        from nexus.isolation import is_safe_project_dir
        from nexus.projects import build_context_packet, render_context_prompt, resolve_project_root

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo-repo"
            root.mkdir()
            (root / "README.md").write_text("# Demo\nSample universal repo.", encoding="utf-8")
            (root / "TODO.md").write_text("- Finish polish pass", encoding="utf-8")
            coord = Coordinator(Path(tmp) / "nexus.sqlite3")
            coord.store.register_project("demo-repo", "Demo", str(root))
            resolved = resolve_project_root(coord.store, "demo-repo")
            self.assertEqual(resolved, root.resolve())
            packet = build_context_packet(coord.store, "demo-repo")
            # Registered project context renders repo root & bounded size (< 8 KB).
            rendered = render_context_prompt(packet)
            self.assertLess(len(rendered.encode("utf-8")), 8192)
            # Unsafe directories rejected for scoped AppContainer ACL grants.
            self.assertFalse(is_safe_project_dir(Path(root.anchor)))
            self.assertFalse(is_safe_project_dir(Path.home()))
            prof = Path(tmp) / "auth-profiles"
            prof.mkdir()
            self.assertFalse(is_safe_project_dir(prof, profile_root=prof))
            self.assertFalse(is_safe_project_dir(root, profile_root=prof))  # inside %LOCALAPPDATA%\Temp
            self.assertTrue(is_safe_project_dir(Path(__file__).resolve().parents[1], profile_root=prof))

    def test_lifecycle_endpoints_accept_heartbeat_and_beacon(self) -> None:
        from fastapi.testclient import TestClient
        from nexus.api import create_app

        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "nexus.sqlite3", auto_unlock_live=False, auto_shutdown=False, require_auth=False)
            client = TestClient(app)
            hb = client.post("/api/lifecycle/heartbeat", json={"client_id": "tab-1"})
            self.assertEqual(hb.status_code, 200)
            self.assertEqual(hb.json(), {"ok": True, "clients": 1})
            cl = client.post("/api/lifecycle/closing", data='{"client_id":"tab-1"}', headers={"Content-Type": "text/plain"})
            self.assertEqual(cl.status_code, 200)
            self.assertEqual(cl.json(), {"ok": True, "remaining": 0})


if __name__ == "__main__":
    unittest.main()
