"""Safe Git worktree inspection (read-only by default) and branch validation helpers."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
from typing import Any

from .redaction import redact_text

PROTECTED_BRANCHES = frozenset({"main", "master", "production", "release"})
_SAFE_REF_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,120}$")


def _run_git(repo_path: Path, *args: str, timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_path),
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def inspect_repository(repo_path: Path, *, max_commits: int = 15, diff_base: str | None = None) -> dict[str, Any]:
    """Read-only snapshot of branches, worktrees, recent commits, changed files, and bounded diff."""
    resolved = repo_path.resolve()
    if not resolved.exists() or not (resolved / ".git").exists():
        return {"available": False, "repo_path": str(resolved), "reason": "not_a_git_repository"}

    branch_res = _run_git(resolved, "rev-parse", "--abbrev-ref", "HEAD")
    head_res = _run_git(resolved, "rev-parse", "--short", "HEAD")
    wt_res = _run_git(resolved, "worktree", "list", "--porcelain")
    branches_res = _run_git(resolved, "for-each-ref", "--format=%(refname:short)|%(objectname:short)", "refs/heads")
    status_res = _run_git(resolved, "status", "--porcelain=v1")
    log_res = _run_git(resolved, "log", f"-n{max(1, min(int(max_commits), 50))}", "--format=%h|%an|%ai|%s")

    worktrees: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in wt_res.stdout.splitlines():
        if not line.strip():
            if cur:
                worktrees.append(cur)
                cur = {}
            continue
        key, _, val = line.partition(" ")
        cur[key] = val.strip()
    if cur:
        worktrees.append(cur)

    branches = []
    for line in branches_res.stdout.splitlines():
        if "|" in line:
            name, sha = line.split("|", 1)
            branches.append({"name": name, "sha": sha, "protected": name in PROTECTED_BRANCHES})

    commits = []
    for line in log_res.stdout.splitlines():
        parts = line.split("|", 3)
        if len(parts) == 4:
            commits.append({"sha": parts[0], "author": parts[1], "date": parts[2], "subject": redact_text(parts[3])})

    changed_files = [line.strip() for line in status_res.stdout.splitlines() if line.strip()]
    conflicts = [line for line in changed_files if line[:2] in {"UU", "AA", "DD", "DU", "UD", "AU", "UA"}]

    diff_text = ""
    if diff_base and _SAFE_REF_RE.match(diff_base):
        diff_res = _run_git(resolved, "diff", "--no-color", f"{diff_base}..HEAD")
        if diff_res.returncode == 0:
            diff_text = redact_text(diff_res.stdout[:20000])
    else:
        diff_res = _run_git(resolved, "diff", "--no-color")
        if diff_res.returncode == 0:
            diff_text = redact_text(diff_res.stdout[:20000])

    return {
        "available": True,
        "repo_path": str(resolved),
        "branch": branch_res.stdout.strip() if branch_res.returncode == 0 else "unknown",
        "head_sha": head_res.stdout.strip() if head_res.returncode == 0 else "unknown",
        "branches": branches,
        "worktrees": worktrees,
        "commits": commits,
        "changed_files": changed_files,
        "conflicts": conflicts,
        "diff": diff_text,
        "read_only": True,
    }


def validate_branch_name(branch: str) -> str:
    if not _SAFE_REF_RE.match(branch) or ".." in branch or branch.endswith("/"):
        raise ValueError(f"invalid branch name: {branch!r}")
    leaf = branch.rsplit("/", 1)[-1]
    if branch in PROTECTED_BRANCHES or leaf in PROTECTED_BRANCHES:
        raise ValueError(f"refusing direct work on protected branch: {branch!r}")
    return branch
