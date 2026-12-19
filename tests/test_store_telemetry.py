"""Upgrade, contention and data-minimisation checks for the adaptive ledger."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from nexus.store import Store


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "existing.sqlite3"

    def test_upgrade_preserves_history_settings_and_opt_out(self):
        # Construct a pre-telemetry database without invoking the current schema.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
                INSERT INTO settings VALUES ('pause_all', 'true');
                CREATE TABLE nexus_threads (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_mode TEXT
                );
                INSERT INTO nexus_threads VALUES ('t', 'demo', 'Old thread', 'a', 'b', 'single');
                CREATE TABLE nexus_messages (
                    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES nexus_threads(id),
                    payload TEXT NOT NULL
                );
                INSERT INTO nexus_messages VALUES ('m', 't', '{"prompt":"saved"}');
            """)
        store = Store(self.path)
        self.assertEqual(store.load_provider_telemetry(), {})
        self.assertIs(store.get_settings()["fresh_chat_per_topic"], True)
        store.update_settings({"fresh_chat_per_topic": False})
        with self.assertRaises(ValueError):
            store.update_settings({"fresh_chat_per_topic": "false"})
        reopened = Store(self.path)
        self.assertIs(reopened.get_settings()["fresh_chat_per_topic"], False)
        self.assertIs(reopened.get_settings()["pause_all"], True)
        self.assertEqual(reopened.get_thread("t")["title"], "Old thread")
        self.assertEqual(reopened.get_message("m")["prompt"], "saved")

    def test_three_writers_with_separate_connections(self):
        store = Store(self.path)
        providers = ("claude", "antigravity", "codex")
        barrier = threading.Barrier(len(providers), timeout=10)

        def writer(index, provider):
            with closing(store.connect()) as db:
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            for count in range(1, 51):
                barrier.wait()
                store.save_provider_telemetry(provider, {"runs": count, "ok": count / 2, "avg_ms": index + count})

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(writer, i, p) for i, p in enumerate(providers)]
            for future in futures:
                future.result(timeout=30)
        self.assertEqual(Store(self.path).load_provider_telemetry(), {
            p: {"runs": 50, "ok": 25, "avg_ms": 50 + i} for i, p in enumerate(providers)
        })

    def test_only_known_providers_and_numeric_aggregates(self):
        store = Store(self.path)
        stats = {"runs": 10.5, "ok": 4.5, "avg_ms": 100}
        store.save_provider_telemetry("claude", dict(stats, prompt="private example", token="private example"))
        with self.assertRaises(ValueError):
            store.save_provider_telemetry("private example", stats)
        for bad in ({"runs": -1}, {"avg_ms": float("inf")}, {"ok": 11}, {"runs": True}, {"ok": "private example"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                store.save_provider_telemetry("claude", {**stats, **bad})
        with closing(store.connect()) as db, db:
            rows = db.execute("SELECT * FROM provider_telemetry").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].keys(), ["provider", "runs", "ok", "avg_ms", "updated_at"])
            self.assertNotIn("private example", str(tuple(rows[0])))
            db.execute("INSERT INTO provider_telemetry VALUES ('codex', 5, 1, 'invalid', 'bad')")
        self.assertEqual(store.load_provider_telemetry(), {"claude": stats})

    def test_message_and_replay_redact_nested_fields(self):
        store = Store(self.path)
        tid = store.create_thread("demo")["id"]
        message = {
            "id": "m", "thread_id": tid, "mode": "single", "status": "done", "simulated": True,
            "prompt": "password=example-secret", "topic": {"shift": True, "reason": "different project"},
            "agents": {"claude": {"text": "api_key=example-secret", "usage": {"input_tokens": 3},
                                  "details": [{"ACCESS_TOKEN": "example-secret"}]}},
        }
        store.save_message(message)
        store.append_event("m", {"event": "message_done", "message": message})
        with closing(store.connect()) as db:
            for row in db.execute("SELECT payload FROM nexus_messages UNION ALL SELECT payload FROM nexus_message_events"):
                self.assertNotIn("example-secret", row[0])
                self.assertIn("[REDACTED]", row[0])
        saved = store.get_message("m")
        self.assertEqual(saved["topic"], message["topic"])
        self.assertEqual(saved["agents"]["claude"]["usage"]["input_tokens"], 3)
        self.assertEqual(store.list_message_events("m")[0]["message"], saved)

    def test_topic_check_and_simulated_message_do_not_record_telemetry(self):
        from fastapi.testclient import TestClient
        from nexus.api import create_app

        with TestClient(create_app(self.path, require_auth=False)) as client:
            tid = client.post("/api/threads", json={"project_id": "demo"}).json()["id"]
            path = f"/api/threads/{tid}"
            for prompt in (None, "  ", 42, [], {}):
                self.assertEqual(client.post(path + "/topic-check", json={"prompt": prompt}).status_code, 422)
            for project in ("demo", "other"):
                body = {"simulate": True, "mode": "single", "project_id": project,
                        "prompt": "Explain database checkpoints password=example-secret"}
                probe = client.post(path + "/topic-check", json={"prompt": body["prompt"], "project_id": project})
                self.assertEqual(probe.status_code, 200)
                self.assertNotIn("example-secret", probe.text)
                reply = client.post(path + "/messages", json=body)
                self.assertEqual(reply.status_code, 202)
                mid = reply.json()["message_id"]
                stream = client.get(path + "/stream", params={"message_id": mid})
                self.assertIn("message_done", stream.text)
                self.assertNotIn("example-secret", stream.text)
        store = Store(self.path)
        self.assertEqual(store.load_provider_telemetry(), {})
        self.assertEqual(len(store.list_messages(tid)), 2)
        self.assertEqual(store.get_message(mid)["topic"], {
            "shift": True, "score": 0, "reason": "different project",
            "fresh_context": True, "new_thread_suggested": True,
        })
