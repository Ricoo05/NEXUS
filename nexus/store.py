"""Minimal transactional coordinator ledger. No provider execution happens here."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL,
                objective TEXT NOT NULL, status TEXT NOT NULL,
                dependencies TEXT NOT NULL
            )""")
            db.commit()

    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def list_tasks(self):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT id, provider, objective, status, dependencies FROM tasks ORDER BY id"
            ).fetchall()
        return [{**dict(row), "dependencies": json.loads(row["dependencies"])} for row in rows]

    def add_task(self, task_id: str, provider: str, objective: str, dependencies: list[str]):
        """Persist a plan atomically; does not lease or run provider work."""
        if not task_id or not objective or provider not in {"codex", "antigravity"}:
            raise ValueError("invalid task")
        if len(set(dependencies)) != len(dependencies) or task_id in dependencies:
            raise ValueError("invalid dependencies")
        with closing(self.connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                for dependency in dependencies:
                    if db.execute("SELECT 1 FROM tasks WHERE id = ?", (dependency,)).fetchone() is None:
                        raise ValueError("unknown dependency")
                db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?)",
                           (task_id, provider, objective, "planned", json.dumps(dependencies)))
                db.commit()
            except BaseException:
                db.rollback()
                raise
