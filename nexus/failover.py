"""Independent deterministic quota-aware failover, handoff, recovery, and dynamic role controller.

Operates completely without AI inference calls — remains fully operational even when
every provider (Claude, Antigravity, Codex) is unavailable. Never fabricates quota metrics, reset times,
or hidden chain-of-thought reasoning.
"""
from __future__ import annotations

from pathlib import Path
import os
import re
import subprocess
import threading
from typing import Any

from .router import compute_backoff_seconds, next_cooldown_iso, resolve_provider_order, select_provider
from .projects import build_context_packet
from .store import DYNAMIC_ROLES, ROLE_PREFERENCES, Store, utc_now

UNAVAILABLE_STATES = frozenset({"quota_exhausted", "auth_required", "permission_blocked", "offline"})


def evaluate_quota_threshold(
    remaining_pct: float | None,
    *,
    warning_pct: float = 20.0,
    critical_pct: float = 10.0,
) -> str:
    """Evaluate quota health only when a reliable numeric measurement exists."""
    if remaining_pct is None:
        return "unknown"
    val = float(remaining_pct)
    if val <= 0:
        return "exhausted"
    if val < critical_pct:
        return "critical"
    if val < warning_pct:
        return "warning"
    return "normal"


def _safe_git_snapshot(worktree: str | None, base_sha: str | None = None) -> tuple[list[str], str, str | None]:
    """Read the task's current Git checkpoint and include both committed and staged edits."""
    if not worktree:
        return [], "", None
    wt = Path(worktree)
    if not wt.exists() or not (wt / ".git").exists():
        return [], "", None
    # Disable optional index writes and external diff/fsmonitor helpers on the host.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    def git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-c", "core.fsmonitor=false", *args], cwd=wt, env=env,
                stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                capture_output=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return result.stdout if result.returncode == 0 else ""

    sha = git("rev-parse", "--verify", "HEAD").strip()
    base = base_sha if base_sha and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", base_sha) else "HEAD"
    files = git("diff", "--name-only", "--no-ext-diff", "--no-textconv", "--no-renames", "-z", base, "--")
    files += git("ls-files", "--others", "--exclude-standard", "-z", "--")
    diff = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", base, "--")
    return sorted(set(files.rstrip("\0").split("\0")) - {""}), diff[:12000], sha or None


