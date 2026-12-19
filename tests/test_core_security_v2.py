"""Core-security V2 tests: portable config, execution mode, worktree grouping, ThreadStore, and 3-AI failover."""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

from nexus.config import load_config
from nexus.execution_mode import ProviderExecutionMode, require_execution_mode
from nexus.failover import FailoverController
from nexus.projects import scan_root
from nexus.store import Store, StoreThreadStore


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


class _FakeAdapter:
    def __init__(self, provider_id: str, mode: ProviderExecutionMode):
        self.provider_id = provider_id
        self.mode = mode

    def health(self) -> dict:
        return {"id": self.provider_id, "mode": self.mode.value}

    def execute(self, prompt: str, worktree: Path, *, session_id: str | None = None, timeout_seconds: int = 300):
        return {"ok": True}


class CoreSecurityV2Tests(unittest.TestCase):
    def test_portable_config_and_execution_mode_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(
                '{"workspace_roots": ["codex=./repos"], "execution_mode": "local_cli", "executables": {"claude": "./bin/claude.exe"}}',
                encoding="utf-8",
            )
            cfg = load_config({"NEXUS_CONFIG": str(cfg_path)})
            self.assertEqual(cfg.execution_mode, ProviderExecutionMode.LOCAL_CLI)
            self.assertEqual(cfg.executables["claude"], (Path(tmp) / "bin" / "claude.exe").resolve())
            self.assertTrue(cfg.workspace_roots[0].startswith("codex="))

            ok_adapter = _FakeAdapter("claude", ProviderExecutionMode.LOCAL_CLI)
            require_execution_mode(ok_adapter, ProviderExecutionMode.LOCAL_CLI)
            with self.assertRaises(ValueError):
                require_execution_mode(ok_adapter, ProviderExecutionMode.BYOK_API)

    def test_scan_folds_linked_worktrees_and_skips_orphan_worktree_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_repo = root / "DemoRepo"
            main_repo.mkdir()
            _git(main_repo, "init")
            (main_repo / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            _git(main_repo, "add", ".")
            _git(main_repo, "commit", "-m", "init")

            wt_root = root / "DemoRepo-worktrees"
            wt_root.mkdir()
            linked_wt = wt_root / "lane-a"
            _git(main_repo, "worktree", "add", "-b", "lane-a", str(linked_wt))

            orphan = wt_root / "stale-orphan"
            orphan.mkdir()
            (orphan / "pyproject.toml").write_text("[project]\nname='orphan'\n", encoding="utf-8")

            scan = scan_root(root, "codex")
            names = [p["name"] for p in scan.projects]
            self.assertEqual(names, ["DemoRepo"])
            self.assertGreaterEqual(len(scan.projects[0]["worktrees"]), 2)

    def test_thread_store_contract_persists_and_redacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "nexus.sqlite3"
            store = Store(db_path)
            thr = store.create_thread("nexus", "Test sk-1234567890abcdefghij")
            self.assertNotIn("sk-1234567890abcdefghij", thr["title"])
            self.assertEqual(thr["message_count"], 0)

            msg = {
                "id": "msg_001",
                "thread_id": thr["id"],
                "created_at": "2026-12-19T12:00:00Z",
                "status": "running",
                "prompt": "Check key sk-1234567890abcdefghij",
                "project_id": "nexus",
                "mode": "council",
                "preset": "balanced",
                "simulated": True,
                "provider_configs": {},
                "agents": {},
                "synthesis": None,
                "failover": [],
                "diff": None,
            }
            store.save_message(msg)
            seq1 = store.append_event("msg_001", {"type": "agent_started", "provider": "claude"})
            seq2 = store.append_event("msg_001", {"type": "agent_delta", "text": "tok=sk-1234567890abcdefghij"})
            self.assertEqual((seq1, seq2), (1, 2))

            reopened = Store(db_path)
            ts = StoreThreadStore(reopened)
            self.assertEqual(ts.get_thread(thr["id"])["message_count"], 1)
            self.assertEqual(ts.list_threads("nexus")[0]["last_mode"], "council")
            loaded = ts.get_message("msg_001")
            self.assertNotIn("sk-1234567890abcdefghij", loaded["prompt"])
            events = ts.list_events("msg_001", after_seq=1)
            self.assertEqual(len(events), 1)
            self.assertNotIn("sk-1234567890abcdefghij", events[0]["text"])
            # Legacy Store.list_events(after_id=...) must remain intact!
            self.assertIsInstance(reopened.list_events(after_id=0), list)

    def test_three_way_dry_run_failover_preserves_git_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            _git(repo, "init")
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "base")
            base_sha = _git(repo, "rev-parse", "HEAD")

            (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
            (repo / "extra.py").write_text("y = 3\n", encoding="utf-8")

            store = Store(root / "nexus.sqlite3")
            for pid in ("claude", "antigravity", "codex"):
                store.update_provider(pid, state="available", installed=True, authentication="signed_in")
            store.update_settings({"provider_order": ["claude", "antigravity", "codex"], "auto_failover": True})
            store.add_task(
                "t-chain",
                "claude",
                "Implement handler",
                [],
                project_id="demo",
                allowed_paths=["app.py", "extra.py"],
                base_sha=base_sha,
                branch="nexus/claude/t-chain",
                worktree=str(repo),
            )
            fc = FailoverController(store)

            # Simulated 429/quota exhaustion on claude -> hands off to antigravity
            r1 = fc.record_outage("claude", state="quota_exhausted", reason="HTTP 429 simulated", confidence="cli_observed", source="simulated")
            self.assertEqual(store.get_task("t-chain")["provider"], "antigravity")
            self.assertEqual(len(r1["transfers"]), 1)
            h1 = store.list_handoffs("t-chain")[0]
            self.assertIn("app.py", h1["modified_files"])
            self.assertIn("extra.py", h1["modified_files"])
            self.assertEqual(h1["context_packet"]["git_checkpoint"]["head_sha"], base_sha)

            # Simulated quota exhaustion on antigravity -> hands off to codex
            r2 = fc.record_outage("antigravity", state="quota_exhausted", reason="HTTP 429 simulated", confidence="cli_observed", source="simulated")
            self.assertEqual(store.get_task("t-chain")["provider"], "codex")
            self.assertEqual(len(r2["transfers"]), 1)
            self.assertEqual(len(store.list_handoffs("t-chain")), 2)


if __name__ == "__main__":
    unittest.main()
