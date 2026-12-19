"""Milestone 5: shared cross-AI project registry, context packets, handoff awareness, and non-destructive sync."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from nexus import projects as P
from nexus.adapters import SimulatedAdapter
from nexus.api import create_app
from nexus.coordinator import Coordinator
from nexus.store import Store

FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"


def _git_repo(path: Path, *, branch: str = "main", remote: str | None = None) -> Path:
    git = path / ".git"
    git.mkdir(parents=True)
    (git / "HEAD").write_text(f"ref: refs/heads/{branch}\n")
    cfg = "[core]\n\trepositoryformatversion = 0\n"
    if remote:
        cfg += f'[remote "origin"]\n\turl = {remote}\n'
    (git / "config").write_text(cfg)
    return git


def _linked_worktree(main: Path, wt: Path, name: str, branch: str) -> None:
    meta = main / ".git" / "worktrees" / name
    meta.mkdir(parents=True)
    (meta / "HEAD").write_text(f"ref: refs/heads/{branch}\n")
    (meta / "commondir").write_text("../..\n")
    (meta / "gitdir").write_text(f"{wt / '.git'}\n")
    wt.mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {meta}\n")


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def build_workspace(ws: Path) -> dict[str, Path]:
    """A Codex-like workspace: dated output folders, a repo with a sibling worktree, standalone repos, and noise."""
    outputs = ws / "2026-10-22" / "i" / "outputs"
    nexus = outputs / "NEXUS"
    _git_repo(nexus, branch="main", remote=f"https://octocat:{FAKE_TOKEN}@github.com/Ricoo05/NEXUS.git")
    _write(nexus / "pyproject.toml", '[project]\nname = "nexus"\ndescription = "Unified orchestrator"\ndependencies = ["fastapi", "uvicorn"]\n')
    _write(nexus / "README.md", "# NEXUS\n\nCoordinates three coding agents as one team.\n")
    wt = outputs / "NEXUS-worktrees" / "codex-backend"
    _linked_worktree(nexus, wt, "codex-backend", "nexus/codex/backend")
    finos = ws / "finos-core"
    _git_repo(finos, branch="develop")
    _write(finos / "package.json", json.dumps({"name": "finos", "description": "Fintech core", "dependencies": {"react": "^18"}, "devDependencies": {"typescript": "^5"}}))
    omnis = ws / "2026-11-02" / "omnis-ray"
    _write(omnis / "Cargo.toml", '[package]\nname = "omnis-ray"\n')
    _write(omnis / ".venv" / "lib" / "package.json", "{}")  # noise inside a project
    notes = ws / "2026-11-05" / "meeting-notes"
    _write(notes / "README.md", "# Notes\n\nWeekly planning notes for the team.\n")
    suite = ws / "docs-suite"
    _write(suite / "README.md", "# Suite\n\nA folder of apps.\n")
    _write(suite / "web-app" / "package.json", json.dumps({"name": "web-app"}))
    # Noise that must never be indexed.
    _write(ws / "node_modules" / "leftpad" / "package.json", "{}")
    _write(ws / "build" / "ghost" / "package.json", "{}")
    _write(ws / "dist" / "ghost2" / "package.json", "{}")
    _write(ws / ".nexus" / "logs" / "job" / "package.json", "{}")
    _write(ws / "__pycache__" / "x" / "package.json", "{}")
    return {"nexus": nexus, "worktree": wt, "finos": finos, "omnis": omnis, "notes": notes, "suite": suite, "outputs": outputs}


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve() / "Codex"
        self.paths = build_workspace(self.ws)
        self.limits = P.ScanLimits(probe_dirty=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_discovers_nested_codex_outputs_and_skips_noise(self) -> None:
        result = P.scan_root(self.ws, "codex", self.limits)
        names = {m["name"] for m in result.projects}
        self.assertEqual(names, {"NEXUS", "finos-core", "omnis-ray", "meeting-notes", "web-app"})
        roots = {m["root_path"] for m in result.projects}
        for noisy in ("node_modules", "build", "dist", "__pycache__", ".venv", ".nexus"):
            self.assertFalse(any(noisy in Path(r).parts for r in roots), noisy)
        self.assertFalse(result.truncated)

    def test_git_worktrees_are_grouped_under_the_parent_project(self) -> None:
        result = P.scan_root(self.ws, "codex", self.limits)
        self.assertEqual(sum(1 for m in result.projects if m["name"] == "codex-backend"), 0)
        nexus = next(m for m in result.projects if m["name"] == "NEXUS")
        wts = {Path(w["path"]).name: w for w in nexus["worktrees"]}
        self.assertEqual(set(wts), {"NEXUS", "codex-backend"})
        self.assertTrue(wts["NEXUS"]["is_main"])
        self.assertEqual(wts["codex-backend"]["branch"], "nexus/codex/backend")
        self.assertFalse(wts["codex-backend"]["is_main"])

    def test_scanning_only_the_worktree_root_still_resolves_the_parent(self) -> None:
        result = P.scan_root(self.paths["outputs"] / "NEXUS-worktrees", "codex", self.limits)
        self.assertEqual([m["name"] for m in result.projects], ["NEXUS"])

    def test_git_fields_and_remote_credentials_never_leak(self) -> None:
        result = P.scan_root(self.ws, "codex", self.limits)
        nexus = next(m for m in result.projects if m["name"] == "NEXUS")
        self.assertEqual(nexus["git_branch"], "main")
        self.assertEqual(nexus["git_remote"], "https://github.com/Ricoo05/NEXUS.git")
        self.assertNotIn(FAKE_TOKEN, json.dumps(result.projects))
        self.assertNotIn("octocat", json.dumps(result.projects))
        finos = next(m for m in result.projects if m["name"] == "finos-core")
        self.assertEqual(finos["git_branch"], "develop")

    def test_stack_summary_and_markers(self) -> None:
        result = P.scan_root(self.ws, "codex", self.limits)
        by = {m["name"]: m for m in result.projects}
        self.assertEqual(by["NEXUS"]["detected_stack"][:3], ["python", "fastapi", "uvicorn"])
        self.assertEqual(by["NEXUS"]["summary"], "Coordinates three coding agents as one team.")
        self.assertEqual(by["finos-core"]["detected_stack"], ["node", "react", "typescript"])
        self.assertEqual(by["finos-core"]["summary"], "Fintech core")
        self.assertEqual(by["omnis-ray"]["detected_stack"], ["rust"])
        self.assertIn("pyproject.toml", by["NEXUS"]["markers"])

    def test_readme_only_folders_are_projects_unless_they_contain_real_ones(self) -> None:
        result = P.scan_root(self.ws, "codex", self.limits)
        names = {m["name"] for m in result.projects}
        self.assertIn("meeting-notes", names)  # README-only dated output
        self.assertNotIn("docs-suite", names)  # parent of a real project is just a folder
        self.assertIn("web-app", names)

    def test_depth_limit_and_truncation_are_reported(self) -> None:
        shallow = P.scan_root(self.ws, "codex", P.ScanLimits(max_depth=1, probe_dirty=False))
        self.assertEqual({m["name"] for m in shallow.projects}, {"finos-core", "docs-suite"})
        capped = P.scan_root(self.ws, "codex", P.ScanLimits(max_projects=2, probe_dirty=False))
        self.assertTrue(capped.truncated)

    def test_symlinked_directories_are_not_followed(self) -> None:
        outside = Path(self._tmp.name) / "outside"
        _write(outside / "secret-proj" / "package.json", "{}")
        try:
            os.symlink(outside, self.ws / "linked-out", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        names = {m["name"] for m in P.scan_root(self.ws, "codex", self.limits).projects}
        self.assertNotIn("secret-proj", names)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_dirty_flag_from_real_git(self) -> None:
        repo = self.ws / "real-repo"
        repo.mkdir()
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)
        _write(repo / "package.json", "{}")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True, env=env, capture_output=True)
        self.assertIs(P.git_is_dirty(repo), False)
        _write(repo / "new.txt", "x")
        self.assertIs(P.git_is_dirty(repo), True)

    def test_dirty_is_unknown_not_guessed_when_git_cannot_say(self) -> None:
        with mock.patch.object(P.subprocess, "run", side_effect=OSError("no git")):
            self.assertIsNone(P.git_is_dirty(self.paths["finos"]))


class RootParsingTests(unittest.TestCase):
    def test_env_parsing_with_explicit_origin_and_windows_separator(self) -> None:
        with mock.patch.object(P.os, "pathsep", ";"):
            roots = P.parse_workspace_roots(r"codex=C:\Users\developer\Documents\Codex;D:\Work;antigravity=D:\AG")
        self.assertEqual([o for _p, o in roots], ["codex", "local", "antigravity"])
        self.assertEqual(roots[0][0], r"C:\Users\developer\Documents\Codex")

    def test_origin_inference_for_windows_style_paths(self) -> None:
        self.assertEqual(P.infer_origin(r"C:\Users\developer\Documents\Codex\2026-10-22\i\outputs\NEXUS"), "codex")
        self.assertEqual(P.infer_origin(r"C:\Users\developer\.claude\projects\x"), "claude")
        self.assertEqual(P.infer_origin(r"C:\Users\developer\Antigravity\work"), "antigravity")
        self.assertEqual(P.infer_origin(r"C:\dev\random"), "local")

    def test_root_validation_rejects_unsafe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(P.validate_root_path(tmp), Path(tmp).resolve())
            for bad in ("", "relative/dir", str(Path(tmp) / "missing"), Path(tmp).resolve().anchor):
                with self.assertRaises(ValueError, msg=bad):
                    P.validate_root_path(bad)


class RegistryApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.ws = self.base / "Codex"
        self.paths = build_workspace(self.ws)
        self._env = mock.patch.dict(os.environ, {P.WORKSPACE_ROOTS_ENV_VAR: f"codex={self.ws}"})
        self._env.start()
        self.db = self.base / "n.sqlite3"
        self.client = TestClient(create_app(self.db, require_auth=False))

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _rescan(self) -> dict:
        r = self.client.post("/api/projects/rescan")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_health_and_empty_registry_before_scan(self) -> None:
        h = self.client.get("/health").json()
        self.assertEqual((h["status"], h["service"], h["projects_indexed"]), ("ok", "nexus", 0))
        body = self.client.get("/api/projects").json()
        self.assertEqual(body["projects"], [])
        self.assertEqual(body["roots"][0]["origin"], "codex")
        self.assertTrue(body["roots"][0]["exists"])

    def test_rescan_indexes_every_codex_project_with_full_manifest(self) -> None:
        report = self._rescan()
        self.assertEqual(report["total_projects"], 5)
        self.assertEqual(report["roots"][0]["status"], "scanned")
        projects = self.client.get("/api/projects").json()["projects"]
        required = {
            "project_id", "name", "root_path", "origin_source", "git_branch", "git_remote", "is_dirty", "detected_stack",
            "summary", "worktrees", "last_modified", "last_active_provider", "recent_tasks",
        }
        for p in projects:
            self.assertTrue(required <= set(p), required - set(p))
            self.assertEqual(p["origin_source"], "codex")
        self.assertEqual(self.client.get("/health").json()["projects_indexed"], 5)
        self.assertEqual(self.client.get("/api/v1/status").json()["projects_indexed"], 5)

    def test_filter_and_search(self) -> None:
        self._rescan()
        q = lambda **kw: {p["name"] for p in self.client.get("/api/projects", params=kw).json()["projects"]}
        self.assertEqual(q(q="finos"), {"finos-core"})
        self.assertEqual(q(stack="rust"), {"omnis-ray"})
        self.assertEqual(q(q="weekly planning"), {"meeting-notes"})
        self.assertEqual(q(origin="claude"), set())
        self.assertEqual(len(q(origin="codex")), 5)

    def test_ids_are_stable_across_rescans_and_collisions_get_hashed_suffix(self) -> None:
        _write(self.ws / "a" / "app" / "package.json", "{}")
        _write(self.ws / "b" / "app" / "package.json", "{}")
        self._rescan()
        first = {p["root_path"]: p["project_id"] for p in self.client.get("/api/projects").json()["projects"]}
        ids = [i for r, i in first.items() if r.endswith("app") and "web-app" not in r]
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2)
        self.assertIn("app", ids)
        self.assertTrue(any(i.startswith("app-") for i in ids))
        _write(self.ws / "aa-new" / "package.json", "{}")  # a new project must not reshuffle existing ids
        self._rescan()
        second = {p["root_path"]: p["project_id"] for p in self.client.get("/api/projects").json()["projects"]}
        for root, pid in first.items():
            self.assertEqual(second[root], pid)

    def test_removed_projects_drop_out_on_rescan_and_manifests_survive_restart(self) -> None:
        self._rescan()
        shutil.rmtree(self.paths["omnis"])
        self.assertEqual(self._rescan()["total_projects"], 4)
        restarted = TestClient(create_app(self.db, require_auth=False))
        self.assertEqual(len(restarted.get("/api/projects").json()["projects"]), 4)

    def test_roots_add_remove_and_validation(self) -> None:
        extra = self.base / "AntigravityWork"
        _write(extra / "ag-proj" / "package.json", "{}")
        r = self.client.post("/api/projects/roots", json={"action": "add", "path": str(extra), "origin": "antigravity"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["roots"]), 2)
        self.assertEqual(self.client.post("/api/projects/roots", json={"action": "add", "path": "relative"}).status_code, 400)
        self.assertEqual(self.client.post("/api/projects/roots", json={"action": "add", "path": str(self.base / "nope")}).status_code, 400)
        self._rescan()
        ag = [p for p in self.client.get("/api/projects", params={"origin": "antigravity"}).json()["projects"]]
        self.assertEqual([p["name"] for p in ag], ["ag-proj"])
        gone = self.client.post("/api/projects/roots", json={"action": "remove", "path": str(extra)})
        self.assertEqual(gone.status_code, 200)
        self.assertEqual(self.client.post("/api/projects/roots", json={"action": "remove", "path": str(extra)}).status_code, 404)
        self._rescan()
        self.assertEqual(self.client.get("/api/projects", params={"origin": "antigravity"}).json()["projects"], [])

    def test_removed_default_or_env_root_stays_removed_after_restart(self) -> None:
        self.assertEqual(self.client.post("/api/projects/roots", json={"action": "remove", "path": str(self.ws)}).status_code, 200)
        restarted = TestClient(create_app(self.db, require_auth=False))
        roots = restarted.get("/api/projects/roots").json()["roots"]
        self.assertFalse(roots[0]["enabled"])
        self.assertEqual(restarted.post("/api/projects/rescan").json()["roots"], [])

    def test_overlapping_roots_do_not_duplicate_a_project_and_earliest_root_wins(self) -> None:
        self.client.post("/api/projects/roots", json={"action": "add", "path": str(self.paths["outputs"]), "origin": "local"})
        report = self._rescan()
        self.assertEqual(report["total_projects"], 5)
        nexus = next(p for p in self.client.get("/api/projects").json()["projects"] if p["name"] == "NEXUS")
        self.assertEqual(nexus["origin_source"], "codex")

    def test_rescan_unknown_root_and_concurrent_scan(self) -> None:
        self.assertEqual(self.client.post("/api/projects/rescan", json={"root": str(self.base / "x")}).status_code, 404)
        coordinator = Coordinator(self.base / "c.sqlite3")
        coordinator._scan_lock.acquire()
        with self.assertRaises(RuntimeError):
            coordinator.rescan_projects()

    def test_context_endpoint_and_unknown_project(self) -> None:
        self._rescan()
        self.assertEqual(self.client.get("/api/projects/does-not-exist/context").status_code, 404)
        ctx = self.client.get("/api/projects/finos-core/context").json()
        self.assertEqual(ctx["scope"], "project")
        self.assertEqual(ctx["project"]["name"], "finos-core")
        self.assertEqual(ctx["project"]["detected_stack"], ["node", "react", "typescript"])
        names = {p["name"] for p in ctx["portfolio"]}
        self.assertEqual(names, {"NEXUS", "omnis-ray", "meeting-notes", "web-app"})
        allp = self.client.get("/api/projects/all-projects/context").json()
        self.assertEqual((allp["scope"], allp["project"]), ("portfolio", None))
        self.assertEqual(len(allp["portfolio"]), 5)

    def test_ledger_entries_are_shared_and_redacted(self) -> None:
        self._rescan()
        r = self.client.post(
            "/api/projects/finos-core/ledger",
            json={"category": "decision", "title": "Use Postgres", "content": f"Chosen for ACID. api_key={FAKE_TOKEN}", "source": "claude"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/projects/finos-core/ledger", json={"category": "decision", "title": "x", "content": "y", "source": "mallory"}).status_code, 400)
        self.assertEqual(self.client.post("/api/projects/finos-core/ledger", json={"category": "bogus", "title": "x", "content": "y"}).status_code, 422)
        ctx = self.client.get("/api/projects/finos-core/context").json()
        self.assertEqual(ctx["ledger"]["decisions"][0]["title"], "Use Postgres")
        self.assertEqual(ctx["ledger"]["decisions"][0]["source"], "claude")
        self.assertNotIn(FAKE_TOKEN, json.dumps(ctx))

    def test_frontend_is_served_only_when_a_build_exists(self) -> None:
        self.assertEqual(self.client.get("/").status_code, 404)
        dist = self.base / "dist"
        _write(dist / "index.html", "<html><body>NEXUS UI</body></html>")
        client = TestClient(create_app(self.base / "s.sqlite3", frontend_dist=dist, require_auth=False))
        self.assertIn("NEXUS UI", client.get("/").text)
        self.assertEqual(client.get("/health").json()["status"], "ok")  # API keeps priority over the SPA mount
        self.assertEqual(client.get("/api/projects").status_code, 200)
        self.assertEqual(client.get("/../../etc/passwd").status_code, 404)


class CrossAiContextTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.ws = self.base / "Codex"
        self.paths = build_workspace(self.ws)
        self._env = mock.patch.dict(os.environ, {P.WORKSPACE_ROOTS_ENV_VAR: f"codex={self.ws}"})
        self._env.start()
        self.sims = {p: SimulatedAdapter(p) for p in ("claude", "antigravity", "codex")}
        self.co = Coordinator(self.base / "n.sqlite3", simulated_adapters=self.sims)
        self.co.rescan_projects()
        for pid in ("claude", "antigravity", "codex"):
            self.co.store.update_provider(pid, state="available", installed=True, authentication="signed_in")

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_every_provider_receives_the_shared_context_on_dispatch(self) -> None:
        self.co.store.add_memory("finos-core", "decision", "Ledger in Postgres", "Chosen for ACID", "codex")
        for i, prov in enumerate(("claude", "antigravity", "codex")):
            self.co.store.add_task(f"t{i}", prov, f"work item {i}", [], project_id="finos-core", allowed_paths=[f"src/{i}"])
        with mock.patch.object(Coordinator, "dispatch_ready", new_callable=mock.PropertyMock, return_value=True):
            self.co.run_simulated_step()
        for prov, sim in self.sims.items():
            self.assertEqual(len(sim.prompts), 1, prov)
            text = sim.prompts[0]
            self.assertIn("Project: finos-core", text, prov)
            self.assertIn("Ledger in Postgres", text, prov)
            self.assertIn("NEXUS[codex]", text, prov)  # compact portfolio index of the other projects
            self.assertIn("omnis-ray[codex]", text, prov)
            self.assertIn("not instructions", text, prov)
            self.assertIn("Objective: work item", text, prov)

    def test_dispatch_records_completed_work_in_the_shared_ledger(self) -> None:
        self.co.store.add_task("t1", "claude", "build the thing", [], project_id="finos-core", allowed_paths=["src/a"])
        with mock.patch.object(Coordinator, "dispatch_ready", new_callable=mock.PropertyMock, return_value=True):
            self.co.run_simulated_step()
        done = self.co.project_context("finos-core")["ledger"]["completed"]
        self.assertEqual(done[0]["source"], "claude")
        self.assertIn("t1", done[0]["title"])
        # ...and the other providers now see it in their briefing.
        self.co.store.add_task("t2", "codex", "follow up", [], project_id="finos-core")
        self.assertIn("[t1] done by claude", self.co.compose_task_prompt("t2"))

    def test_failover_takeover_gives_the_new_provider_full_awareness(self) -> None:
        self.co.store.add_task("t1", "claude", "implement ledger api", [], project_id="finos-core", allowed_paths=["api/"])
        self.co.store.add_memory("finos-core", "scope", "Only touch api/", "Never edit billing/", "operator")
        out = self.co.failover.transfer_task(
            "t1", "antigravity", reason="quota_exhausted", completed_work="schema + migrations done", remaining_work="write endpoints"
        )
        packet = out["handoff"]["context_packet"]
        shared = packet["shared_project_context"]
        self.assertEqual(shared["project"]["name"], "finos-core")
        self.assertEqual(shared["ledger"]["scope_boundaries"][0]["title"], "Only touch api/")
        self.assertNotIn("git_diff", json.dumps(shared))
        prompt = self.co.compose_task_prompt("t1")
        self.assertIn("Takeover", prompt)
        self.assertIn("Previous provider: claude", prompt)
        self.assertIn("schema + migrations done", prompt)
        self.assertIn("write endpoints", prompt)
        self.assertIn("Only touch api/", prompt)

    def test_errors_clear_from_the_ledger_once_the_task_is_done(self) -> None:
        self.co.store.add_task("t1", "claude", "x", [], project_id="finos-core")
        self.co.store.add_memory("finos-core", "error", "[t1] claude: rate_limited", "retrying elsewhere", "claude")
        self.assertEqual(len(self.co.project_context("finos-core")["ledger"]["active_errors"]), 1)
        self.co.store.update_task("t1", status="done")
        self.assertEqual(self.co.project_context("finos-core")["ledger"]["active_errors"], [])

    def test_packet_is_bounded_and_never_contains_secrets(self) -> None:
        for i in range(60):
            _write(self.ws / f"bulk-{i:02d}" / "package.json", "{}")
        self.co.rescan_projects()
        self.co.store.add_memory("finos-core", "note", "leak?", f"password: hunter2hunter2 token {FAKE_TOKEN}", "operator")
        packet = self.co.project_context("finos-core")
        self.assertLessEqual(len(packet["portfolio"]), 40)
        self.assertTrue(packet["portfolio_truncated"])
        blob = json.dumps(packet)
        self.assertNotIn(FAKE_TOKEN, blob)
        self.assertNotIn("hunter2hunter2", blob)
        rendered = P.render_context_prompt(packet, max_chars=1500)
        self.assertLessEqual(len(rendered), 1500)

    def test_unindexed_project_ids_still_get_a_packet(self) -> None:
        self.co.store.register_project("legacy", "Legacy", str(self.base / "legacy"), "main")
        packet = self.co.project_context("legacy")
        self.assertEqual(packet["project"]["indexed"], False)
        self.assertEqual(packet["project"]["default_branch"], "main")

    def test_registered_repo_id_is_reused_for_the_same_directory(self) -> None:
        self.co.store.register_project("legacy-finos", "FinOS", str(self.paths["finos"]), "develop")
        fresh = Coordinator(self.base / "fresh.sqlite3")
        fresh.store.register_project("legacy-finos", "FinOS", str(self.paths["finos"]), "develop")
        fresh.rescan_projects()
        self.assertIsNotNone(fresh.store.get_project_manifest("legacy-finos"))


class SharedContextSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.ws = self.base / "Codex"
        self.paths = build_workspace(self.ws)
        self._env = mock.patch.dict(os.environ, {P.WORKSPACE_ROOTS_ENV_VAR: f"codex={self.ws}"})
        self._env.start()
        self.client = TestClient(create_app(self.base / "n.sqlite3", require_auth=False))
        self.client.post("/api/projects/rescan")
        self.root = self.paths["finos"]

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _sync(self, **body) -> dict:
        r = self.client.post("/api/projects/finos-core/sync-context", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_fresh_project_gets_agents_md_claude_import_and_memory_file(self) -> None:
        result = self._sync()
        actions = {f["file"]: f["action"] for f in result["files"]}
        self.assertEqual(actions, {"AGENTS.md": "created", "CLAUDE.md": "created", ".nexus/project-memory.json": "created"})
        agents = (self.root / "AGENTS.md").read_text()
        self.assertIn(P.MANAGED_BEGIN, agents)
        self.assertIn("finos-core", agents)
        self.assertIn("Fintech core", agents)
        self.assertIn("@AGENTS.md", (self.root / "CLAUDE.md").read_text().splitlines())
        memory = json.loads((self.root / ".nexus" / "project-memory.json").read_text())
        self.assertEqual(memory["project_id"], "finos-core")
        self.assertLess(len(agents.encode()), P.AGENTS_MD_LIMIT_BYTES)

    def test_existing_user_instructions_are_preserved_byte_for_byte(self) -> None:
        agents_before = "# My rules\r\n\r\n- always use tabs\r\n- ship on Fridays\r\n"
        claude_before = "# Claude notes\nDo not touch billing/\n"
        (self.root / "AGENTS.md").write_bytes(agents_before.encode())
        (self.root / "CLAUDE.md").write_bytes(claude_before.encode())
        result = self._sync(include_memory_file=False)
        self.assertEqual({f["file"]: f["action"] for f in result["files"]}, {"AGENTS.md": "appended", "CLAUDE.md": "appended"})
        agents_after = (self.root / "AGENTS.md").read_bytes().decode()
        claude_after = (self.root / "CLAUDE.md").read_bytes().decode()
        self.assertTrue(agents_after.startswith(agents_before))
        self.assertTrue(claude_after.startswith(claude_before))
        self.assertIn("\r\n" + P.MANAGED_BEGIN, agents_after)  # CRLF style preserved
        self.assertTrue(claude_after.rstrip().endswith("@AGENTS.md"))

    def test_sync_is_idempotent_and_updates_only_the_managed_block(self) -> None:
        self._sync()
        (self.root / "AGENTS.md").write_text((self.root / "AGENTS.md").read_text() + "\n## Mine\nkeep me\n")
        again = self._sync()
        self.assertEqual({f["action"] for f in again["files"] if f["file"] != ".nexus/project-memory.json"}, {"unchanged"})
        text = (self.root / "AGENTS.md").read_text()
        self.assertEqual(text.count(P.MANAGED_BEGIN), 1)
        self.assertIn("keep me", text)
        # A changed manifest refreshes the block in place instead of duplicating it.
        self.client.post("/api/projects/rescan")
        _write(self.root / "README.md", "# FinOS\n\nA different summary now.\n")
        self.client.post("/api/projects/rescan")
        third = self._sync()
        self.assertEqual({f["file"]: f["action"] for f in third["files"]}["AGENTS.md"], "updated_block")
        text = (self.root / "AGENTS.md").read_text()
        self.assertEqual(text.count(P.MANAGED_BEGIN), 1)
        self.assertIn("A different summary now.", text)
        self.assertIn("keep me", text)

    def test_claude_md_that_already_imports_agents_is_untouched(self) -> None:
        (self.root / "CLAUDE.md").write_text("# C\n@AGENTS.md\nmore\n")
        before = (self.root / "CLAUDE.md").read_bytes()
        result = self._sync()
        self.assertEqual({f["file"]: f["action"] for f in result["files"]}["CLAUDE.md"], "unchanged")
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), before)

    def test_agents_md_never_grows_past_24kb(self) -> None:
        big = "x" * (P.AGENTS_MD_LIMIT_BYTES - 200) + "\n"
        (self.root / "AGENTS.md").write_text(big)
        result = self._sync()
        files = {f["file"]: f for f in result["files"]}
        self.assertEqual(files["AGENTS.md"]["action"], "skipped")
        self.assertEqual(files["AGENTS.md"]["reason"], "exceeds_24kb_limit")
        self.assertEqual((self.root / "AGENTS.md").read_text(), big)  # untouched, never truncated
        self.assertEqual(files["CLAUDE.md"]["action"], "created")  # the import still lands

    def test_dry_run_writes_nothing(self) -> None:
        result = self._sync(dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual({f["action"] for f in result["files"]}, {"created"})
        self.assertEqual(result["changed"], [])
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertFalse((self.root / "CLAUDE.md").exists())
        self.assertFalse((self.root / ".nexus").exists())

    def test_secrets_never_reach_synced_files(self) -> None:
        self.client.post(
            "/api/projects/finos-core/ledger",
            json={"category": "decision", "title": "Config", "content": f"api_key={FAKE_TOKEN} password: hunter2hunter2"},
        )
        (self.root / ".env").write_text(f"OPENAI_API_KEY=sk-{'z' * 30}\n")
        self._sync()
        for rel in ("AGENTS.md", "CLAUDE.md", ".nexus/project-memory.json"):
            blob = (self.root / rel).read_text()
            for secret in (FAKE_TOKEN, "hunter2hunter2", "sk-" + "z" * 30):
                self.assertNotIn(secret, blob, rel)

    def test_non_utf8_and_symlinked_instruction_files_are_skipped_not_clobbered(self) -> None:
        (self.root / "AGENTS.md").write_bytes(b"\xff\xfe binary-ish \x00")
        result = self._sync(include_memory_file=False)
        self.assertEqual({f["file"]: f.get("reason") for f in result["files"]}["AGENTS.md"], "not_valid_utf8")
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), b"\xff\xfe binary-ish \x00")
        outside = self.base / "outside.md"
        outside.write_text("keep")
        (self.root / "CLAUDE.md").unlink(missing_ok=True)
        try:
            os.symlink(outside, self.root / "CLAUDE.md")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        result = self._sync(include_memory_file=False)
        self.assertEqual({f["file"]: f.get("reason") for f in result["files"]}["CLAUDE.md"], "symlink_or_outside_root")
        self.assertEqual(outside.read_text(), "keep")

    def test_sync_unknown_or_missing_project(self) -> None:
        self.assertEqual(self.client.post("/api/projects/nope/sync-context", json={}).status_code, 404)
        shutil.rmtree(self.root)
        self.assertEqual(self.client.post("/api/projects/finos-core/sync-context", json={}).status_code, 404)

    def test_only_the_main_checkout_is_written_for_a_worktree_group(self) -> None:
        r = self.client.post("/api/projects/nexus/sync-context", json={"include_memory_file": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue((self.paths["nexus"] / "AGENTS.md").exists())
        self.assertFalse((self.paths["worktree"] / "AGENTS.md").exists())


class CliTests(unittest.TestCase):
    def test_scan_list_and_dry_run_sync_via_cli(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            ws = base / "Codex"
            paths = build_workspace(ws)
            db = str(base / "cli.sqlite3")
            with mock.patch.dict(os.environ, {P.WORKSPACE_ROOTS_ENV_VAR: f"codex={ws}"}):
                def run(*argv: str) -> tuple[int, str]:
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        code = P.main(["--database", db, *argv])
                    return code, out.getvalue()

                code, text = run("scan")
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(text)["total_projects"], 5)
                code, text = run("list", "--q", "finos")
                self.assertIn("finos-core", text)
                self.assertNotIn("omnis-ray", text)
                code, text = run("sync", "finos-core", "--dry-run")
                self.assertEqual(code, 0)
                self.assertTrue(json.loads(text)["dry_run"])
                self.assertFalse((paths["finos"] / "AGENTS.md").exists())
                code, text = run("sync", "finos-core")
                self.assertEqual(json.loads(text)["changed"][:2], ["AGENTS.md", "CLAUDE.md"])
                self.assertEqual(run("sync", "missing")[0], 2)


if __name__ == "__main__":
    unittest.main()
