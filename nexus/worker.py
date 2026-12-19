"""Fail-closed isolated worker execution harness and completion validator.

Connects per-task Git worktrees, Windows AppContainer execution, streaming event parsing,
post-run diff scope verification, and `nexus.completion.v1` artifact generation.
Real dispatch REFUSES to execute unless `in_container_auth_verified=True`.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any

from .planning import normalized_path
from .redaction import redact_text
from .worktrees import validate_branch_name


def verify_scope_paths(
    changed_files: list[str],
    allowed_paths: list[str],
    excluded_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Verify changed relative paths stay strictly inside allowed_paths and outside excluded_paths."""
    norm_allowed = [normalized_path(p) for p in allowed_paths]
    norm_excluded = [normalized_path(p) for p in (excluded_paths or [])]
    out_of_scope: list[str] = []
    excluded_hits: list[str] = []

    for raw in changed_files:
        try:
            target = normalized_path(raw)
        except ValueError:
            out_of_scope.append(raw)
            continue
        if not any(target == a or target.startswith(a + "/") for a in norm_allowed):
            out_of_scope.append(raw)
        if any(target == e or target.startswith(e + "/") for e in norm_excluded):
            excluded_hits.append(raw)

    return {
        "ok": not out_of_scope and not excluded_hits,
        "changed_files": changed_files,
        "out_of_scope": out_of_scope,
        "excluded_hits": excluded_hits,
    }


def collect_worktree_changes(worktree: Path, base_sha: str | None = None) -> list[str]:
    """Return sorted committed (since base_sha) and uncommitted/untracked files inside worktree."""
    changed: set[str] = set()
    if base_sha:
        diff = subprocess.run(
            ["git", "diff", "--name-only", f"{base_sha}..HEAD"],
            cwd=str(worktree),
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        if diff.returncode == 0:
            changed.update(line.strip() for line in diff.stdout.splitlines() if line.strip())

    status = subprocess.run(
        ["git", "status", "--porcelain=v1", "-uall"],
        cwd=str(worktree),
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if status.returncode == 0:
        for line in status.stdout.splitlines():
            if len(line) >= 4:
                entry = line[3:].strip()
                if " -> " in entry:
                    old_p, new_p = entry.split(" -> ", 1)
                    changed.update([old_p.strip('"'), new_p.strip('"')])
                else:
                    changed.add(entry.strip('"'))
    return sorted(changed)


def build_completion_artifact(
    *,
    task_id: str,
    lease_id: str,
    status: str,
    summary: str,
    artifacts: list[str],
    verification: list[dict[str, str]],
) -> dict[str, Any]:
    """Produce a `nexus.completion.v1` schema-conformant completion artifact."""
    if status not in {"completed", "failed", "blocked", "cancelled"}:
        raise ValueError(f"invalid completion status: {status}")
    for check in verification:
        if check.get("result") not in {"pass", "fail", "not_run"}:
            raise ValueError(f"invalid verification result: {check!r}")
    return {
        "schema_version": 1,
        "task_id": task_id,
        "lease_id": lease_id,
        "status": status,
        "summary": redact_text(summary) or "no summary",
        "artifacts": artifacts,
        "verification": verification,
    }


def guard_real_dispatch(
    *,
    branch: str,
    in_container_auth_verified: bool,
    isolation_boundary_ok: bool,
) -> None:
    """Fail-closed guard preventing real worker launch before isolation + auth + safe branch are verified."""
    validate_branch_name(branch)
    if not isolation_boundary_ok:
        raise PermissionError("isolation_unavailable: AppContainer boundary self-test has not passed")
    if not in_container_auth_verified:
        raise PermissionError("auth_unverified: official in-container provider sign-in is required before dispatch")
