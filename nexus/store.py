"""Transactional SQLite WAL coordinator ledger for NEXUS."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import secrets
import sqlite3
from typing import Any

from .redaction import redact_text

VALID_PROVIDERS = {"claude", "codex", "antigravity"}
_SECRET_FIELDS = frozenset({
    "password", "secret", "api_key", "access_token", "refresh_token", "authorization",
    "openai_api_key", "anthropic_api_key", "gemini_api_key", "google_api_key", "codex_access_token",
})
VALID_ORIGINS = ("codex", "antigravity", "claude", "local")
VALID_TASK_STATUSES = {"planned", "ready", "leased", "running", "review", "done", "blocked", "cancelled"}
THREAD_MODES = {"council", "parallel_split", "failover", "single"}
MESSAGE_STATUSES = {"queued", "running", "done", "failed"}
VALID_PROVIDER_STATES = {
    "unknown",
    "available",
    "busy",
    "offline",
    "auth_required",
    "rate_limited",
    "quota_exhausted",
    "permission_blocked",
    "recovering",
}
DYNAMIC_ROLES = (
    "lead_engineering_agent",
    "implementation_worker",
    "independent_reviewer",
    "integration_worker",
    "frontend_specialist",
    "backend_specialist",
    "testing_specialist",
)
# Role -> ordered provider preference (first eligible wins). Claude leads and independently reviews.
ROLE_PREFERENCES: dict[str, tuple[str, ...]] = {
    "lead_engineering_agent": ("claude", "codex", "antigravity"),
    "implementation_worker": ("codex", "claude", "antigravity"),
    "backend_specialist": ("codex", "claude", "antigravity"),
    "integration_worker": ("codex", "claude", "antigravity"),
    "frontend_specialist": ("antigravity", "claude", "codex"),
    "independent_reviewer": ("claude", "antigravity", "codex"),
    "testing_specialist": ("antigravity", "claude", "codex"),
}
DEFAULT_SETTINGS: dict[str, Any] = {
    "routing_mode": "autonomous",
    "provider_order": ["claude", "antigravity", "codex"],
    "auto_failover": True,
    "quota_warning_pct": 20,
    "quota_critical_pct": 10,
    "max_workers_per_provider": 1,
    "retry_limit": 2,
    "cooldown_seconds": 60,
    "deadline_seconds": 900,
    "review_policy": "cross_provider",
    "paid_api_fallback": False,
    "pause_all": False,
    "emergency_stop": False,
    "fresh_chat_per_topic": True,
}


def default_database_path() -> Path:
    """Where the loopback coordinator keeps its SQLite ledger (shared by the server and the CLI helpers)."""
    return Path.home() / ".nexus" / "runtime" / "coordinator.sqlite3"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                """CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    repo_path TEXT NOT NULL,
                    default_branch TEXT NOT NULL DEFAULT 'main',
                    created_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    status TEXT NOT NULL,
                    dependencies TEXT NOT NULL
                )"""
            )
            # Keep `tasks` at its original 5-column bootstrap schema for full compatibility;
            # store extended scheduler/lease/routing metadata in `task_meta`.
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_meta (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
                    project_id TEXT NOT NULL DEFAULT 'default',
                    priority INTEGER NOT NULL DEFAULT 50,
                    allowed_paths TEXT NOT NULL DEFAULT '[]',
                    excluded_paths TEXT NOT NULL DEFAULT '[]',
                    base_sha TEXT,
                    branch TEXT,
                    worktree TEXT,
                    lease_id TEXT,
                    lease_expires_at TEXT,
                    retries INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    routing_reason TEXT NOT NULL DEFAULT '',
                    verification_status TEXT NOT NULL DEFAULT 'not_run',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    failover_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT ''
                )"""
            )

            db.execute(
                """CREATE TABLE IF NOT EXISTS providers (
                    id TEXT PRIMARY KEY,
                    state TEXT NOT NULL DEFAULT 'unknown',
                    installed INTEGER NOT NULL DEFAULT 0,
                    authentication TEXT NOT NULL DEFAULT 'unknown',
                    version TEXT NOT NULL DEFAULT 'unknown',
                    quota TEXT NOT NULL DEFAULT 'unknown',
                    billing TEXT NOT NULL DEFAULT 'unknown',
                    paused INTEGER NOT NULL DEFAULT 0,
                    cooldown_until TEXT,
                    last_error TEXT,
                    last_checked_at TEXT,
                    observed_runs INTEGER NOT NULL DEFAULT 0,
                    observed_failures INTEGER NOT NULL DEFAULT 0,
                    observed_duration_ms INTEGER NOT NULL DEFAULT 0
                )"""
            )
            prov_cols = {row[1] for row in db.execute("PRAGMA table_info(providers)").fetchall()}
            prov_migrations = {
                "worker_utilization": "REAL NOT NULL DEFAULT 0.0",
                "last_success_at": "TEXT",
                "reset_at": "TEXT",
                "rate_limit_state": "TEXT NOT NULL DEFAULT 'unknown'",
                "quota_remaining_pct": "REAL",
                "capabilities_json": "TEXT NOT NULL DEFAULT '[]'",
                "confidence": "TEXT NOT NULL DEFAULT 'unknown'",
                "source": "TEXT NOT NULL DEFAULT 'unknown'",
                "failure_streak": "INTEGER NOT NULL DEFAULT 0",
                "recovery_stage": "INTEGER NOT NULL DEFAULT 0",
            }
            for col, ddl in prov_migrations.items():
                if col not in prov_cols:
                    db.execute(f"ALTER TABLE providers ADD COLUMN {col} {ddl}")
            for pid, caps in (
                ("codex", json.dumps(["architecture", "backend", "security", "algorithms", "integration", "review", "testing"])),
                ("antigravity", json.dumps(["frontend", "ui_ux", "browser_verification", "documentation", "backend", "architecture", "review", "testing"])),
                ("claude", json.dumps(["architecture", "backend", "security", "refactoring", "integration", "review", "testing", "documentation"])),
            ):
                db.execute("INSERT OR IGNORE INTO providers (id, capabilities_json) VALUES (?, ?)", (pid, caps))
                db.execute("UPDATE providers SET capabilities_json = ? WHERE id = ? AND capabilities_json = '[]'", (caps, pid))

            db.execute(
                """CREATE TABLE IF NOT EXISTS handoffs (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    previous_provider TEXT NOT NULL,
                    new_provider TEXT,
                    failover_reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'completed',
                    base_sha TEXT,
                    checkpoint_id TEXT,
                    modified_files_json TEXT NOT NULL DEFAULT '[]',
                    git_diff TEXT NOT NULL DEFAULT '',
                    completed_work TEXT NOT NULL DEFAULT '',
                    remaining_work TEXT NOT NULL DEFAULT '',
                    test_results TEXT NOT NULL DEFAULT 'not_run',
                    known_errors TEXT NOT NULL DEFAULT '',
                    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
                    context_packet_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    completed_criteria_json TEXT NOT NULL DEFAULT '[]',
                    remaining_criteria_json TEXT NOT NULL DEFAULT '[]',
                    modified_files_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS roles (
                    role TEXT PRIMARY KEY,
                    provider TEXT,
                    reason TEXT NOT NULL DEFAULT '',
                    assigned_at TEXT NOT NULL
                )"""
            )
            role_now = utc_now()
            initial_roles = tuple(
                (rname, prefs[0], "default initial assignment") for rname, prefs in ROLE_PREFERENCES.items()
            )
            for rname, rprov, rreason in initial_roles:
                db.execute(
                    "INSERT OR IGNORE INTO roles (role, provider, reason, assigned_at) VALUES (?, ?, ?, ?)",
                    (rname, rprov, rreason, role_now),
                )

            db.execute(
                """CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    project_id TEXT,
                    task_id TEXT,
                    provider TEXT,
                    severity TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    reviewing_provider TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    location TEXT NOT NULL,
                    evidence TEXT NOT NULL,
                    remediation TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS memory (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'coordinator',
                    created_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    requested_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                )"""
            )
            for k, v in DEFAULT_SETTINGS.items():
                db.execute("INSERT OR IGNORE INTO settings (key, value_json) VALUES (?, ?)", (k, json.dumps(v)))
            db.execute(
                """CREATE TABLE IF NOT EXISTS provider_telemetry (
                    provider TEXT PRIMARY KEY,
                    runs REAL NOT NULL,
                    ok REAL NOT NULL,
                    avg_ms REAL NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )

            db.execute(
                """CREATE TABLE IF NOT EXISTS workspace_roots (
                    path_key TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    origin TEXT NOT NULL DEFAULT 'local',
                    source TEXT NOT NULL DEFAULT 'user',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    added_at TEXT NOT NULL,
                    last_scanned_at TEXT
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS project_manifests (
                    project_id TEXT PRIMARY KEY,
                    root_key TEXT NOT NULL UNIQUE,
                    scan_root_key TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL,
                    root_path TEXT NOT NULL,
                    origin_source TEXT NOT NULL DEFAULT 'local',
                    git_branch TEXT,
                    git_remote TEXT,
                    is_dirty INTEGER,
                    detected_stack_json TEXT NOT NULL DEFAULT '[]',
                    markers_json TEXT NOT NULL DEFAULT '[]',
                    summary TEXT NOT NULL DEFAULT '',
                    worktrees_json TEXT NOT NULL DEFAULT '[]',
                    is_self INTEGER NOT NULL DEFAULT 0,
                    last_modified TEXT,
                    indexed_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    detail TEXT NOT NULL
                )"""
            )
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_threads (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_mode TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_messages (
                id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES nexus_threads(id),
                payload TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS nexus_messages_thread ON nexus_messages(thread_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_message_events (
                message_id TEXT NOT NULL REFERENCES nexus_messages(id), seq INTEGER NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY (message_id, seq)
            )""")
            db.commit()

    def connect(self) -> sqlite3.Connection:
        # sqlite3 installs a 5000 ms busy_timeout on each new connection.
        db = sqlite3.connect(str(self.path), timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    _THREAD_SELECT = """SELECT t.*, (SELECT COUNT(*) FROM nexus_messages m
        WHERE m.thread_id = t.id) AS message_count FROM nexus_threads t"""

    def create_thread(self, project_id: str, title: str | None = None) -> dict[str, Any]:
        thread_id = "thr_" + secrets.token_hex(12)
        now = self._thread_timestamp()
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO nexus_threads VALUES (?, ?, ?, ?, ?, NULL)",
                       (thread_id, project_id, redact_text(title or "New thread"), now, now))
        return self.get_thread(thread_id)

    @staticmethod
    def _thread_timestamp() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def list_threads(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(0, min(limit, 500))
        where = " WHERE t.project_id = ?" if project_id is not None else ""
        params = (project_id, limit) if project_id is not None else (limit,)
        with closing(self.connect()) as db:
            rows = db.execute(self._THREAD_SELECT + where + " ORDER BY t.updated_at DESC, t.rowid DESC LIMIT ?", params)
            return [dict(row) for row in rows]

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(self._THREAD_SELECT + " WHERE t.id = ?", (thread_id,)).fetchone()
            return dict(row) if row is not None else None

    def list_messages(self, thread_id: str) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT payload FROM nexus_messages WHERE thread_id = ? ORDER BY rowid", (thread_id,))
            return [json.loads(row["payload"]) for row in rows]

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload FROM nexus_messages WHERE id = ?", (message_id,)).fetchone()
            return json.loads(row["payload"]) if row is not None else None

    @classmethod
    def _thread_json(cls, value: Any) -> Any:
        if isinstance(value, str):
            return redact_text(value)
        if isinstance(value, list):
            return [cls._thread_json(item) for item in value]
        if isinstance(value, dict):
            # Bare values in structured fields do not include the "key=" prefix
            # that redact_text looks for in free text.
            return {
                redact_text(str(key)): "[REDACTED]" if str(key).casefold() in _SECRET_FIELDS else cls._thread_json(item)
                for key, item in value.items()
            }
        return value

    def save_message(self, message: dict[str, Any]) -> None:
        message_id, thread_id = message["id"], message["thread_id"]
        if message["mode"] not in THREAD_MODES or message["status"] not in MESSAGE_STATUSES:
            raise ValueError("invalid thread message mode or status")
        payload = json.dumps(self._thread_json(message), ensure_ascii=False, allow_nan=False)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM nexus_threads WHERE id = ?", (thread_id,)).fetchone():
                raise KeyError(thread_id)
            prior = db.execute("SELECT thread_id, payload FROM nexus_messages WHERE id = ?", (message_id,)).fetchone()
            if prior is None:
                db.execute("INSERT INTO nexus_messages VALUES (?, ?, ?)", (message_id, thread_id, payload))
            else:
                if prior["thread_id"] != thread_id:
                    raise ValueError("cannot move a message to a different thread")
                db.execute("UPDATE nexus_messages SET payload = ? WHERE id = ?", (payload, message_id))
            db.execute("""UPDATE nexus_threads SET updated_at = ?, last_mode =
                (SELECT json_extract(payload, '$.mode') FROM nexus_messages
                WHERE thread_id = ? ORDER BY rowid DESC LIMIT 1) WHERE id = ?""",
                       (self._thread_timestamp(), thread_id, thread_id))

    def append_event(self, message_id: str, event: dict[str, Any]) -> int:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT thread_id, payload FROM nexus_messages WHERE id = ?", (message_id,)).fetchone()
            if row is None:
                raise KeyError(message_id)
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM nexus_message_events WHERE message_id = ?",
                             (message_id,)).fetchone()[0]
            payload = self._thread_json({**event, "message_id": message_id, "thread_id": row["thread_id"],
                                         "simulated": json.loads(row["payload"])["simulated"], "seq": seq})
            db.execute("INSERT INTO nexus_message_events VALUES (?, ?, ?)",
                       (message_id, seq, json.dumps(payload, ensure_ascii=False, allow_nan=False)))
            return seq

    def list_message_events(self, message_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT payload FROM nexus_message_events WHERE message_id = ? AND seq > ? ORDER BY seq",
                              (message_id, after_seq))
            return [json.loads(row["payload"]) for row in rows]

    def _decode_task(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item.pop("task_id", None)
        item["dependencies"] = json.loads(item["dependencies"])
        item["project_id"] = item.get("project_id") or "default"
        item["priority"] = int(item["priority"]) if item.get("priority") is not None else 50
        item["allowed_paths"] = json.loads(item.get("allowed_paths") or "[]")
        item["excluded_paths"] = json.loads(item.get("excluded_paths") or "[]")
        item["retries"] = int(item["retries"]) if item.get("retries") is not None else 0
        item["max_retries"] = int(item["max_retries"]) if item.get("max_retries") is not None else 2
        item["routing_reason"] = item.get("routing_reason") or ""
        item["verification_status"] = item.get("verification_status") or "not_run"
        item["duration_ms"] = int(item["duration_ms"]) if item.get("duration_ms") is not None else 0
        item["failover_count"] = int(item["failover_count"]) if item.get("failover_count") is not None else 0
        item["updated_at"] = item.get("updated_at") or ""
        item["created_at"] = item.get("created_at") or ""
        return item

    _TASK_JOIN_SQL = (
        "SELECT t.id, t.provider, t.objective, t.status, t.dependencies, "
        "m.project_id, m.priority, m.allowed_paths, m.excluded_paths, m.base_sha, m.branch, "
        "m.worktree, m.lease_id, m.lease_expires_at, m.retries, m.max_retries, "
        "m.routing_reason, m.verification_status, m.duration_ms, m.failover_count, "
        "m.updated_at, m.created_at "
        "FROM tasks t LEFT JOIN task_meta m ON t.id = m.task_id"
    )

    def list_tasks(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            if project_id:
                rows = db.execute(
                    f"{self._TASK_JOIN_SQL} WHERE COALESCE(m.project_id, 'default') = ? "
                    "ORDER BY COALESCE(m.priority, 50) ASC, t.id ASC",
                    (project_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    f"{self._TASK_JOIN_SQL} ORDER BY COALESCE(m.priority, 50) ASC, t.id ASC"
                ).fetchall()
        return [self._decode_task(r) for r in rows]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(f"{self._TASK_JOIN_SQL} WHERE t.id = ?", (task_id,)).fetchone()
        return self._decode_task(row) if row else None

    def add_task(
        self,
        task_id: str,
        provider: str,
        objective: str,
        dependencies: list[str],
        *,
        project_id: str = "default",
        priority: int = 50,
        allowed_paths: list[str] | None = None,
        excluded_paths: list[str] | None = None,
        base_sha: str | None = None,
        branch: str | None = None,
        worktree: str | None = None,
        max_retries: int = 2,
        routing_reason: str = "",
        status: str = "planned",
    ) -> dict[str, Any]:
        """Persist a task atomically; validates uniqueness, provider, status, and dependencies."""
        if not task_id or not objective or provider not in VALID_PROVIDERS:
            raise ValueError("invalid task")
        if status not in VALID_TASK_STATUSES:
            raise ValueError("invalid status")
        if len(set(dependencies)) != len(dependencies) or task_id in dependencies:
            raise ValueError("invalid dependencies")
        now = utc_now()
        clean_objective = redact_text(objective)
        with closing(self.connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                for dependency in dependencies:
                    if db.execute("SELECT 1 FROM tasks WHERE id = ?", (dependency,)).fetchone() is None:
                        raise ValueError("unknown dependency")
                db.execute(
                    "INSERT INTO tasks (id, provider, objective, status, dependencies) VALUES (?, ?, ?, ?, ?)",
                    (task_id, provider, clean_objective, status, json.dumps(dependencies)),
                )
                db.execute(
                    """INSERT INTO task_meta (
                        task_id, project_id, priority, allowed_paths, excluded_paths, base_sha,
                        branch, worktree, max_retries, routing_reason, updated_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task_id,
                        project_id,
                        int(priority),
                        json.dumps(allowed_paths or []),
                        json.dumps(excluded_paths or []),
                        base_sha,
                        branch,
                        worktree,
                        int(max_retries),
                        redact_text(routing_reason),
                        now,
                        now,
                    ),
                )
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return self.get_task(task_id)  # type: ignore[return-value]

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any]:
        core_cols = {"provider", "objective", "status"}
        meta_cols = {
            "project_id", "priority", "allowed_paths", "excluded_paths",
            "base_sha", "branch", "worktree", "lease_id", "lease_expires_at", "retries",
            "max_retries", "routing_reason", "verification_status", "duration_ms", "failover_count",
        }
        unknown = set(fields) - (core_cols | meta_cols)
        if unknown:
            raise ValueError(f"unsupported task fields: {sorted(unknown)}")
        if "provider" in fields and fields["provider"] not in VALID_PROVIDERS:
            raise ValueError("invalid provider")
        if "status" in fields and fields["status"] not in VALID_TASK_STATUSES:
            raise ValueError("invalid status")
        core_upd: dict[str, Any] = {}
        meta_upd: dict[str, Any] = {"updated_at": utc_now()}
        for k, v in fields.items():
            if k in core_cols:
                core_upd[k] = redact_text(v) if k == "objective" and isinstance(v, str) else v
            elif k in {"allowed_paths", "excluded_paths"}:
                meta_upd[k] = json.dumps(v)
            elif k == "routing_reason" and isinstance(v, str):
                meta_upd[k] = redact_text(v)
            else:
                meta_upd[k] = v
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone() is None:
                db.rollback()
                raise KeyError(task_id)
            if core_upd:
                sql = ", ".join(f"{col} = ?" for col in core_upd)
                db.execute(f"UPDATE tasks SET {sql} WHERE id = ?", (*core_upd.values(), task_id))
            db.execute("INSERT OR IGNORE INTO task_meta (task_id) VALUES (?)", (task_id,))
            msql = ", ".join(f"{col} = ?" for col in meta_upd)
            db.execute(f"UPDATE task_meta SET {msql} WHERE task_id = ?", (*meta_upd.values(), task_id))
            db.commit()
        return self.get_task(task_id)  # type: ignore[return-value]

    def acquire_lease(self, task_id: str, provider: str, lease_id: str, expires_at: str) -> bool:
        """Atomically lease a planned/ready task for a provider (prevents duplicate execution)."""
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO task_meta (task_id) VALUES (?)", (task_id,))
            row = db.execute(
                "SELECT t.provider, t.status, m.lease_id FROM tasks t JOIN task_meta m ON t.id = m.task_id WHERE t.id = ?",
                (task_id,),
            ).fetchone()
            if not row or row["provider"] != provider or row["status"] not in {"planned", "ready"} or row["lease_id"] is not None:
                db.rollback()
                return False
            db.execute("UPDATE tasks SET status = 'leased' WHERE id = ?", (task_id,))
            db.execute(
                "UPDATE task_meta SET lease_id = ?, lease_expires_at = ?, updated_at = ? WHERE task_id = ?",
                (lease_id, expires_at, now, task_id),
            )
            db.commit()
            return True

    def release_or_finish_lease(
        self, task_id: str, lease_id: str, *, new_status: str, verification_status: str | None = None, duration_ms: int | None = None
    ) -> bool:
        """Fenced lease transition: only succeeds if lease_id matches the current owner."""
        if new_status not in VALID_TASK_STATUSES:
            raise ValueError("invalid status")
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT lease_id FROM task_meta WHERE task_id = ?", (task_id,)).fetchone()
            if not row or row["lease_id"] != lease_id:
                db.rollback()
                return False
            db.execute("UPDATE tasks SET status = ? WHERE id = ?", (new_status, task_id))
            sets = ["lease_id = NULL", "lease_expires_at = NULL", "updated_at = ?"]
            params: list[Any] = [now]
            if verification_status is not None:
                sets.append("verification_status = ?")
                params.append(verification_status)
            if duration_ms is not None:
                sets.append("duration_ms = ?")
                params.append(int(duration_ms))
            params.append(task_id)
            db.execute(f"UPDATE task_meta SET {', '.join(sets)} WHERE task_id = ?", params)
            db.commit()
            return True

    def recover_expired_leases(self, now_iso: str | None = None) -> list[str]:
        """Requeue any leased/running task whose lease timestamp has expired."""
        cutoff = now_iso or utc_now()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                """SELECT t.id FROM tasks t JOIN task_meta m ON t.id = m.task_id
                   WHERE t.status IN ('leased', 'running') AND m.lease_expires_at IS NOT NULL AND m.lease_expires_at < ?""",
                (cutoff,),
            ).fetchall()
            ids = [r[0] for r in rows]
            for tid in ids:
                db.execute("UPDATE tasks SET status = 'planned' WHERE id = ?", (tid,))
                db.execute(
                    """UPDATE task_meta
                       SET lease_id = NULL, lease_expires_at = NULL, retries = retries + 1, updated_at = ?
                       WHERE task_id = ?""",
                    (cutoff, tid),
                )
            db.commit()
        return ids

    # --- Projects ---
    def register_project(self, project_id: str, name: str, repo_path: str, default_branch: str = "main") -> dict[str, Any]:
        if not project_id or not name or not repo_path:
            raise ValueError("invalid project")
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute(
                "INSERT INTO projects (id, name, repo_path, default_branch, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, name, repo_path, default_branch, now),
            )
            db.commit()
        return {"id": project_id, "name": name, "repo_path": repo_path, "default_branch": default_branch, "created_at": now}

    def list_projects(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM projects ORDER BY created_at DESC, id ASC").fetchall()
        return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return dict(row) if row else None

    # --- Shared project registry (workspace roots + project manifests) ---
    def list_workspace_roots(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM workspace_roots ORDER BY added_at ASC, path ASC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["enabled"] = bool(item["enabled"])
            if item["enabled"] or include_disabled:
                out.append(item)
        return out

    def upsert_workspace_root(self, path_key: str, path: str, origin: str, source: str, *, enabled: bool = True) -> dict[str, Any]:
        if origin not in VALID_ORIGINS:
            raise ValueError(f"invalid origin: {origin}")
        with closing(self.connect()) as db:
            existing = db.execute("SELECT * FROM workspace_roots WHERE path_key = ?", (path_key,)).fetchone()
            if existing:
                db.execute(
                    "UPDATE workspace_roots SET path = ?, origin = ?, enabled = ? WHERE path_key = ?",
                    (path, origin, 1 if enabled else 0, path_key),
                )
            else:
                db.execute(
                    "INSERT INTO workspace_roots (path_key, path, origin, source, enabled, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (path_key, path, origin, source, 1 if enabled else 0, utc_now()),
                )
            db.commit()
            row = db.execute("SELECT * FROM workspace_roots WHERE path_key = ?", (path_key,)).fetchone()
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        return item

    def declare_workspace_roots(self, declared: list[tuple[str, str, str, str]]) -> None:
        """Reconcile default/env roots: add missing ones (never re-enabling a root the user removed), drop stale ones."""
        keep = {key for key, _p, _o, _s in declared}
        with closing(self.connect()) as db:
            for key, path, origin, source in declared:
                db.execute(
                    "INSERT OR IGNORE INTO workspace_roots (path_key, path, origin, source, enabled, added_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (key, path, origin, source, utc_now()),
                )
            stale = [
                r["path_key"]
                for r in db.execute("SELECT path_key FROM workspace_roots WHERE source IN ('default', 'env')").fetchall()
                if r["path_key"] not in keep
            ]
            for key in stale:
                db.execute("DELETE FROM workspace_roots WHERE path_key = ?", (key,))
            db.commit()

    def remove_workspace_root(self, path_key: str) -> bool:
        """User roots are deleted; default/env roots are disabled so they stay removed across restarts."""
        with closing(self.connect()) as db:
            row = db.execute("SELECT source FROM workspace_roots WHERE path_key = ?", (path_key,)).fetchone()
            if not row:
                return False
            if row["source"] == "user":
                db.execute("DELETE FROM workspace_roots WHERE path_key = ?", (path_key,))
            else:
                db.execute("UPDATE workspace_roots SET enabled = 0 WHERE path_key = ?", (path_key,))
            # Projects discovered through a removed root leave the registry with it (their ledger memory is kept).
            db.execute("DELETE FROM project_manifests WHERE scan_root_key = ?", (path_key,))
            db.commit()
        return True

    def touch_workspace_root(self, path_key: str) -> None:
        with closing(self.connect()) as db:
            db.execute("UPDATE workspace_roots SET last_scanned_at = ? WHERE path_key = ?", (utc_now(), path_key))
            db.commit()

    def replace_project_manifests(self, scan_root_key: str, manifests: list[dict[str, Any]]) -> None:
        """Upsert the manifests found under one scan root and drop that root's manifests that are no longer present."""
        now = utc_now()
        seen_ids = [m["project_id"] for m in manifests]
        with closing(self.connect()) as db:
            for m in manifests:
                db.execute(
                    "DELETE FROM project_manifests WHERE root_key = ? AND project_id != ?", (m["root_key"], m["project_id"])
                )
                db.execute(
                    """INSERT INTO project_manifests (
                        project_id, root_key, scan_root_key, name, root_path, origin_source, git_branch, git_remote,
                        is_dirty, detected_stack_json, markers_json, summary, worktrees_json, is_self, last_modified, indexed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id) DO UPDATE SET
                        root_key = excluded.root_key, scan_root_key = excluded.scan_root_key, name = excluded.name,
                        root_path = excluded.root_path, origin_source = excluded.origin_source,
                        git_branch = excluded.git_branch, git_remote = excluded.git_remote, is_dirty = excluded.is_dirty,
                        detected_stack_json = excluded.detected_stack_json, markers_json = excluded.markers_json,
                        summary = excluded.summary, worktrees_json = excluded.worktrees_json, is_self = excluded.is_self,
                        last_modified = excluded.last_modified, indexed_at = excluded.indexed_at""",
                    (
                        m["project_id"], m["root_key"], scan_root_key, m["name"], m["root_path"], m["origin_source"],
                        m.get("git_branch"), m.get("git_remote"),
                        None if m.get("is_dirty") is None else (1 if m["is_dirty"] else 0),
                        json.dumps(m.get("detected_stack", [])), json.dumps(m.get("markers", [])), m.get("summary", ""),
                        json.dumps(m.get("worktrees", [])), 1 if m.get("is_self") else 0, m.get("last_modified"), now,
                    ),
                )
            if seen_ids:
                marks = ",".join("?" for _ in seen_ids)
                db.execute(
                    f"DELETE FROM project_manifests WHERE scan_root_key = ? AND project_id NOT IN ({marks})",
                    (scan_root_key, *seen_ids),
                )
            else:
                db.execute("DELETE FROM project_manifests WHERE scan_root_key = ?", (scan_root_key,))
            db.commit()

    def _decode_manifest(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["is_dirty"] = None if item["is_dirty"] is None else bool(item["is_dirty"])
        item["is_self"] = bool(item["is_self"])
        item["detected_stack"] = json.loads(item.pop("detected_stack_json") or "[]")
        item["markers"] = json.loads(item.pop("markers_json") or "[]")
        item["worktrees"] = json.loads(item.pop("worktrees_json") or "[]")
        item.pop("scan_root_key", None)
        return item

    def _with_activity(self, item: dict[str, Any]) -> dict[str, Any]:
        """Attach live task activity so every provider sees what the others just did."""
        tasks = [t for t in self.list_tasks(item["project_id"])]
        tasks.sort(key=lambda t: (t.get("updated_at") or "", t["id"]), reverse=True)
        item["recent_tasks"] = [
            {"id": t["id"], "provider": t["provider"], "status": t["status"], "objective": str(t["objective"])[:140]}
            for t in tasks[:5]
        ]
        item["last_active_provider"] = tasks[0]["provider"] if tasks else None
        return item

    def list_project_manifests(
        self, *, query: str | None = None, origin: str | None = None, stack: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM project_manifests ORDER BY is_self DESC, last_modified DESC, name ASC").fetchall()
        needle = (query or "").strip().lower()
        out: list[dict[str, Any]] = []
        for r in rows:
            m = self._decode_manifest(r)
            if origin and m["origin_source"] != origin:
                continue
            if stack and stack.lower() not in [s.lower() for s in m["detected_stack"]]:
                continue
            if needle:
                hay = " ".join([m["project_id"], m["name"], m["root_path"], m["summary"], " ".join(m["detected_stack"])]).lower()
                if needle not in hay:
                    continue
            out.append(self._with_activity(m))
            if len(out) >= max(1, limit):
                break
        return out

    def get_project_manifest(self, project_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM project_manifests WHERE project_id = ?", (project_id,)).fetchone()
        return self._with_activity(self._decode_manifest(row)) if row else None

    def count_project_manifests(self) -> int:
        with closing(self.connect()) as db:
            return int(db.execute("SELECT COUNT(*) FROM project_manifests").fetchone()[0])

    def manifest_ids_by_root_key(self) -> dict[str, str]:
        with closing(self.connect()) as db:
            return {r["root_key"]: r["project_id"] for r in db.execute("SELECT root_key, project_id FROM project_manifests")}

    def manifest_ids(self) -> set[str]:
        with closing(self.connect()) as db:
            return {r["project_id"] for r in db.execute("SELECT project_id FROM project_manifests")}

    # --- Providers ---
    def list_providers(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM providers ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["installed"] = bool(item["installed"])
            item["paused"] = bool(item["paused"])
            item["capabilities"] = json.loads(item.pop("capabilities_json", "[]") or "[]")
            out.append(item)
        return out

    def get_provider(self, provider_id: str) -> dict[str, Any]:
        if provider_id not in VALID_PROVIDERS:
            raise ValueError("unknown provider")
        for p in self.list_providers():
            if p["id"] == provider_id:
                return p
        raise KeyError(provider_id)

    def update_provider(self, provider_id: str, **fields: Any) -> dict[str, Any]:
        if provider_id not in VALID_PROVIDERS:
            raise ValueError("unknown provider")
        allowed = {
            "state", "installed", "authentication", "version", "quota", "billing",
            "paused", "cooldown_until", "last_error", "last_checked_at",
            "observed_runs", "observed_failures", "observed_duration_ms",
            "worker_utilization", "last_success_at", "reset_at", "rate_limit_state",
            "quota_remaining_pct", "capabilities", "confidence", "source",
            "failure_streak", "recovery_stage",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unsupported provider fields: {sorted(unknown)}")
        if "state" in fields and fields["state"] not in VALID_PROVIDER_STATES:
            raise ValueError("invalid provider state")
        updates = {}
        for k, v in fields.items():
            if k in {"installed", "paused"}:
                updates[k] = 1 if v else 0
            elif k == "capabilities":
                updates["capabilities_json"] = json.dumps(v)
            elif k == "last_error" and isinstance(v, str):
                updates[k] = redact_text(v)[:500]
            else:
                updates[k] = v
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        with closing(self.connect()) as db:
            db.execute(f"UPDATE providers SET {set_sql} WHERE id = ?", (*updates.values(), provider_id))
            db.commit()
        return self.get_provider(provider_id)

    # --- Checkpoints, Handoffs & Dynamic Roles ---
    def add_checkpoint(
        self,
        task_id: str,
        provider: str,
        summary: str,
        *,
        completed_criteria: list[str] | None = None,
        remaining_criteria: list[str] | None = None,
        modified_files: list[str] | None = None,
    ) -> dict[str, Any]:
        cid = f"chk-{secrets.token_hex(4)}"
        now = utc_now()
        clean_summary = redact_text(summary)
        with closing(self.connect()) as db:
            db.execute(
                """INSERT INTO checkpoints (id, task_id, provider, summary, completed_criteria_json, remaining_criteria_json, modified_files_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cid,
                    task_id,
                    provider,
                    clean_summary,
                    json.dumps(completed_criteria or []),
                    json.dumps(remaining_criteria or []),
                    json.dumps(modified_files or []),
                    now,
                ),
            )
            db.commit()
        return {
            "id": cid,
            "task_id": task_id,
            "provider": provider,
            "summary": clean_summary,
            "completed_criteria": completed_criteria or [],
            "remaining_criteria": remaining_criteria or [],
            "modified_files": modified_files or [],
            "created_at": now,
        }

    def list_checkpoints(self, task_id: str | None = None) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            if task_id:
                rows = db.execute("SELECT * FROM checkpoints WHERE task_id = ? ORDER BY created_at DESC", (task_id,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM checkpoints ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["completed_criteria"] = json.loads(item.pop("completed_criteria_json") or "[]")
            item["remaining_criteria"] = json.loads(item.pop("remaining_criteria_json") or "[]")
            item["modified_files"] = json.loads(item.pop("modified_files_json") or "[]")
            out.append(item)
        return out

    def add_handoff(
        self,
        *,
        project_id: str,
        task_id: str,
        previous_provider: str,
        new_provider: str | None,
        failover_reason: str,
        status: str = "completed",
        base_sha: str | None = None,
        checkpoint_id: str | None = None,
        modified_files: list[str] | None = None,
        git_diff: str = "",
        completed_work: str = "",
        remaining_work: str = "",
        test_results: str = "not_run",
        known_errors: str = "",
        acceptance_criteria: list[str] | None = None,
        context_packet: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        hid = f"hof-{secrets.token_hex(4)}"
        now = utc_now()
        clean_diff = redact_text(git_diff)[:12000]
        clean_reason = redact_text(failover_reason)
        clean_completed = redact_text(completed_work)
        clean_remaining = redact_text(remaining_work)
        clean_errors = redact_text(known_errors)
        packet_str = redact_text(json.dumps(context_packet or {}))
        with closing(self.connect()) as db:
            db.execute(
                """INSERT INTO handoffs (
                    id, project_id, task_id, previous_provider, new_provider, failover_reason, status,
                    base_sha, checkpoint_id, modified_files_json, git_diff, completed_work, remaining_work,
                    test_results, known_errors, acceptance_criteria_json, context_packet_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    hid, project_id, task_id, previous_provider, new_provider, clean_reason, status,
                    base_sha, checkpoint_id, json.dumps(modified_files or []), clean_diff,
                    clean_completed, clean_remaining, redact_text(test_results), clean_errors,
                    json.dumps(acceptance_criteria or []), packet_str, now,
                ),
            )
            db.commit()
        return self.get_handoff(hid)  # type: ignore[return-value]

    def _decode_handoff(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["modified_files"] = json.loads(item.pop("modified_files_json") or "[]")
        item["acceptance_criteria"] = json.loads(item.pop("acceptance_criteria_json") or "[]")
        item["context_packet"] = json.loads(item.pop("context_packet_json") or "{}")
        return item

    def list_handoffs(self, task_id: str | None = None) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            if task_id:
                rows = db.execute("SELECT * FROM handoffs WHERE task_id = ? ORDER BY created_at DESC", (task_id,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM handoffs ORDER BY created_at DESC").fetchall()
        return [self._decode_handoff(r) for r in rows]

    def get_handoff(self, handoff_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM handoffs WHERE id = ?", (handoff_id,)).fetchone()
        return self._decode_handoff(row) if row else None

    def list_roles(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM roles ORDER BY role ASC").fetchall()
        return [dict(r) for r in rows]

    def set_role(self, role: str, provider: str | None, reason: str) -> dict[str, Any]:
        if role not in DYNAMIC_ROLES:
            raise ValueError(f"unsupported role: {role}")
        if provider is not None and provider not in VALID_PROVIDERS:
            raise ValueError(f"invalid provider: {provider}")
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute(
                "INSERT OR REPLACE INTO roles (role, provider, reason, assigned_at) VALUES (?, ?, ?, ?)",
                (role, provider, redact_text(reason), now),
            )
            db.commit()
        return {"role": role, "provider": provider, "reason": redact_text(reason), "assigned_at": now}

    # --- Events (monotonic SSE source) ---
    def add_event(
        self,
        event_type: str,
        message: str,
        *,
        severity: str = "info",
        project_id: str | None = None,
        task_id: str | None = None,
        provider: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = utc_now()
        clean_msg = redact_text(message)
        meta_str = redact_text(json.dumps(metadata or {}))
        with closing(self.connect()) as db:
            cur = db.execute(
                """INSERT INTO events (ts, project_id, task_id, provider, severity, event_type, message, metadata_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ts, project_id, task_id, provider, severity, event_type, clean_msg, meta_str),
            )
            db.commit()
            event_id = int(cur.lastrowid)
        return {
            "id": event_id,
            "ts": ts,
            "project_id": project_id,
            "task_id": task_id,
            "provider": provider,
            "severity": severity,
            "event_type": event_type,
            "message": clean_msg,
            "metadata": json.loads(meta_str),
        }

    def list_events(
        self,
        *,
        after_id: int = 0,
        limit: int = 100,
        provider: str | None = None,
        project_id: str | None = None,
        task_id: str | None = None,
        severity: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["id > ?"]
        params: list[Any] = [int(after_id)]
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        sql = f"SELECT * FROM events WHERE {' AND '.join(clauses)} ORDER BY id ASC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
            out.append(item)
        return out

    # --- Reviews ---
    def add_review(
        self,
        task_id: str,
        reviewing_provider: str,
        severity: str,
        location: str,
        evidence: str,
        remediation: str,
    ) -> dict[str, Any]:
        if reviewing_provider not in VALID_PROVIDERS:
            raise ValueError("invalid provider")
        if severity not in {"critical", "high", "medium", "low", "info"}:
            raise ValueError("invalid severity")
        rid = f"rev-{secrets.token_hex(4)}"
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute(
                """INSERT INTO reviews (id, task_id, reviewing_provider, severity, location, evidence, remediation, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)""",
                (rid, task_id, reviewing_provider, severity, redact_text(location), redact_text(evidence), redact_text(remediation), now),
            )
            db.commit()
        return {
            "id": rid,
            "task_id": task_id,
            "reviewing_provider": reviewing_provider,
            "severity": severity,
            "location": redact_text(location),
            "evidence": redact_text(evidence),
            "remediation": redact_text(remediation),
            "status": "open",
            "created_at": now,
            "decided_at": None,
        }

    def list_reviews(self, task_id: str | None = None, severity: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self.connect()) as db:
            rows = db.execute(f"SELECT * FROM reviews {where} ORDER BY created_at DESC", params).fetchall()
        return [dict(r) for r in rows]

    def decide_review(self, review_id: str, status: str) -> dict[str, Any]:
        if status not in {"accepted", "dismissed", "remediated", "open"}:
            raise ValueError("invalid review decision")
        now = utc_now()
        with closing(self.connect()) as db:
            cur = db.execute("UPDATE reviews SET status = ?, decided_at = ? WHERE id = ?", (status, now, review_id))
            if cur.rowcount == 0:
                raise KeyError(review_id)
            db.commit()
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        return dict(row)

    # --- Project Memory ---
    def add_memory(self, project_id: str, category: str, title: str, content: str, source: str = "coordinator") -> dict[str, Any]:
        mid = f"mem-{secrets.token_hex(4)}"
        now = utc_now()
        clean_title = redact_text(title)
        clean_content = redact_text(content)
        with closing(self.connect()) as db:
            db.execute(
                "INSERT INTO memory (id, project_id, category, title, content, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (mid, project_id, category, clean_title, clean_content, source, now),
            )
            db.commit()
        return {
            "id": mid, "project_id": project_id, "category": category,
            "title": clean_title, "content": clean_content, "source": source, "created_at": now,
        }

    def list_memory(self, *, project_id: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if query:
            clauses.append("(title LIKE ? OR content LIKE ? OR category LIKE ?)")
            like = f"%{query}%"
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self.connect()) as db:
            rows = db.execute(f"SELECT * FROM memory {where} ORDER BY created_at DESC", params).fetchall()
        return [dict(r) for r in rows]

    # --- Approvals ---
    def add_approval(self, action: str, target: str, reason: str, requested_by: str) -> dict[str, Any]:
        aid = f"apr-{secrets.token_hex(4)}"
        now = utc_now()
        with closing(self.connect()) as db:
            db.execute(
                """INSERT INTO approvals (id, action, target, reason, status, requested_by, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
                (aid, action, redact_text(target), redact_text(reason), requested_by, now),
            )
            db.commit()
        return {
            "id": aid, "action": action, "target": redact_text(target), "reason": redact_text(reason),
            "status": "pending", "requested_by": requested_by, "created_at": now, "decided_at": None,
        }

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            if status:
                rows = db.execute("SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC", (status,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM approvals ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def decide_approval(self, approval_id: str, decision: str) -> dict[str, Any]:
        if decision not in {"approved", "denied"}:
            raise ValueError("invalid decision")
        now = utc_now()
        with closing(self.connect()) as db:
            cur = db.execute("UPDATE approvals SET status = ?, decided_at = ? WHERE id = ?", (decision, now, approval_id))
            if cur.rowcount == 0:
                raise KeyError(approval_id)
            db.commit()
            row = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return dict(row)

    # --- Settings & Audit ---
    def get_settings(self) -> dict[str, Any]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT key, value_json FROM settings").fetchall()
        out = dict(DEFAULT_SETTINGS)
        for r in rows:
            out[r["key"]] = json.loads(r["value_json"])
        return out

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS)
        unknown = set(updates) - allowed
        if unknown:
            raise ValueError(f"unsupported settings: {sorted(unknown)}")
        if "fresh_chat_per_topic" in updates and not isinstance(updates["fresh_chat_per_topic"], bool):
            raise ValueError("fresh_chat_per_topic must be a boolean")
        with closing(self.connect()) as db:
            for k, v in updates.items():
                db.execute("INSERT OR REPLACE INTO settings (key, value_json) VALUES (?, ?)", (k, json.dumps(v)))
            db.commit()
        return self.get_settings()

    # --- Observed provider telemetry (real run outcomes only; feeds adaptive routing, hedging and synthesizer choice) ---
    @staticmethod
    def _telemetry_values(provider: str, stats) -> tuple[float, float, float]:
        if provider not in VALID_PROVIDERS:
            raise ValueError("unknown telemetry provider")
        values = stats["runs"], stats["ok"], stats["avg_ms"]
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("invalid telemetry values")
        runs, ok, avg_ms = values
        if ok > runs:
            raise ValueError("successes exceed runs")
        return float(runs), float(ok), float(avg_ms)

    def load_provider_telemetry(self) -> dict[str, dict[str, float]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT provider, runs, ok, avg_ms FROM provider_telemetry").fetchall()
        result = {}
        for row in rows:
            try:
                runs, ok, avg_ms = self._telemetry_values(row["provider"], row)
            except (ValueError, OverflowError):
                continue  # One corrupt row must not erase healthy providers' timing history.
            result[row["provider"]] = {"runs": runs, "ok": ok, "avg_ms": avg_ms}
        return result

    def save_provider_telemetry(self, provider: str, stats: dict[str, float]) -> None:
        runs, ok, avg_ms = self._telemetry_values(provider, stats)
        with closing(self.connect()) as db:
            db.execute(
                "INSERT OR REPLACE INTO provider_telemetry (provider, runs, ok, avg_ms, updated_at) VALUES (?, ?, ?, ?, ?)",
                (provider, runs, ok, avg_ms, self._thread_timestamp()),
            )
            db.commit()

    def audit(self, actor: str, action: str, target: str, detail: str) -> None:
        with closing(self.connect()) as db:
            db.execute(
                "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?, ?, ?, ?, ?)",
                (utc_now(), actor, action, redact_text(target), redact_text(detail)),
            )
            db.commit()

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 500)),)).fetchall()
        return [dict(r) for r in rows]



class StoreThreadStore:
    """ThreadStore adapter (CONTRACT.md section 5) backed by SQLite WAL Store.

    Kept separate from Store so `list_events(message_id, after_seq)` never collides
    with legacy `Store.list_events(after_id, limit, ...)`.
    """

    def __init__(self, store: Store):
        self._store = store

    def create_thread(self, project_id: str, title: str | None = None) -> dict[str, Any]:
        return self._store.create_thread(project_id, title)

    def list_threads(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return self._store.list_threads(project_id=project_id, limit=limit)

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        return self._store.get_thread(thread_id)

    def list_messages(self, thread_id: str) -> list[dict[str, Any]]:
        return self._store.list_messages(thread_id)

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        return self._store.get_message(message_id)

    def save_message(self, message: dict[str, Any]) -> None:
        self._store.save_message(message)

    def append_event(self, message_id: str, event: dict[str, Any]) -> int:
        return self._store.append_event(message_id, event)

    def list_events(self, message_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        return self._store.list_message_events(message_id, after_seq=after_seq)
