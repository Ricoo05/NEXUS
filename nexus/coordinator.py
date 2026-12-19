"""NEXUS coordinator service: DAG scheduling, failover, leases, reviews, and safety gates."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import secrets
import threading
from typing import Any

from .adapters import AntigravityAdapter, ClaudeAdapter, CodexAdapter, SimulatedAdapter
from . import model_catalog
from .plugins import PluginBroker, discover_servers
from .council import CliRunner, Gate, Launcher, Orchestrator, SimulatedRunner, ThreadStore
from .events_parser import parse_provider_stream
from .failover import FailoverController
from . import projects as projects_mod
from .planning import Task as PlanTask, normalized_path, ready_candidates, scopes_overlap
from .router import (
    compute_backoff_seconds,
    decompose_master_prompt,
    is_provider_available,
    next_cooldown_iso,
    resolve_provider_order,
    select_provider,
)
from .store import VALID_PROVIDERS, Store, StoreThreadStore, utc_now
from .worker import build_completion_artifact, collect_worktree_changes, guard_real_dispatch, verify_scope_paths


class Coordinator:
    """Sole coordinator authority over SQLite WAL ledger, leases, routing, and fail-closed gates."""

    def __init__(
        self,
        database: Path,
        *,
        local_tools: Path | None = None,
        simulated_adapters: dict[str, SimulatedAdapter] | None = None,
        isolation_verified_for_auth: bool = False,
        provider_order: str | tuple[str, ...] | None = None,
        profile_root: Path | None = None,
    ):
        self.store = Store(database)
        self.local_tools = local_tools
        self.isolation_verified_for_auth = isolation_verified_for_auth
        self.simulated_adapters = simulated_adapters or {}
        self._explicit_provider_order = provider_order
        self.auth_reports: dict[str, dict[str, Any]] = {}
        self.claude_adapter = ClaudeAdapter(profile_root=profile_root)
        self.codex_adapter = CodexAdapter()
        self.antigravity_adapter = AntigravityAdapter(local_tools=local_tools)
        self.adapters = {
            "claude": self.claude_adapter,
            "antigravity": self.antigravity_adapter,
            "codex": self.codex_adapter,
        }
        self.failover = FailoverController(self.store, provider_order)
        self._scan_lock = threading.Lock()
        projects_mod.ensure_declared_roots(self.store)
        # Combined-intelligence engine backed by durable SQLite WAL ThreadStore (CONTRACT.md section 5).
        # Real worker launch needs a launcher from the verified isolation layer (`install_launcher`);
        # live runs fail closed unless `dispatch_ready` AND a launcher is installed.
        self.profile_root = profile_root
        self.thread_store: ThreadStore = StoreThreadStore(self.store)
        self.catalog = model_catalog.load_catalog()
        self.flag_support: dict[str, dict[str, bool]] = {}
        self.isolation_preflight: dict[str, Any] | None = None
        self.startup_complete: bool = False
        self._launcher: Launcher | None = None
        self._orchestrator: Orchestrator | None = None
        self._plugins: PluginBroker | None = None

    @property
    def provider_order(self) -> tuple[str, ...]:
        """Failover order: CLI flag > NEXUS_PROVIDER_ORDER env var > stored setting > claude,antigravity,codex."""
        return resolve_provider_order(
            self._explicit_provider_order, settings_value=self.store.get_settings().get("provider_order")
        )

    _AUTH_REPORT_FIELDS = (
        "provider", "profile_name", "appcontainer_sid", "profile_dir", "exit_code", "timed_out",
        "authentication", "credentials_copied", "paid_api_env_stripped", "installed",
        "config_directory", "login_expires_at", "auth_method",
    )

    @staticmethod
    def _effective_state(existing: dict[str, Any], candidate: str, now_iso: str) -> str:
        """Preserve operator pause and active quota/rate-limit cooldowns during discovery refreshes."""
        if candidate == "auth_required":
            return candidate
        cur = existing.get("state", "unknown")
        if existing.get("paused"):
            return cur if cur != "unknown" else candidate
        cd = existing.get("cooldown_until")
        if cur == "quota_exhausted" and (not cd or cd > now_iso):
            return "quota_exhausted"
        if cur == "rate_limited" and cd and cd > now_iso:
            return "rate_limited"
        return candidate

    def run_auth_checks(self) -> dict[str, dict[str, Any]]:
        """Zero-token `auth_setup --check` for every provider inside its isolated AppContainer profile.

        Runs providers in parallel; only whitelisted, non-secret report fields are kept; failures are
        recorded as `unknown`. Updates `providers` SQLite state while preserving pause/quota cooldowns.
        """
        from .auth_setup import probe_isolated_auth  # local import: pulls in the Windows isolation layer
        from .redaction import redact_text

        pids = list(self.provider_order)

        def _check_one(pid: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
            try:
                raw = probe_isolated_auth(pid, local_tools=self.local_tools, profile_root=self.profile_root,
                                          executable=self.adapters[pid].executable)
            except Exception as exc:  # AppContainer is Windows-only; never crash the API on a failed probe
                raw = {"provider": pid, "authentication": "unknown", "credentials_copied": False,
                       "error": f"{type(exc).__name__}: {exc}"}
            report = {k: raw[k] for k in self._AUTH_REPORT_FIELDS if k in raw}
            err = raw.get("error") or raw.get("launch_error")
            if err:
                report["error"] = redact_text(str(err))[:300]
            report["checked_at"] = utc_now()
            return pid, raw, report

        reports: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=max(1, len(pids)), thread_name_prefix="nexus-auth") as pool:
            results = list(pool.map(_check_one, pids))
        now = utc_now()
        for pid, raw, report in results:
            reports[pid] = report
            existing = self.store.get_provider(pid)
            auth = str(report.get("authentication") or "unknown")
            if auth == "signed_in":
                installed = True
                candidate = "available"
            elif auth in {"signed_out", "unsupported_auth_method"}:
                installed = True
                candidate = "auth_required"
            elif raw.get("installed") is False:
                installed = False
                candidate = "offline"
            else:
                installed = bool(existing.get("installed")) or ("exit_code" in raw)
                candidate = str(existing.get("state") or "unknown")
            state = self._effective_state(existing, candidate, now)
            update: dict[str, Any] = {
                "installed": installed,
                "authentication": auth,
                "state": state,
                "last_checked_at": now,
                "confidence": "cli_observed",
                "source": "isolated_appcontainer_check",
            }
            if report.get("error"):
                update["last_error"] = report["error"]
            self.store.update_provider(pid, **update)
        self.auth_reports = reports
        return reports

    def eligible_provider_ids(self) -> list[str]:
        now = utc_now()
        return [p["id"] for p in self.store.list_providers() if is_provider_available(p, now)]

    @property
    def dispatch_ready(self) -> bool:
        settings = self.store.get_settings()
        if settings.get("emergency_stop") or settings.get("pause_all"):
            return False
        # Production dispatch fails closed unless real per-container auth & isolation are verified.
        if not self.simulated_adapters and not self.isolation_verified_for_auth:
            return False
        return True

    @property
    def dispatch_reason(self) -> str:
        settings = self.store.get_settings()
        if settings.get("emergency_stop"):
            return "emergency_stop_active"
        if settings.get("pause_all"):
            return "paused_by_operator"
        if not self.simulated_adapters and not self.isolation_verified_for_auth:
            return "isolation_unavailable"
        return "ready"

    # --- models, threads, council ------------------------------------------------------------------------------------
    def provider_health_view(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for p in self.store.list_providers():
            out[p["id"]] = {
                "installed": bool(p.get("installed")), "authentication": p.get("authentication", "unknown"),
                "state": p.get("state", "unknown"), "quota": p.get("quota", "unknown"), "billing": p.get("billing", "unknown"),
            }
        return out

    def models_payload(self) -> dict[str, Any]:
        return model_catalog.models_payload(self.catalog, health=self.provider_health_view(), verified_flags=self.flag_support)

    def install_launcher(self, launcher: Launcher | None) -> None:
        """Hook for the isolation layer: a callable that runs an argv inside the verified task-scoped OS boundary."""
        self._launcher = launcher
        self._orchestrator = None

    def make_appcontainer_launcher(self) -> Launcher:
        from .provider_boundary import make_launcher
        return make_launcher(self)

    def enable_live_dispatch_if_verified(self) -> dict[str, Any]:
        """Require real auth and OS checks for each installed worker identity."""
        from .isolation import verify_appcontainer_boundary
        from .provider_boundary import verified_auth

        self.isolation_verified_for_auth = False
        self.install_launcher(None)

        def check(pid):
            if not verified_auth(self.auth_reports.get(pid, {}), pid):
                return {"ok": False, "reason": "auth_unverified"}
            try:
                result = verify_appcontainer_boundary(check_outbound=False, provider=pid)
                return {"ok": result.get("ok") is True and result.get("child_spawn_denied") is True,
                        "checks": result.get("child_checks", {}), "spawn_denied": result.get("child_spawn_denied")}
            except Exception as exc:
                return {"ok": False, "reason": type(exc).__name__}

        with ThreadPoolExecutor(max_workers=3) as pool:
            checks = dict(zip(self.adapters, pool.map(check, self.adapters)))
        report = {"ok": all(r["ok"] for r in checks.values()), "providers": checks, "scope": "text_only"}
        self.isolation_preflight = report
        if report.get("ok") is True:
            self.isolation_verified_for_auth = True
            self.install_launcher(self.make_appcontainer_launcher())
            self.store.audit("system", "isolation.preflight_pass", "dispatch", "AppContainer verified; live dispatch unlocked.")
        else:
            self.isolation_verified_for_auth = False
            self.install_launcher(None)
            self.store.audit("system", "isolation.preflight_fail", "dispatch", "Fail-closed: isolation boundary check did not pass.")
        return report

    def probe_cli_flags(self) -> dict[str, dict[str, bool] | None]:
        """Zero-token: ``<cli> --help`` per provider, to learn which model/effort flags the installed CLI really has."""
        from .auth_setup import default_profile_root
        from .isolation import build_worker_env, persistent_appcontainer_profile, run_in_appcontainer

        results: dict[str, dict[str, bool] | None] = {}
        for provider, adapter in self.adapters.items():
            support = None
            if adapter.executable and Path(adapter.executable).is_absolute():
                try:
                    with persistent_appcontainer_profile("nexus.auth." + provider) as (name, ac_sid, sid):
                        home = (self.profile_root or default_profile_root()).resolve() / provider
                        if home.is_dir() and home.resolve() == home.absolute():
                            help_result = run_in_appcontainer(
                                [adapter.executable, "--help"], home, profile_name=name, ac_sid=ac_sid,
                                sid_str=sid, env=build_worker_env(worker_home=home), block_children=True,
                                allow_internet=False, timeout_seconds=10,
                            )
                            if help_result.exit_code == 0:
                                support = model_catalog.parse_help_for_flags(
                                    provider, help_result.stdout + "\n" + help_result.stderr)
                except (OSError, RuntimeError):
                    pass
            results[provider] = support
            if support is not None:
                self.flag_support[provider] = support
        self._orchestrator = None
        return results

    def _council_gate(self) -> Gate:
        if self._launcher is not None and self.dispatch_ready:
            return Gate(True, "ready")
        return Gate(False, self.dispatch_reason if not self.dispatch_ready else "runner_unavailable")

    def _thread_project_context(self, project_id: str) -> str:
        if project_id == "gate-cse-2027":
            return "Private practice library. Never access exam papers, answer keys or drafts."
        try:
            return projects_mod.render_context_prompt(self.project_context(project_id))
        except Exception:  # noqa: BLE001 - advisory only; an unknown project must not break a thread
            return ""

    @property
    def plugins(self) -> PluginBroker:
        """One catalog of every MCP server the three provider CLIs have configured. Reading configs starts nothing."""
        if self._plugins is None:
            config = self.store.path.parent / "plugins.json"
            try:
                raw = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
            except (OSError, ValueError):
                raw = {}
            auto = raw.get("auto_approve", []) if isinstance(raw, dict) else []
            self._plugins = PluginBroker(
                self.store, discover=lambda: discover_servers(nexus_config=config),
                auto_approve=[a for a in auto if isinstance(a, str)],
            )
        return self._plugins

    @property
    def orchestrator(self) -> Orchestrator:
        if self._orchestrator is None:
            live = CliRunner(self.adapters, self._launcher, flag_support=self.flag_support) if self._launcher is not None else None
            self._orchestrator = Orchestrator(
                self.thread_store,
                live_runner=live,
                sim_runner=SimulatedRunner(),
                catalog=self.catalog,
                provider_order=lambda: self.provider_order,
                eligible=lambda: set(self.eligible_provider_ids()),
                gate=self._council_gate,
                project_context=self._thread_project_context,
                worktree_for=None,  # Providers receive text only, never a checkout or project ACE.
                telemetry_load=self.store.load_provider_telemetry,
                telemetry_save=self.store.save_provider_telemetry,
                fresh_topic=lambda: bool(self.store.get_settings().get("fresh_chat_per_topic", True)),
                tools=lambda: self.plugins,
            )
        return self._orchestrator

    def refresh_providers(self) -> list[dict[str, Any]]:
        """Run redacted CLI discovery without calling models or exposing credentials."""
        now = utc_now()
        out = []
        for pid in self.provider_order:
            adapter = self.adapters[pid]
            if self.simulated_adapters and pid not in self.simulated_adapters:
                # Simulation mode must never probe real CLIs; providers without a simulator stay offline.
                out.append(
                    self.store.update_provider(
                        pid, state="offline", installed=False, authentication="unknown", last_checked_at=now
                    )
                )
                continue
            if pid in self.simulated_adapters:
                info = self.simulated_adapters[pid].health()
                out.append(
                    self.store.update_provider(
                        pid,
                        state=info["state"],
                        installed=True,
                        authentication=info["authentication"],
                        version=info["version"],
                        quota=info["quota"],
                        billing=info["billing"],
                        last_checked_at=now,
                    )
                )
                continue
            info = adapter.health()
            auth = info.get("authentication", "unknown")
            state = "unknown"
            if not info.get("installed"):
                state = "offline"
            elif auth in {"signed_out", "unsupported_auth_method"}:
                # unsupported_auth_method: signed in with something other than the subscription login.
                state = "auth_required"
            elif auth == "signed_in":
                state = "available"
            existing = self.store.get_provider(pid)
            state = self._effective_state(existing, state, now)
            out.append(
                self.store.update_provider(
                    pid,
                    state=state,
                    installed=bool(info.get("installed")),
                    authentication=auth,
                    version=info.get("version", "unknown"),
                    quota=info.get("quota", "unknown"),
                    billing=info.get("billing", "unknown"),
                    last_checked_at=now,
                )
            )
        return out

    def submit_master_prompt(self, project_id: str, prompt: str) -> list[dict[str, Any]]:
        """Deterministically decompose a master prompt into a validated DAG and persist it."""
        planned = decompose_master_prompt(
            project_id, prompt, eligible=self.eligible_provider_ids(), order=self.provider_order
        )
        created: list[dict[str, Any]] = []
        for spec in planned:
            # Make IDs unique if similar prompt submitted twice.
            tid = spec["id"]
            if self.store.get_task(tid) is not None:
                suffix = secrets.token_hex(2)
                old_id = tid
                tid = f"{tid}-{suffix}"
                for later in planned:
                    later["dependencies"] = [tid if d == old_id else d for d in later["dependencies"]]
            task = self.store.add_task(
                tid,
                spec["provider"],
                spec["objective"],
                spec["dependencies"],
                project_id=spec["project_id"],
                priority=spec["priority"],
                allowed_paths=spec["allowed_paths"],
                routing_reason=spec["routing_reason"],
            )
            created.append(task)
            self.store.add_event(
                "task.planned",
                f"Planned task {tid} -> {spec['provider']}: {spec['routing_reason']}",
                project_id=project_id,
                task_id=tid,
                provider=spec["provider"],
            )
        self.store.audit("operator", "plan.submit", project_id, f"Created {len(created)} tasks from master prompt.")
        return created

    # --- Shared cross-AI project registry ---
    def rescan_projects(self, only_root: str | None = None) -> dict[str, Any]:
        """Re-scan workspace roots into persisted Project Manifests. Only one scan runs at a time."""
        if not self._scan_lock.acquire(blocking=False):
            raise RuntimeError("scan_in_progress")
        try:
            report = projects_mod.rescan_workspace(self.store, only_root=only_root)
        finally:
            self._scan_lock.release()
        self.store.add_event(
            "projects.rescanned",
            f"Workspace rescan: {report['total_projects']} projects across {len(report['roots'])} roots",
        )
        self.store.audit("operator", "projects.rescan", only_root or "all-roots", f"{report['total_projects']} projects")
        return report

    def project_context(self, project_id: str, *, task: dict[str, Any] | None = None) -> dict[str, Any]:
        return projects_mod.build_context_packet(self.store, project_id, task=task)

    def compose_task_prompt(self, task_id: str) -> str:
        """The exact prompt any provider (claude, antigravity, codex) receives: shared context, takeover state, objective."""
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        return projects_mod.compose_task_prompt(self.store, task)

    def record_ledger(self, project_id: str, category: str, title: str, content: str, source: str) -> dict[str, Any]:
        if category not in projects_mod.LEDGER_CATEGORIES:
            raise ValueError(f"invalid ledger category: {category}")
        return self.store.add_memory(project_id, category, title, content, source)

    def sync_project_context(self, project_id: str, *, dry_run: bool = False, include_memory_file: bool = True) -> dict[str, Any]:
        result = projects_mod.sync_shared_context(
            self.store, project_id, dry_run=dry_run, include_memory_file=include_memory_file
        )
        if not dry_run:
            self.store.audit("operator", "projects.sync_context", project_id, ",".join(result["changed"]) or "no changes")
            self.store.add_event("projects.context_synced", f"Synced shared context for {project_id}: {result['changed'] or 'unchanged'}", project_id=project_id)
        return result

    def run_simulated_step(self, *, lease_seconds: int = 60) -> list[dict[str, Any]]:
        """Deterministic scheduling + failover step for CI/tests using explicitly labeled simulated adapters."""
        if not self.simulated_adapters:
            raise RuntimeError("run_simulated_step requires simulated_adapters; real dispatch fails closed")
        if not self.dispatch_ready:
            return []

        self.store.recover_expired_leases()
        settings = self.store.get_settings()
        providers = self.store.list_providers()
        now = utc_now()
        available_ids = {p["id"] for p in providers if is_provider_available(p, now)}
        all_tasks = self.store.list_tasks()
        outcomes: list[dict[str, Any]] = []

        # Proactive quota-aware failover for planned tasks whose provider is already unavailable.
        for t in list(all_tasks):
            if t["status"] != "planned" or t["provider"] in available_ids:
                continue
            p_state = next((p["state"] for p in providers if p["id"] == t["provider"]), "unknown")
            alt = select_provider(
                t["objective"], providers, mode=str(settings["routing_mode"]), now_iso=now, order=self.provider_order
            )
            if alt and alt.provider != t["provider"]:
                self.store.update_task(
                    t["id"],
                    provider=alt.provider,
                    failover_count=int(t["failover_count"]) + 1,
                    routing_reason=f"failover from {t['provider']} ({p_state}): {alt.reason}",
                )
                self.store.add_event(
                    "task.failover",
                    f"[SIMULATED] {t['id']} failed over {t['provider']} -> {alt.provider} ({p_state})",
                    severity="warning",
                    project_id=t["project_id"],
                    task_id=t["id"],
                    provider=alt.provider,
                    metadata={"simulated": True, "error_class": p_state},
                )
                outcomes.append({"task_id": t["id"], "provider": alt.provider, "status": "requeued_failover", "error_class": p_state})
            else:
                self.store.update_task(t["id"], status="blocked", routing_reason=f"blocked: {t['provider']} {p_state}; no eligible failover provider")
                self.store.add_event(
                    "task.blocked",
                    f"[SIMULATED] {t['id']} blocked: no healthy provider ({p_state})",
                    severity="error",
                    project_id=t["project_id"],
                    task_id=t["id"],
                    provider=t["provider"],
                    metadata={"simulated": True, "error_class": p_state},
                )
                outcomes.append({"task_id": t["id"], "provider": t["provider"], "status": "blocked", "error_class": p_state})

        if any(o["status"] == "requeued_failover" for o in outcomes):
            return outcomes

        all_tasks = self.store.list_tasks()
        plan_tasks = [
            PlanTask(
                id=t["id"],
                project_id=t["project_id"],
                provider=t["provider"],
                dependencies=tuple(t["dependencies"]),
                allowed_paths=tuple(t["allowed_paths"] or ["."]),
                status=t["status"],
            )
            for t in all_tasks
        ]
        ready_ids = ready_candidates(plan_tasks, available_ids)
        for tid in ready_ids:
            task = self.store.get_task(tid)
            if not task:
                continue
            provider_id = task["provider"]
            lease_id = f"lease-{secrets.token_hex(6)}"
            expires_at = (datetime.now(timezone.utc) + timedelta(seconds=lease_seconds)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            if not self.store.acquire_lease(tid, provider_id, lease_id, expires_at):
                continue

            adapter = self.simulated_adapters[provider_id]
            result = adapter.execute_simulated(tid, projects_mod.compose_task_prompt(self.store, task))
            p_row = self.store.get_provider(provider_id)
            if result.status == "completed":
                self.store.release_or_finish_lease(
                    tid, lease_id, new_status="done", verification_status="pass", duration_ms=result.duration_ms
                )
                self.store.update_provider(
                    provider_id,
                    observed_runs=p_row["observed_runs"] + 1,
                    observed_duration_ms=p_row["observed_duration_ms"] + result.duration_ms,
                )
                self.store.add_event(
                    "task.completed",
                    f"[SIMULATED] {tid} completed by {provider_id}",
                    project_id=task["project_id"],
                    task_id=tid,
                    provider=provider_id,
                    metadata={"simulated": True},
                )
                self.store.add_memory(
                    task["project_id"], "completed", f"[{tid}] done by {provider_id}", task["objective"][:300], provider_id
                )
                outcomes.append({"task_id": tid, "provider": provider_id, "status": "done", "simulated": True})
            else:
                err = result.error_class or "runtime_error"
                new_retries = int(task["retries"]) + 1
                self.store.add_memory(
                    task["project_id"], "error", f"[{tid}] {provider_id}: {err}", f"{provider_id} reported {err}; routing to the next eligible provider.", provider_id
                )
                self.store.update_provider(
                    provider_id,
                    state=err if err in {"quota_exhausted", "rate_limited", "auth_required", "permission_blocked"} else p_row["state"],
                    cooldown_until=next_cooldown_iso(compute_backoff_seconds(new_retries, int(settings["cooldown_seconds"]))),
                    last_error=err,
                    observed_runs=p_row["observed_runs"] + 1,
                    observed_failures=p_row["observed_failures"] + 1,
                )
                # Quota-aware failover: transfer eligible task to healthy peer if available!
                updated_providers = self.store.list_providers()
                alt = select_provider(
                    task["objective"],
                    updated_providers,
                    mode=str(settings["routing_mode"]),
                    now_iso=utc_now(),
                    order=self.provider_order,
                )
                if alt and alt.provider != provider_id and new_retries <= int(task["max_retries"]):
                    self.store.release_or_finish_lease(tid, lease_id, new_status="planned")
                    self.store.update_task(
                        tid,
                        provider=alt.provider,
                        retries=new_retries,
                        failover_count=int(task["failover_count"]) + 1,
                        routing_reason=f"failover from {provider_id} ({err}): {alt.reason}",
                    )
                    self.store.add_event(
                        "task.failover",
                        f"[SIMULATED] {tid} failed over {provider_id} -> {alt.provider} ({err})",
                        severity="warning",
                        project_id=task["project_id"],
                        task_id=tid,
                        provider=alt.provider,
                        metadata={"simulated": True, "error_class": err},
                    )
                    outcomes.append({"task_id": tid, "provider": alt.provider, "status": "requeued_failover", "error_class": err})
                else:
                    self.store.release_or_finish_lease(tid, lease_id, new_status="blocked", verification_status="fail")
                    self.store.update_task(tid, retries=new_retries, routing_reason=f"blocked: {err}; no eligible failover provider")
                    self.store.add_event(
                        "task.blocked",
                        f"[SIMULATED] {tid} blocked after {provider_id} error ({err})",
                        severity="error",
                        project_id=task["project_id"],
                        task_id=tid,
                        provider=provider_id,
                        metadata={"simulated": True, "error_class": err},
                    )
                    outcomes.append({"task_id": tid, "provider": provider_id, "status": "blocked", "error_class": err})
        return outcomes

    def guard_dispatch(self, branch: str, *, isolation_boundary_ok: bool) -> None:
        """Enforce global stop/pause gates plus worktree branch, isolation, and in-container auth checks."""
        settings = self.store.get_settings()
        if settings.get("emergency_stop"):
            raise PermissionError("emergency_stop_active: dispatch refused")
        if settings.get("pause_all"):
            raise PermissionError("paused_by_operator: dispatch refused")
        guard_real_dispatch(
            branch=branch,
            in_container_auth_verified=self.isolation_verified_for_auth,
            isolation_boundary_ok=isolation_boundary_ok,
        )

    def ingest_provider_stream(
        self,
        provider_id: str,
        raw_stream: str,
        *,
        project_id: str = "default",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Parse provider JSONL/stream-json output, persist redacted events, and react to observable outages."""
        if provider_id not in VALID_PROVIDERS:
            raise ValueError(f"invalid provider: {provider_id}")
        parsed = parse_provider_stream(provider_id, raw_stream)
        stored_events: list[dict[str, Any]] = []
        outages: list[dict[str, Any]] = []
        settings = self.store.get_settings()
        auto_failover = bool(settings.get("auto_failover", True))

        for ev in parsed:
            stored = self.store.add_event(
                f"stream.{ev.event_type}",
                ev.message,
                severity=ev.severity,
                project_id=project_id,
                task_id=task_id,
                provider=provider_id,
                metadata={
                    **ev.metadata,
                    **({"session_id": ev.session_id} if ev.session_id else {}),
                    **({"error_class": ev.error_class} if ev.error_class else {}),
                    **({"reset_at": ev.reset_at} if ev.reset_at else {}),
                },
            )
            stored_events.append(stored)
            if ev.event_type == "error" and ev.error_class in {
                "quota_exhausted",
                "rate_limited",
                "auth_required",
                "permission_blocked",
            }:
                outage = self.failover.record_outage(
                    provider_id,
                    state=ev.error_class,
                    reason=ev.message,
                    confidence="cli_observed",
                    source="stream_event",
                    reset_at=ev.reset_at,
                    reconcile_tasks=auto_failover,
                )
                outages.append(outage)
        return {"events": stored_events, "outages": outages}

    def finalize_worktree_task(
        self,
        *,
        task_id: str,
        lease_id: str,
        worktree: Path,
        status: str,
        summary: str,
        verification: list[dict[str, str]],
        base_sha: str | None = None,
    ) -> dict[str, Any]:
        """Post-run worktree diff scope check and `nexus.completion.v1` artifact builder."""
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"unknown task: {task_id}")
        changed = collect_worktree_changes(worktree, base_sha=base_sha)
        scope = verify_scope_paths(
            changed,
            task.get("allowed_paths") or [],
            task.get("excluded_paths") or [],
        )
        effective_status = status
        effective_verification = list(verification)
        effective_summary = summary
        if not scope["ok"] and status == "completed":
            effective_status = "blocked"
            effective_summary = f"Scope violation detected before merge: {summary}"
            effective_verification.append({"check": "scope_paths", "result": "fail"})
        elif changed:
            effective_verification.append({"check": "scope_paths", "result": "pass"})

        artifact = build_completion_artifact(
            task_id=task_id,
            lease_id=lease_id,
            status=effective_status,
            summary=effective_summary,
            artifacts=changed,
            verification=effective_verification,
        )
        return {"scope": scope, "completion": artifact}

    def import_plan_dict(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Validate and persist a declarative `schema_version: 1` DAG plan JSON object."""
        if payload.get("schema_version") != 1:
            raise ValueError("unsupported plan schema_version; expected 1")
        raw_tasks = payload.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            raise ValueError("plan requires a non-empty tasks list")
        project_id = str(payload.get("project_id") or "default").strip()
        if not project_id:
            raise ValueError("project_id cannot be empty")

        plan_tasks: list[PlanTask] = []
        validated_specs: list[dict[str, Any]] = []
        for entry in raw_tasks:
            if not isinstance(entry, dict):
                raise ValueError("each task entry must be an object")
            tid = str(entry.get("id") or "").strip()
            provider = str(entry.get("provider") or "").strip()
            objective = str(entry.get("objective") or "").strip()
            if not tid or not objective:
                raise ValueError("task requires non-empty id and objective")
            if provider not in VALID_PROVIDERS:
                raise ValueError(f"invalid provider for task {tid}: {provider}")
            if self.store.get_task(tid) is not None:
                raise ValueError(f"task id already exists: {tid}")
            deps = tuple(str(d) for d in (entry.get("dependencies") or []))
            allowed = tuple(normalized_path(str(p)) for p in (entry.get("allowed_paths") or []))
            excluded = [normalized_path(str(p)) for p in (entry.get("excluded_paths") or [])]
            if not allowed:
                raise ValueError(f"task {tid} requires non-empty allowed_paths")
            priority = int(entry.get("priority", 50))
            if not (1 <= priority <= 100):
                raise ValueError(f"task {tid} priority must be between 1 and 100")
            plan_tasks.append(PlanTask(id=tid, project_id=project_id, provider=provider, dependencies=deps, allowed_paths=allowed))
            validated_specs.append({
                "id": tid,
                "provider": provider,
                "objective": objective,
                "dependencies": list(deps),
                "allowed_paths": list(allowed),
                "excluded_paths": excluded,
                "priority": priority,
            })

        # Reuse planning.py DAG checks (duplicate IDs, cycles, unknown dependencies, scopes).
        ready_candidates(plan_tasks, set(VALID_PROVIDERS))

        created: list[dict[str, Any]] = []
        for spec in validated_specs:
            task = self.store.add_task(
                spec["id"],
                spec["provider"],
                spec["objective"],
                spec["dependencies"],
                project_id=project_id,
                priority=spec["priority"],
                allowed_paths=spec["allowed_paths"],
                excluded_paths=spec["excluded_paths"],
                routing_reason="imported from declarative plan",
            )
            created.append(task)
            self.store.add_event(
                "task.planned",
                f"Imported task {spec['id']} -> {spec['provider']}",
                project_id=project_id,
                task_id=spec["id"],
                provider=spec["provider"],
            )
        self.store.audit("operator", "plan.import", project_id, f"Imported {len(created)} validated tasks.")
        return created

    def export_ledger_snapshot(self) -> dict[str, Any]:
        """Export a redacted, deterministic coordination ledger snapshot (zero credentials)."""
        settings = self.store.get_settings()
        return {
            "schema_version": 1,
            "exported_at_utc": utc_now(),
            "dispatch_ready": self.dispatch_ready,
            "dispatch_reason": self.dispatch_reason,
            "paid_api_fallback": bool(settings.get("paid_api_fallback", False)),
            "routing_mode": settings.get("routing_mode", "autonomous"),
            "auto_failover": bool(settings.get("auto_failover", True)),
            "providers": [
                {
                    "id": p["id"],
                    "state": p["state"],
                    "installed": p["installed"],
                    "authentication": p["authentication"],
                    "quota": p["quota"],
                    "billing": p["billing"],
                    "confidence": p.get("confidence", "unknown"),
                    "source": p.get("source", "unknown"),
                    "paused": p["paused"],
                    "cooldown_until": p["cooldown_until"],
                    "reset_at": p.get("reset_at"),
                }
                for p in self.store.list_providers()
            ],
            "roles": self.store.list_roles(),
            "projects": self.store.list_projects(),
            "tasks": self.store.list_tasks(),
            "pending_approvals": len(self.store.list_approvals(status="pending")),
        }

    def analytics(self) -> dict[str, Any]:
        """Only measured DB metrics; unknown quotas remain 'unknown'."""
        tasks = self.store.list_tasks()
        providers = self.store.list_providers()
        by_provider = {pid: 0 for pid in self.provider_order}
        by_status: dict[str, int] = {}
        total_duration_ms = 0
        total_retries = 0
        total_failovers = 0
        for t in tasks:
            by_provider[t["provider"]] = by_provider.get(t["provider"], 0) + 1
            by_status[t["status"]] = by_status.get(t["status"], 0) + 1
            total_duration_ms += int(t.get("duration_ms") or 0)
            total_retries += int(t.get("retries") or 0)
            total_failovers += int(t.get("failover_count") or 0)
        return {
            "measured": True,
            "total_tasks": len(tasks),
            "by_provider": by_provider,
            "by_status": by_status,
            "total_duration_ms": total_duration_ms,
            "total_retries": total_retries,
            "total_failovers": total_failovers,
            "providers": [
                {
                    "id": p["id"],
                    "quota": p["quota"],
                    "billing": p["billing"],
                    "observed_runs": p["observed_runs"],
                    "observed_failures": p["observed_failures"],
                    "observed_duration_ms": p["observed_duration_ms"],
                }
                for p in providers
            ],
            "note": "Token counts are not equated with subscription credits; missing quota metrics remain unknown.",
        }
