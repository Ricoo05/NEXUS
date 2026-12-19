import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from nexus.store import Store


class BackendTests(unittest.TestCase):
    def test_store_wal_and_real_records(self):
        with tempfile.TemporaryDirectory() as d:
            dbpath = Path(d) / "state.sqlite"
            store = Store(dbpath)
            self.assertEqual(store.list_tasks(), [])
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?)",
                           ("task-1", "codex", "Test", "planned", '["dep-1"]'))
                db.commit()
            self.assertEqual(store.list_tasks()[0]["dependencies"], ["dep-1"])

    def test_live_read_only_api(self):
        with tempfile.TemporaryDirectory() as d:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            script = ("from pathlib import Path; import uvicorn; from nexus.api import create_app; "
                      "uvicorn.run(create_app(Path(sys.argv[1])), host='127.0.0.1', port=int(sys.argv[2]), log_level='error')")
            process = subprocess.Popen([sys.executable, "-c", "import sys; " + script, str(Path(d) / 'db'), str(port)])
            try:
                for _ in range(50):
                    try:
                        with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:  # public liveness probe
                            self.assertEqual(json.load(response)["status"], "ok")
                        break
                    except OSError:
                        time.sleep(.1)
                else:
                    self.fail("API did not start")
                with self.assertRaises(HTTPError) as denied:  # per-install token is required for everything else
                    urlopen(f"http://127.0.0.1:{port}/api/v1/status", timeout=2)
                self.assertEqual(denied.exception.code, 401)
                token = (Path(d) / "api_token").read_text(encoding="utf-8").strip()
                def authed(path):
                    return Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"})
                with urlopen(authed("/api/v1/status"), timeout=2) as response:
                    status = json.load(response)
                self.assertFalse(status["dispatch_ready"])
                self.assertEqual(status["dispatch_reason"], "isolation_unavailable")
                self.assertTrue(all(p["quota"] == "unknown" for p in status["providers"]))
                with urlopen(authed("/api/v1/tasks")) as response:
                    self.assertEqual(json.load(response)["tasks"], [])
                with self.assertRaises(HTTPError) as error:
                    urlopen(authed("/api/v1/dispatch"))
                self.assertEqual(error.exception.code, 404)
            finally:
                process.terminate()
                process.wait(timeout=5)

    def test_concurrent_task_inserts_are_durable_and_dependencies_checked(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "state.sqlite")
            with self.assertRaises(ValueError):
                store.add_task("orphan", "codex", "missing dependency", ["missing"])
            store.add_task("base", "codex", "base", [])
            def insert(i):
                store.add_task(f"task-{i:02}", "antigravity", "work", ["base"])
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(insert, range(24)))
            rows = store.list_tasks()
            self.assertEqual(len(rows), 25)
            self.assertTrue(all(row["status"] == "planned" for row in rows))


if __name__ == "__main__":
    unittest.main()