class FailoverController:
    """Deterministic bidirectional failover, checkpointing, dynamic roles, and recovery."""

    def __init__(self, store: Store, provider_order: str | tuple[str, ...] | None = None):
        self.store = store
        self._explicit_order = provider_order
        self._lock = threading.RLock()

    @property
    def provider_order(self) -> tuple[str, ...]:
        """Failover order: CLI flag > NEXUS_PROVIDER_ORDER env var > stored setting > claude,antigravity,codex."""
        return resolve_provider_order(self._explicit_order, settings_value=self.store.get_settings().get("provider_order"))

    def is_provider_eligible(self, provider: dict[str, Any], now_iso: str | None = None) -> bool:
        ts = now_iso or utc_now()
        if provider.get("paused"):
            return False
        if provider.get("installed") is False and provider.get("state", "unknown") == "unknown":
            return False  # never verified (e.g. CLI not detected yet): must not receive work
        if provider.get("state") in UNAVAILABLE_STATES:
            return False
        cooldown = provider.get("cooldown_until")
        if cooldown and cooldown > ts:
            return False
        settings = self.store.get_settings()
        level = evaluate_quota_threshold(
            provider.get("quota_remaining_pct"),
            warning_pct=float(settings.get("quota_warning_pct", 20)),
            critical_pct=float(settings.get("quota_critical_pct", 10)),
        )
        if level in {"critical", "exhausted"}:
            return False
        return True

    def eligible_providers(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        ts = now_iso or utc_now()
        order = {pid: i for i, pid in enumerate(self.provider_order)}
        eligible = [p for p in self.store.list_providers() if self.is_provider_eligible(p, ts)]
        return sorted(eligible, key=lambda p: order.get(p["id"], len(order)))

    def record_outage(
        self,
        provider_id: str,
        *,
        state: str,
        reason: str,
        confidence: str = "cli_observed",
        source: str = "execution_event",
        reset_at: str | None = None,
        quota_remaining_pct: float | None = None,
        reconcile_tasks: bool = True,
    ) -> dict[str, Any]:
        """Update registry state for a provider outage, reconcile dynamic roles, and optionally transfer tasks."""
        with self._lock:
            return self._record_outage_locked(
                provider_id,
                state=state,
                reason=reason,
                confidence=confidence,
                source=source,
                reset_at=reset_at,
                quota_remaining_pct=quota_remaining_pct,
                reconcile_tasks=reconcile_tasks,
            )

    def _record_outage_locked(
        self,
        provider_id: str,
        *,
        state: str,
        reason: str,
        confidence: str = "cli_observed",
        source: str = "execution_event",
        reset_at: str | None = None,
        quota_remaining_pct: float | None = None,
        reconcile_tasks: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        settings = self.store.get_settings()
        current = self.store.get_provider(provider_id)
        streak = int(current.get("failure_streak", 0)) + 1
        cooldown_secs = compute_backoff_seconds(streak - 1, base_seconds=int(settings.get("cooldown_seconds", 60)))
        cooldown_until = reset_at or next_cooldown_iso(cooldown_secs)
        rate_state = "limited" if state in {"rate_limited", "quota_exhausted"} else current.get("rate_limit_state", "unknown")

        quota_label = current.get("quota", "unknown")
        if state == "quota_exhausted":
            quota_label = "exhausted"
        elif quota_remaining_pct is not None:
            quota_label = f"{quota_remaining_pct:.1f}%"

        updated = self.store.update_provider(
            provider_id,
            state=state,
            quota=quota_label,
            quota_remaining_pct=quota_remaining_pct,
            rate_limit_state=rate_state,
            cooldown_until=cooldown_until,
            reset_at=reset_at,
            last_error=reason,
            last_checked_at=now,
            confidence=confidence,
            source=source,
            failure_streak=streak,
            recovery_stage=0,
        )
        self.store.add_event(
            "provider.outage",
            f"Provider {provider_id} marked {state} ({confidence}/{source}): {reason}",
            severity="warning" if state == "rate_limited" else "error",
            provider=provider_id,
            metadata={"confidence": confidence, "source": source, "reset_at": reset_at},
        )
        self.store.audit("failover_controller", "provider.outage", provider_id, f"{state} ({confidence}): {reason}")

        role_changes = self.reconcile_roles(reason=f"{provider_id} unavailable ({state})")
        transfers: list[dict[str, Any]] = []
        if reconcile_tasks:
            transfers = self.transfer_eligible_tasks(provider_id, reason=f"{provider_id} {state}: {reason}")
        return {
            "provider": updated,
            "role_changes": role_changes,
            "transfers": transfers,
        }

    def reconcile_roles(self, *, reason: str = "availability change") -> list[dict[str, Any]]:
        """Dynamically reassign roles so no provider is a permanent single point of failure.

        A role keeps its provider while that provider is eligible (running work is never disrupted);
        otherwise it moves to the first eligible provider in the role's preference list, falling back
        to the failover order. With nobody eligible, roles are paused (unassigned).
        """
        eligible = self.eligible_providers()
        eligible_ids = [p["id"] for p in eligible]
        changes: list[dict[str, Any]] = []
        current_roles = {r["role"]: r for r in self.store.list_roles()}

        if not eligible_ids:
            # Keep roles recorded as unassigned/waiting while preserving project state.
            for rname in DYNAMIC_ROLES:
                if current_roles[rname]["provider"] is not None:
                    changes.append(self.store.set_role(rname, None, f"paused: no eligible provider ({reason})"))
            return changes

        for rname in DYNAMIC_ROLES:
            current = current_roles[rname]["provider"]
            if current in eligible_ids:
                continue
            prefs = ROLE_PREFERENCES.get(rname, ())
            target = next((p for p in prefs if p in eligible_ids), eligible_ids[0])
            if current is None:
                updated = self.store.set_role(rname, target, f"restored after recovery: {reason}")
                changes.append(updated)
                self.store.add_event("role.restored", f"Role {rname} restored to {target}", provider=target)
            else:
                updated = self.store.set_role(rname, target, f"failover to {target}: {reason}")
                changes.append(updated)
                self.store.add_event(
                    "role.reassigned",
                    f"Role {rname} reassigned to {target} ({reason})",
                    severity="warning",
                    provider=target,
                )
        return changes

    def simulate_outage(self, provider_id: str, *, state: str = "quota_exhausted") -> dict[str, Any]:
        """Read-only what-if: where would tasks and roles go if `provider_id` went down? Mutates nothing."""
        if provider_id not in {p["id"] for p in self.store.list_providers()}:
            raise ValueError("unknown provider")
        now = utc_now()
        mode = str(self.store.get_settings().get("routing_mode", "autonomous"))
        order = self.provider_order
        hypothetical = [dict(p, state=state) if p["id"] == provider_id else dict(p) for p in self.store.list_providers()]
        eligible_ids = [p["id"] for p in sorted(hypothetical, key=lambda p: order.index(p["id"]) if p["id"] in order else len(order))
                        if self.is_provider_eligible(p, now)]
        task_plan: list[dict[str, Any]] = []
        for task in self.store.list_tasks():
            if task["provider"] != provider_id or task["status"] not in {"planned", "ready", "leased", "running"}:
                continue
            alt = select_provider(task["objective"], hypothetical, mode=mode, now_iso=now, order=order)
            target = alt.provider if alt and alt.provider != provider_id else None
            task_plan.append({
                "task_id": task["id"],
                "status": task["status"],
                "outcome": "transfer" if target else "paused_no_provider",
                "target_provider": target,
                "reason": alt.reason if alt and target else "no other eligible provider",
            })
        role_plan: list[dict[str, Any]] = []
        for role in self.store.list_roles():
            current = role["provider"]
            if current in eligible_ids:
                continue
            prefs = ROLE_PREFERENCES.get(role["role"], ())
            target = next((p for p in prefs if p in eligible_ids), eligible_ids[0] if eligible_ids else None)
            if target != current:
                role_plan.append({"role": role["role"], "from": current, "to": target})
        return {
            "dry_run": True,
            "mutations": 0,
            "provider_id": provider_id,
            "assumed_state": state,
            "routing_mode": mode,
            "failover_order": list(order),
            "eligible_after": eligible_ids,
            "task_plan": task_plan,
            "role_plan": role_plan,
        }

    def create_handoff_package(
        self,
        task: dict[str, Any],
        *,
        previous_provider: str,
        new_provider: str | None,
        reason: str,
        status: str = "completed",
        completed_work: str = "",
        remaining_work: str = "",
        test_results: str = "not_run",
        known_errors: str = "",
    ) -> dict[str, Any]:
        """Build a bounded, secret-redacted cross-provider handoff package + durable checkpoint."""
        modified_files, git_diff, head_sha = _safe_git_snapshot(task.get("worktree"), task.get("base_sha"))
        mem_items = self.store.list_memory(project_id=task["project_id"])[:5]
        context_packet = {
            "project_id": task["project_id"],
            "task_id": task["id"],
            "objective": task["objective"],
            "allowed_paths": task["allowed_paths"],
            "dependencies": task["dependencies"],
            "routing_reason": task.get("routing_reason", ""),
            "git_checkpoint": {"base_sha": task.get("base_sha"), "head_sha": head_sha, "branch": task.get("branch")},
            "relevant_memory": [{"title": m["title"], "category": m["category"]} for m in mem_items],
            "note": "Observable engineering artifacts only; no hidden model reasoning or credentials.",
            "shared_project_context": build_context_packet(
                self.store, task["project_id"], portfolio_limit=15, ledger_limit=4, handoff_limit=3
            ),
        }
        checkpoint = self.store.add_checkpoint(
            task["id"],
            previous_provider,
            summary=completed_work or f"Checkpointed during failover from {previous_provider} ({reason})",
            completed_criteria=[completed_work] if completed_work else [],
            remaining_criteria=[remaining_work or task["objective"]],
            modified_files=modified_files,
        )
        handoff = self.store.add_handoff(
            project_id=task["project_id"],
            task_id=task["id"],
            previous_provider=previous_provider,
            new_provider=new_provider,
            failover_reason=reason,
            status=status,
            base_sha=task.get("base_sha"),
            checkpoint_id=checkpoint["id"],
            modified_files=modified_files,
            git_diff=git_diff,
            completed_work=completed_work,
            remaining_work=remaining_work or task["objective"],
            test_results=test_results,
            known_errors=known_errors,
            acceptance_criteria=[task["objective"]],
            context_packet=context_packet,
        )
        self.store.add_event(
            "handoff.created",
            f"Handoff {handoff['id']} created for {task['id']}: {previous_provider} -> {new_provider or 'paused'} ({status})",
            severity="warning",
            project_id=task["project_id"],
            task_id=task["id"],
            provider=new_provider or previous_provider,
            metadata={"handoff_id": handoff["id"], "checkpoint_id": checkpoint["id"]},
        )
        return handoff

    def transfer_task(
        self,
        task_id: str,
        target_provider: str,
        *,
        reason: str,
        force_manual: bool = False,
        completed_work: str = "",
        remaining_work: str = "",
        test_results: str = "not_run",
        known_errors: str = "",
    ) -> dict[str, Any]:
        """Transactionally transfer a single task with checkpoint + handoff package."""
        with self._lock:
            return self._transfer_task_locked(
                task_id,
                target_provider,
                reason=reason,
                force_manual=force_manual,
                completed_work=completed_work,
                remaining_work=remaining_work,
                test_results=test_results,
                known_errors=known_errors,
            )

    def _transfer_task_locked(
        self,
        task_id: str,
        target_provider: str,
        *,
        reason: str,
        force_manual: bool = False,
        completed_work: str = "",
        remaining_work: str = "",
        test_results: str = "not_run",
        known_errors: str = "",
    ) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(task_id)
        if task["status"] in {"done", "cancelled"}:
            raise ValueError(f"cannot transfer task in terminal status '{task['status']}'")
        prev = task["provider"]
        if prev == target_provider:
            raise ValueError("task is already assigned to target provider")
        if not force_manual and not self.is_provider_eligible(self.store.get_provider(target_provider)):
            raise ValueError(f"target provider '{target_provider}' is not eligible")

        handoff = self.create_handoff_package(
            task,
            previous_provider=prev,
            new_provider=target_provider,
            reason=reason,
            status="completed",
            completed_work=completed_work,
            remaining_work=remaining_work,
            test_results=test_results,
            known_errors=known_errors,
        )
        # Clear any stale lease so dual execution is impossible.
        updated = self.store.update_task(
            task_id,
            provider=target_provider,
            status="planned",
            lease_id=None,
            lease_expires_at=None,
            failover_count=int(task["failover_count"]) + 1,
            routing_reason=f"transferred {prev} -> {target_provider}: {reason}",
        )
        self.store.audit("failover_controller", "task.transfer", task_id, f"{prev} -> {target_provider} ({handoff['id']})")
        return {"task": updated, "handoff": handoff}

    def transfer_eligible_tasks(self, unavailable_provider: str, *, reason: str) -> list[dict[str, Any]]:
        """Transfer eligible unfinished tasks off an unavailable provider respecting auto_failover & mode."""
        settings = self.store.get_settings()
        auto_enabled = bool(settings.get("auto_failover", True))
        mode = str(settings.get("routing_mode", "autonomous"))
        providers = self.store.list_providers()
        results: list[dict[str, Any]] = []

        for task in self.store.list_tasks():
            if task["provider"] != unavailable_provider:
                continue
            if task["status"] not in {"planned", "ready", "leased", "running"}:
                continue

            alt = select_provider(task["objective"], providers, mode=mode, now_iso=utc_now(), order=self.provider_order)
            if not alt or alt.provider == unavailable_provider:
                # No other eligible provider -> preserve state & pause safely!
                handoff = self.create_handoff_package(
                    task,
                    previous_provider=unavailable_provider,
                    new_provider=None,
                    reason=f"no eligible provider: {reason}",
                    status="paused_no_provider",
                )
                self.store.update_task(
                    task["id"],
                    status="blocked",
                    lease_id=None,
                    lease_expires_at=None,
                    routing_reason=f"paused: no eligible provider ({reason})",
                )
                results.append({"task_id": task["id"], "status": "paused_no_provider", "handoff_id": handoff["id"]})
                continue

            if not auto_enabled or mode == "manual":
                # Create pending approval + handoff instead of auto-transferring!
                apr = self.store.add_approval(
                    "failover_transfer",
                    task["id"],
                    f"Approve transferring {task['id']} from {unavailable_provider} to {alt.provider}: {reason}",
                    "failover_controller",
                )
                handoff = self.create_handoff_package(
                    task,
                    previous_provider=unavailable_provider,
                    new_provider=alt.provider,
                    reason=reason,
                    status="pending_approval",
                )
                results.append({
                    "task_id": task["id"],
                    "status": "pending_approval",
                    "target_provider": alt.provider,
                    "approval_id": apr["id"],
                    "handoff_id": handoff["id"],
                })
                continue

            outcome = self.transfer_task(task["id"], alt.provider, reason=reason)
            results.append({
                "task_id": task["id"],
                "status": "transferred",
                "target_provider": alt.provider,
                "handoff_id": outcome["handoff"]["id"],
            })

        return results

    def attempt_recovery(self, provider_id: str, *, healthy: bool, force: bool = False) -> dict[str, Any]:
        """Recover a previously unavailable provider safely with cooldown hysteresis."""
        with self._lock:
            return self._attempt_recovery_locked(provider_id, healthy=healthy, force=force)

    def _attempt_recovery_locked(self, provider_id: str, *, healthy: bool, force: bool = False) -> dict[str, Any]:
        now = utc_now()
        p = self.store.get_provider(provider_id)
        if not force and p.get("cooldown_until") and p["cooldown_until"] > now:
            return {"provider": p, "recovered": False, "reason": "cooldown_active"}
        if not healthy:
            streak = int(p.get("failure_streak", 0)) + 1
            settings = self.store.get_settings()
            cd = next_cooldown_iso(compute_backoff_seconds(streak - 1, base_seconds=int(settings.get("cooldown_seconds", 60))))
            updated = self.store.update_provider(provider_id, cooldown_until=cd, failure_streak=streak, last_checked_at=now)
            return {"provider": updated, "recovered": False, "reason": "health_check_failed"}

        # First transition to 'recovering' (gradual allocation stage 1), then 'available'.
        if p["state"] in {"quota_exhausted", "rate_limited", "offline", "auth_required", "permission_blocked"}:
            recovering = self.store.update_provider(
                provider_id,
                state="recovering",
                cooldown_until=None,
                rate_limit_state="ok",
                recovery_stage=1,
                last_checked_at=now,
                failure_streak=0,
            )
            self.store.add_event("provider.recovering", f"Provider {provider_id} passed health check; entering gradual recovery", provider=provider_id)
            self.reconcile_roles(reason=f"{provider_id} recovering")
            return {"provider": recovering, "recovered": True, "stage": "recovering"}

        available = self.store.update_provider(
            provider_id,
            state="available",
            quota="unknown" if p.get("quota") == "exhausted" else p.get("quota", "unknown"),
            cooldown_until=None,
            reset_at=None,
            rate_limit_state="ok",
            recovery_stage=0,
            failure_streak=0,
            last_checked_at=now,
        )
        self.store.add_event("provider.recovered", f"Provider {provider_id} fully recovered and eligible for parallel execution", provider=provider_id)
        self.store.audit("failover_controller", "provider.recover", provider_id, "available")
        self.reconcile_roles(reason=f"{provider_id} recovered")
        return {"provider": available, "recovered": True, "stage": "available"}
