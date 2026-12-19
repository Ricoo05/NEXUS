"""NEXUS local loopback API (v1): read-only status + full coordinator, SSE events, and safety gates."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Literal

from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .council import MAX_PROMPT_CHARS, ApiError
from .coordinator import Coordinator
from .isolation import verify_appcontainer_boundary
from .planning import normalized_path
from .projects import ALL_PROJECTS_IDS, LEDGER_CATEGORIES, infer_origin, path_key, validate_root_path
from .router import ROUTING_MODES, parse_provider_order
from .store import VALID_PROVIDERS, utc_now
from .plugins import PluginError
from .apiauth import ApiAuth, TokenAuth, install_auth_routes
from .localguard import LocalGuard
from .worktrees import inspect_repository

_LOCAL_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    # Tauri v2 webview origins (Windows uses http://tauri.localhost; macOS/Linux use tauri://localhost).
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
]


class ProjectCreate(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    repo_path: str = Field(min_length=1, max_length=400)
    default_branch: str = Field(default="main", min_length=1, max_length=80)


class MasterPromptRequest(BaseModel):
    project_id: str = Field(default="default", min_length=1, max_length=64)
    prompt: str = Field(min_length=1, max_length=4000)


class PlanImportRequest(BaseModel):
    schema_version: int = 1
    project_id: str = Field(default="default", min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    tasks: list[dict[str, Any]] = Field(min_length=1, max_length=100)


class TaskCreate(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(default="default", min_length=1, max_length=64)
    provider: str
    objective: str = Field(min_length=1, max_length=2000)
    dependencies: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    excluded_paths: list[str] = Field(default_factory=list)
    priority: int = Field(default=50, ge=1, le=100)


class TaskReassign(BaseModel):
    provider: str
    reason: str = Field(default="manual reassignment", max_length=300)


class ReviewCreate(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    reviewing_provider: str
    severity: str
    location: str = Field(min_length=1, max_length=300)
    evidence: str = Field(min_length=1, max_length=2000)
    remediation: str = Field(min_length=1, max_length=2000)


class ReviewDecision(BaseModel):
    status: str


class MemoryCreate(BaseModel):
    project_id: str = Field(default="default", min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=8000)
    source: str = Field(default="operator", max_length=64)


class ApprovalCreate(BaseModel):
    action: str = Field(min_length=1, max_length=80)
    target: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)
    requested_by: str = Field(default="operator", max_length=64)


class ApprovalDecision(BaseModel):
    decision: str


class SettingsUpdate(BaseModel):
    routing_mode: str | None = None
    auto_failover: bool | None = None
    quota_warning_pct: int | None = Field(default=None, ge=1, le=90)
    quota_critical_pct: int | None = Field(default=None, ge=1, le=80)
    max_workers_per_provider: int | None = Field(default=None, ge=1, le=4)
    retry_limit: int | None = Field(default=None, ge=0, le=10)
    cooldown_seconds: int | None = Field(default=None, ge=5, le=3600)
    deadline_seconds: int | None = Field(default=None, ge=30, le=7200)
    review_policy: str | None = None
    paid_api_fallback: bool | None = None
    fresh_chat_per_topic: bool | None = None
    provider_order: list[str] | None = None


class ManualTransferRequest(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    target_provider: str
    reason: str = Field(default="manual failover transfer", max_length=300)


class DryRunRequest(BaseModel):
    provider_id: str
    state: str = Field(default="quota_exhausted")


class OutageReportRequest(BaseModel):
    provider_id: str
    state: str = Field(default="quota_exhausted")
    reason: str = Field(min_length=1, max_length=500)
    confidence: str = Field(default="user_reported")
    source: str = Field(default="user_report")
    reset_at: str | None = None
    quota_remaining_pct: float | None = Field(default=None, ge=0, le=100)


class RootChange(BaseModel):
    action: Literal["add", "remove"]
    path: str = Field(min_length=1, max_length=1024)
    origin: Literal["codex", "antigravity", "claude", "local"] | None = None


class RescanRequest(BaseModel):
    root: str | None = Field(default=None, max_length=1024)


class SyncContextRequest(BaseModel):
    dry_run: bool = False
    include_memory_file: bool = True


class LedgerEntry(BaseModel):
    category: Literal["decision", "completed", "error", "scope", "note"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)
    source: str = Field(default="operator", max_length=32)


def create_app(
    database: Path,
    *,
    local_tools: Path | None = None,
    provider_order: str | tuple[str, ...] | None = None,
    frontend_dist: Path | None = None,
    auto_unlock_live: bool = False,
    auto_shutdown: bool = False,
    shutdown_callback: Callable[[], None] | None = None,
    require_auth: bool = True,
    api_token_path: Path | None = None,
    rotate_api_token: bool = False,
) -> FastAPI:
    coordinator = Coordinator(database, local_tools=local_tools, provider_order=provider_order)
    # UI lifecycle tracking for single-window auto-close (grace windows avoid killing server on reload).
    lc_lock = threading.Lock()
    lc_started_at = time.monotonic()
    lc_clients: dict[str, float] = {}
    lc_sse_count = 0
    lc_had_client = False
    lc_last_seen = lc_started_at
    lc_closing_at: float | None = None
    lc_shutdown_event = threading.Event()
    _STARTUP_GRACE_S = 25.0
    _RELOAD_GRACE_S = 5.5
    _HEARTBEAT_TTL_S = 12.0

    def _trigger_app_shutdown() -> None:
        if lc_shutdown_event.is_set():
            return
        lc_shutdown_event.set()
        try:
            coordinator.orchestrator.cancel_all()
        except Exception:  # noqa: BLE001
            pass
        if shutdown_callback is not None:
            shutdown_callback()

    if auto_shutdown:
        def _lifecycle_watchdog() -> None:
            while not lc_shutdown_event.wait(0.5):
                now = time.monotonic()
                with lc_lock:
                    stale = [cid for cid, ts in lc_clients.items() if now - ts > _HEARTBEAT_TTL_S]
                    for cid in stale:
                        lc_clients.pop(cid, None)
                    live = len(lc_clients)
                    sse = lc_sse_count
                    closing_at = lc_closing_at
                    had = lc_had_client
                    last_seen = lc_last_seen
                if live > 0 or sse > 0:
                    continue
                if closing_at is not None and (now - closing_at) >= _RELOAD_GRACE_S:
                    _trigger_app_shutdown()
                    return
                if had and (now - lc_started_at) >= _STARTUP_GRACE_S and (now - last_seen) >= _RELOAD_GRACE_S:
                    _trigger_app_shutdown()
                    return

        threading.Thread(target=_lifecycle_watchdog, name="nexus-lifecycle", daemon=True).start()

    if auto_unlock_live:
        def _background_startup() -> None:
            try:
                with ThreadPoolExecutor(max_workers=2, thread_name_prefix="nexus-boot") as pool:
                    f_flags = pool.submit(coordinator.probe_cli_flags)
                    f_auth = pool.submit(coordinator.run_auth_checks)
                    f_flags.result()
                    f_auth.result()
                    coordinator.enable_live_dispatch_if_verified()
            except Exception:  # noqa: BLE001 - fail closed without killing server
                coordinator.isolation_verified_for_auth = False
            finally:
                coordinator.startup_complete = True

        threading.Thread(target=_background_startup, name="nexus-startup", daemon=True).start()
    else:
        coordinator.startup_complete = True
    failover = coordinator.failover
    app = FastAPI(title="NEXUS", version="0.3.0")
    # Starlette stacks middleware last-added-outermost: LocalGuard -> CORS -> TokenAuth -> routes.
    dist_for_auth = frontend_dist or (Path(os.environ["NEXUS_FRONTEND_DIST"]) if os.environ.get("NEXUS_FRONTEND_DIST") else None)
    api_auth: ApiAuth | None = None
    if require_auth:
        api_auth = ApiAuth.load_or_create(api_token_path or (Path(database).parent / "api_token"), rotate=rotate_api_token)
        app.add_middleware(TokenAuth, auth=api_auth, static_root=dist_for_auth if dist_for_auth and (Path(dist_for_auth) / "index.html").is_file() else None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_LOCAL_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Content-Type", "Last-Event-ID", "Authorization"],
    )
    app.add_middleware(LocalGuard)  # outermost: reject foreign Host / cross-site Origin / oversized bodies before routing
    if api_auth is not None:
        install_auth_routes(app, api_auth)
    else:  # embedded/test use only; the real entry point always requires a token
        @app.get("/api/auth/status")
        def auth_status_open() -> dict[str, Any]:
            return {"auth_required": False, "authenticated": True}
    app.state.api_auth = api_auth
    app.state.coordinator = coordinator
    from .exams import register_exam_routes
    register_exam_routes(app, coordinator.store)

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Liveness probe for launchers: cheap, no provider probing, no secrets."""
        return {
            "status": "ok",
            "service": "nexus",
            "version": app.version,
            "dispatch_ready": coordinator.dispatch_ready,
            "startup_complete": coordinator.startup_complete,
            "projects_indexed": coordinator.store.count_project_manifests(),
        }

    @app.post("/api/lifecycle/heartbeat")
    async def lifecycle_heartbeat(request: Request) -> dict[str, Any]:
        nonlocal lc_had_client, lc_last_seen, lc_closing_at
        client_id = "default"
        try:
            raw = await request.body()
            if raw:
                payload = json.loads(raw.decode("utf-8", errors="ignore"))
                if isinstance(payload, dict) and payload.get("client_id"):
                    client_id = str(payload["client_id"])[:80]
        except ValueError:
            pass
        now = time.monotonic()
        with lc_lock:
            lc_clients[client_id] = now
            lc_had_client = True
            lc_last_seen = now
            lc_closing_at = None
            count = len(lc_clients)
        return {"ok": True, "clients": count}

    @app.post("/api/lifecycle/closing")
    async def lifecycle_closing(request: Request) -> dict[str, Any]:
        nonlocal lc_closing_at, lc_last_seen
        client_id = None
        try:
            raw = await request.body()
            if raw:
                payload = json.loads(raw.decode("utf-8", errors="ignore"))
                if isinstance(payload, dict) and payload.get("client_id"):
                    client_id = str(payload["client_id"])[:80]
        except ValueError:
            pass
        now = time.monotonic()
        with lc_lock:
            if client_id:
                lc_clients.pop(client_id, None)
            elif len(lc_clients) == 1:
                lc_clients.clear()
            lc_closing_at = now
            lc_last_seen = now
            remaining = len(lc_clients)
        return {"ok": True, "remaining": remaining}

    # --- Shared cross-AI project registry -------------------------------------------------------------------------
    def _root_view(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "path": r["path"], "origin": r["origin"], "source": r["source"], "enabled": r["enabled"],
            "exists": Path(r["path"]).is_dir(), "last_scanned_at": r["last_scanned_at"],
        }

    @app.get("/api/projects")
    def list_indexed_projects(
        q: str | None = Query(default=None, max_length=200),
        origin: Literal["codex", "antigravity", "claude", "local"] | None = Query(default=None),
        stack: str | None = Query(default=None, max_length=40),
        limit: int = Query(default=500, ge=1, le=5000),
    ) -> dict[str, Any]:
        items = coordinator.store.list_project_manifests(query=q, origin=origin, stack=stack, limit=limit)
        roots = coordinator.store.list_workspace_roots()
        return {
            "schema_version": 1,
            "projects": items,
            "total": coordinator.store.count_project_manifests(),
            "roots": [_root_view(r) for r in roots],
            "last_scanned_at": max((r["last_scanned_at"] or "" for r in roots), default="") or None,
        }

    @app.get("/api/projects/roots")
    def list_roots() -> dict[str, Any]:
        return {"schema_version": 1, "roots": [_root_view(r) for r in coordinator.store.list_workspace_roots(include_disabled=True)]}

    @app.post("/api/projects/roots")
    def change_roots(body: RootChange) -> dict[str, Any]:
        if body.action == "add":
            try:
                resolved = validate_root_path(body.path)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            origin = body.origin or infer_origin(resolved)
            coordinator.store.upsert_workspace_root(path_key(resolved), str(resolved), origin, "user", enabled=True)
            coordinator.store.audit("operator", "projects.root.add", str(resolved), origin)
        else:
            if not coordinator.store.remove_workspace_root(path_key(body.path)):
                raise HTTPException(status_code=404, detail="workspace root not registered")
            coordinator.store.audit("operator", "projects.root.remove", body.path, "")
        return {"schema_version": 1, "roots": [_root_view(r) for r in coordinator.store.list_workspace_roots(include_disabled=True)]}

    @app.post("/api/projects/rescan")
    def rescan_projects(body: RescanRequest | None = None) -> dict[str, Any]:
        try:
            return coordinator.rescan_projects(body.root if body else None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="workspace root not registered") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _require_known_project(project_id: str) -> None:
        if project_id in ALL_PROJECTS_IDS:
            return
        if coordinator.store.get_project_manifest(project_id) is None and coordinator.store.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")

    @app.get("/api/projects/{project_id}/context")
    def project_context(project_id: str) -> dict[str, Any]:
        _require_known_project(project_id)
        return coordinator.project_context(project_id)

    @app.post("/api/projects/{project_id}/sync-context")
    def sync_project_context(project_id: str, body: SyncContextRequest | None = None) -> dict[str, Any]:
        req = body or SyncContextRequest()
        try:
            return coordinator.sync_project_context(project_id, dry_run=req.dry_run, include_memory_file=req.include_memory_file)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="project not indexed") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="project root no longer exists; rescan first") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/projects/{project_id}/ledger")
    def add_ledger_entry(project_id: str, body: LedgerEntry) -> dict[str, Any]:
        _require_known_project(project_id)
        if body.source != "operator" and body.source not in VALID_PROVIDERS and body.source != "coordinator":
            raise HTTPException(status_code=400, detail="source must be operator, coordinator, or a provider id")
        item = coordinator.record_ledger(project_id, body.category, body.title, body.content, body.source)
        coordinator.store.add_event("ledger.recorded", f"Ledger {body.category}: {item['title']}", project_id=project_id)
        return item

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        settings = coordinator.store.get_settings()
        providers = coordinator.store.list_providers()
        tasks = coordinator.store.list_tasks()
        approvals = coordinator.store.list_approvals(status="pending")
        return {
            "schema_version": 1,
            "service": "nexus",
            "timestamp_utc": utc_now(),
            "source": "live",
            "dispatch_ready": coordinator.dispatch_ready,
            "dispatch_reason": coordinator.dispatch_reason,
            "paid_api_fallback": bool(settings.get("paid_api_fallback", False)),
            "pause_all": bool(settings.get("pause_all", False)),
            "emergency_stop": bool(settings.get("emergency_stop", False)),
            "pending_approvals": len(approvals),
            "projects_indexed": coordinator.store.count_project_manifests(),
            "task_counts": {
                "total": len(tasks),
                "done": sum(1 for t in tasks if t["status"] == "done"),
                "running": sum(1 for t in tasks if t["status"] in {"leased", "running"}),
                "queued": sum(1 for t in tasks if t["status"] in {"planned", "ready"}),
                "blocked": sum(1 for t in tasks if t["status"] == "blocked"),
            },
            "providers": [
                {
                    "id": p["id"],
                    "state": p["state"],
                    "installed": p["installed"],
                    "authentication": p["authentication"],
                    "version": p["version"],
                    "quota": p["quota"],
                    "billing": p["billing"],
                    "paused": p["paused"],
                    "cooldown_until": p["cooldown_until"],
                    "last_error": p["last_error"],
                    "last_checked_at": p["last_checked_at"],
                }
                for p in providers
            ],
        }

    @app.get("/api/v1/projects")
    def list_projects() -> dict[str, Any]:
        return {"schema_version": 1, "projects": coordinator.store.list_projects()}

    @app.post("/api/v1/projects")
    def create_project(body: ProjectCreate) -> dict[str, Any]:
        try:
            proj = coordinator.store.register_project(body.id, body.name, body.repo_path, body.default_branch)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        coordinator.store.add_event("project.registered", f"Registered project {proj['id']}", project_id=proj["id"])
        coordinator.store.audit("operator", "project.register", proj["id"], proj["repo_path"])
        return proj

    @app.post("/api/v1/plans/submit")
    def submit_plan(body: MasterPromptRequest) -> dict[str, Any]:
        try:
            tasks = coordinator.submit_master_prompt(body.project_id, body.prompt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "schema_version": 1,
            "projects_indexed": coordinator.store.count_project_manifests(),
            "dispatch_ready": coordinator.dispatch_ready,
            "dispatch_reason": coordinator.dispatch_reason,
            "tasks": tasks,
        }

    @app.post("/api/v1/plans/import")
    def import_plan(body: PlanImportRequest) -> dict[str, Any]:
        try:
            tasks = coordinator.import_plan_dict(body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "schema_version": 1,
            "dispatch_ready": coordinator.dispatch_ready,
            "dispatch_reason": coordinator.dispatch_reason,
            "tasks": tasks,
        }

    @app.get("/api/v1/ledger/export")
    def export_ledger() -> dict[str, Any]:
        return coordinator.export_ledger_snapshot()

    @app.get("/api/v1/tasks")
    def tasks(project_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"schema_version": 1, "tasks": coordinator.store.list_tasks(project_id=project_id)}

    @app.post("/api/v1/tasks")
    def create_task(body: TaskCreate) -> dict[str, Any]:
        if body.provider not in VALID_PROVIDERS:
            raise HTTPException(status_code=400, detail="invalid provider")
        try:
            clean_paths = [normalized_path(p) for p in body.allowed_paths]
            clean_excl = [normalized_path(p) for p in body.excluded_paths]
            task = coordinator.store.add_task(
                body.id,
                body.provider,
                body.objective,
                body.dependencies,
                project_id=body.project_id,
                priority=body.priority,
                allowed_paths=clean_paths,
                excluded_paths=clean_excl,
                routing_reason="created via api",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        coordinator.store.add_event("task.created", f"Created task {task['id']}", project_id=task["project_id"], task_id=task["id"], provider=task["provider"])
        return task

    @app.post("/api/v1/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict[str, Any]:
        try:
            task = coordinator.store.update_task(task_id, status="cancelled", lease_id=None, lease_expires_at=None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="task not found") from exc
        coordinator.store.add_event("task.cancelled", f"Cancelled task {task_id}", severity="warning", project_id=task["project_id"], task_id=task_id, provider=task["provider"])
        coordinator.store.audit("operator", "task.cancel", task_id, "cancelled via API")
        return task

    @app.post("/api/v1/tasks/{task_id}/reassign")
    def reassign_task(task_id: str, body: TaskReassign) -> dict[str, Any]:
        if body.provider not in VALID_PROVIDERS:
            raise HTTPException(status_code=400, detail="invalid provider")
        try:
            task = coordinator.store.update_task(task_id, provider=body.provider, routing_reason=body.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="task not found") from exc
        coordinator.store.add_event("task.reassigned", f"Reassigned {task_id} -> {body.provider}: {body.reason}", project_id=task["project_id"], task_id=task_id, provider=body.provider)
        coordinator.store.audit("operator", "task.reassign", task_id, f"{body.provider}: {body.reason}")
        return task

    @app.get("/api/v1/providers")
    def list_providers(refresh: bool = Query(default=False)) -> dict[str, Any]:
        providers = coordinator.refresh_providers() if refresh else coordinator.store.list_providers()
        return {"schema_version": 1, "providers": providers}

    @app.get("/api/v1/providers/auth-reports")
    def auth_reports() -> dict[str, Any]:
        return {"schema_version": 1, "reports": coordinator.auth_reports}

    @app.post("/api/v1/providers/auth-check")
    def auth_check() -> dict[str, Any]:
        """Zero-token status check for all three providers inside their isolated profiles."""
        reports = coordinator.run_auth_checks()
        coordinator.store.audit("operator", "providers.auth_check", "all", json.dumps({k: v.get("authentication") for k, v in reports.items()}))
        return {"schema_version": 1, "reports": reports}

    @app.post("/api/v1/providers/{provider_id}/pause")
    def pause_provider(provider_id: str) -> dict[str, Any]:
        if provider_id not in VALID_PROVIDERS:
            raise HTTPException(status_code=404, detail="unknown provider")
        p = coordinator.store.update_provider(provider_id, paused=True)
        coordinator.store.add_event("provider.paused", f"Paused provider {provider_id}", severity="warning", provider=provider_id)
        coordinator.store.audit("operator", "provider.pause", provider_id, "paused")
        return p

    @app.post("/api/v1/providers/{provider_id}/resume")
    def resume_provider(provider_id: str) -> dict[str, Any]:
        if provider_id not in VALID_PROVIDERS:
            raise HTTPException(status_code=404, detail="unknown provider")
        p = coordinator.store.update_provider(provider_id, paused=False, cooldown_until=None)
        coordinator.store.add_event("provider.resumed", f"Resumed provider {provider_id}", provider=provider_id)
        coordinator.store.audit("operator", "provider.resume", provider_id, "resumed")
        return p

    @app.get("/api/v1/events")
    def get_events(
        after_id: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
        provider: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        task_id: str | None = Query(default=None),
        severity: str | None = Query(default=None),
    ) -> dict[str, Any]:
        events = coordinator.store.list_events(
            after_id=after_id, limit=limit, provider=provider, project_id=project_id, task_id=task_id, severity=severity
        )
        return {"schema_version": 1, "events": events}

    @app.get("/api/v1/events/stream")
    async def stream_events(
        request: Request,
        after_id: int = Query(default=0, ge=0),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else after_id

        async def generator():
            nonlocal cursor, lc_sse_count, lc_had_client, lc_last_seen, lc_closing_at
            with lc_lock:
                lc_sse_count += 1
                lc_had_client = True
                lc_last_seen = time.monotonic()
                lc_closing_at = None
            try:
                # Send initial heartbeat so browser EventSource transitions to OPEN immediately.
                yield ": nexus-sse-connected\n\n"
                for _ in range(120):
                    if lc_shutdown_event.is_set() or await request.is_disconnected():
                        break
                    items = coordinator.store.list_events(after_id=cursor, limit=50)
                    for ev in items:
                        cursor = int(ev["id"])
                        yield f"id: {cursor}\nevent: nexus\ndata: {json.dumps(ev)}\n\n"
                    await asyncio.sleep(1.0)
            finally:
                with lc_lock:
                    lc_sse_count = max(0, lc_sse_count - 1)
                    lc_last_seen = time.monotonic()

        return StreamingResponse(generator(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # --- V2: model catalog, persistent threads, combined-intelligence runs (collab/CONTRACT.md) -------------------------
    def _api_error(exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.payload)

    @app.get("/api/models")
    def list_models() -> dict[str, Any]:
        return coordinator.models_payload()

    @app.post("/api/models/probe")
    def probe_model_flags() -> dict[str, Any]:
        """Zero-token: runs `<cli> --help` for each installed provider CLI to confirm the model/effort flags exist."""
        return {"probed": coordinator.probe_cli_flags(), "models": coordinator.models_payload()}

    _PLUGIN_STATUS = {"unknown_tool": 404, "unknown_call": 404, "invalid_arguments": 422, "approval_required": 409, "not_runnable": 409,
                      "denied": 403, "server_blocked": 403, "too_many_pending": 429, "timeout": 504}

    def _plugin_error(exc: PluginError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "detail": str(exc)}, status_code=_PLUGIN_STATUS.get(exc.code, 502))

    @app.get("/api/plugins")
    def plugins_catalog() -> dict[str, Any]:
        return {"schema_version": 1, **coordinator.plugins.catalog()}

    @app.post("/api/plugins/rescan")
    def plugins_rescan() -> dict[str, Any]:
        """Re-read the provider configs. Starts no server."""
        coordinator.plugins.rescan()
        return {"schema_version": 1, **coordinator.plugins.catalog()}

    @app.post("/api/plugins/refresh")
    def plugins_refresh(body: dict[str, Any] = Body(default_factory=dict)):
        """Start the named server (or every runnable one) just long enough to list its tools."""
        server = body.get("server")
        if server is not None and not isinstance(server, str):
            return JSONResponse({"error": "invalid_request", "detail": "server must be a string"}, status_code=422)
        try:
            coordinator.store.audit("operator", "plugin.refresh", server or "*", "listing tools")
            out = coordinator.plugins.refresh(server)
        except (PluginError, KeyError) as exc:
            return _plugin_error(exc) if isinstance(exc, PluginError) else JSONResponse({"error": "unknown_server"}, status_code=404)
        return {"schema_version": 1, **out, **coordinator.plugins.catalog()}

    @app.post("/api/plugins/calls", status_code=202)
    def plugins_request_call(body: dict[str, Any] = Body(...)):
        tool, args = body.get("tool"), body.get("args", {})
        if not isinstance(tool, str):
            return JSONResponse({"error": "invalid_request", "detail": "tool must be a string"}, status_code=422)
        try:
            return coordinator.plugins.request(tool, args, "operator")  # the requester is always the authenticated operator here
        except PluginError as exc:
            return _plugin_error(exc)

    @app.get("/api/plugins/calls")
    def plugins_calls() -> dict[str, Any]:
        return {"schema_version": 1, "calls": coordinator.plugins.calls()}

    @app.post("/api/plugins/calls/{call_id}/run")
    def plugins_run_call(call_id: str):
        try:
            return coordinator.plugins.run(call_id)
        except PluginError as exc:
            return _plugin_error(exc)

    @app.post("/api/threads", status_code=201)
    def create_thread(body: dict[str, Any] = Body(default_factory=dict)):
        try:
            return coordinator.orchestrator.create_thread(str(body.get("project_id") or ""), str(body.get("title") or ""))
        except ApiError as exc:
            return _api_error(exc)

    @app.get("/api/threads")
    def list_threads(project_id: str | None = Query(default=None, max_length=200), limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        return {"threads": coordinator.thread_store.list_threads(project_id, limit)}

    @app.get("/api/threads/{thread_id}")
    def get_thread(thread_id: str):
        try:
            return coordinator.orchestrator.thread_view(thread_id)
        except ApiError as exc:
            return _api_error(exc)

    @app.post("/api/threads/{thread_id}/messages", status_code=202)
    def post_thread_message(thread_id: str, body: dict[str, Any] = Body(...)):
        try:
            return coordinator.orchestrator.post_message(thread_id, body)
        except ApiError as exc:
            return _api_error(exc)

    @app.get("/api/v1/quarantine")
    def get_quarantine() -> dict[str, Any]:
        """Projects that refuse live runs because a worker's teardown failed (sticky) or is still running (self-lifting)."""
        return {"schema_version": 1, **coordinator.orchestrator.quarantine_status()}

    @app.post("/api/v1/quarantine/clear")
    def clear_quarantine(body: dict[str, Any] = Body(...)):
        project_id = body.get("project_id")
        if not isinstance(project_id, str) or not project_id or len(project_id) > 200:
            return _api_error(ApiError(422, "invalid_request", details=[{"field": "project_id", "msg": "required string of at most 200 characters"}]))
        cleared = coordinator.orchestrator.clear_quarantine(project_id)
        coordinator.store.audit("operator", "quarantine.clear", project_id, "cleared" if cleared else "nothing to clear")
        return {"project_id": project_id, "cleared": cleared}

    @app.post("/api/threads/{thread_id}/topic-check")
    def topic_check(thread_id: str, body: dict[str, Any] = Body(...)):
        prompt, project_id = body.get("prompt"), body.get("project_id")
        details: list[dict[str, str]] = []
        if not isinstance(prompt, str) or not prompt.strip():
            details.append({"field": "prompt", "msg": "required, non-empty string"})
        elif len(prompt) > MAX_PROMPT_CHARS:
            details.append({"field": "prompt", "msg": f"at most {MAX_PROMPT_CHARS} characters"})
        if project_id is not None and (not isinstance(project_id, str) or len(project_id) > 200):
            details.append({"field": "project_id", "msg": "must be a string of at most 200 characters"})
        if details:
            return _api_error(ApiError(422, "invalid_request", details=details))
        try:
            return coordinator.orchestrator.check_topic(thread_id, prompt, project_id)
        except ApiError as exc:
            return _api_error(exc)

    @app.post("/api/threads/{thread_id}/cancel")
    def cancel_thread_message(thread_id: str, body: dict[str, Any] = Body(default_factory=dict)):
        mid = body.get("message_id")
        cancelled = coordinator.orchestrator.cancel_message(thread_id, str(mid) if mid else None)
        return {"cancelled": cancelled}

    @app.get("/api/threads/{thread_id}/stream")
    def stream_thread(
        thread_id: str,
        message_id: str | None = Query(default=None, max_length=64),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ):
        cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
        try:
            generator = coordinator.orchestrator.stream(thread_id, message_id, cursor)
        except ApiError as exc:
            return _api_error(exc)
        return StreamingResponse(generator, media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/v1/git/status")
    def git_status(project_id: str | None = Query(default=None), diff_base: str | None = Query(default=None)) -> dict[str, Any]:
        if project_id:
            proj = coordinator.store.get_project(project_id)
            if not proj:
                raise HTTPException(status_code=404, detail="project not found")
            repo_path = Path(proj["repo_path"])
        else:
            repo_path = Path(__file__).resolve().parents[1]
        return {"schema_version": 1, **inspect_repository(repo_path, diff_base=diff_base)}

    @app.get("/api/v1/reviews")
    def list_reviews(task_id: str | None = Query(default=None), severity: str | None = Query(default=None)) -> dict[str, Any]:
        return {"schema_version": 1, "reviews": coordinator.store.list_reviews(task_id=task_id, severity=severity)}

    @app.post("/api/v1/reviews")
    def create_review(body: ReviewCreate) -> dict[str, Any]:
        try:
            rev = coordinator.store.add_review(
                body.task_id, body.reviewing_provider, body.severity, body.location, body.evidence, body.remediation
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        coordinator.store.add_event("review.created", f"Review finding ({body.severity}) on {body.task_id}", severity="warning" if body.severity in {"high", "critical"} else "info", task_id=body.task_id, provider=body.reviewing_provider)
        return rev

    @app.post("/api/v1/reviews/{review_id}/decide")
    def decide_review(review_id: str, body: ReviewDecision) -> dict[str, Any]:
        try:
            rev = coordinator.store.decide_review(review_id, body.status)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="review not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        coordinator.store.audit("operator", "review.decide", review_id, body.status)
        return rev

    @app.get("/api/v1/memory")
    def list_memory(project_id: str | None = Query(default=None), q: str | None = Query(default=None)) -> dict[str, Any]:
        return {"schema_version": 1, "items": coordinator.store.list_memory(project_id=project_id, query=q)}

    @app.post("/api/v1/memory")
    def create_memory(body: MemoryCreate) -> dict[str, Any]:
        item = coordinator.store.add_memory(body.project_id, body.category, body.title, body.content, body.source)
        coordinator.store.add_event("memory.recorded", f"Recorded memory: {item['title']}", project_id=body.project_id)
        return item

    @app.get("/api/v1/approvals")
    def list_approvals(status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
        return {"schema_version": 1, "approvals": coordinator.store.list_approvals(status=status_filter)}

    @app.post("/api/v1/approvals")
    def create_approval(body: ApprovalCreate) -> dict[str, Any]:
        apr = coordinator.store.add_approval(body.action, body.target, body.reason, body.requested_by)
        coordinator.store.add_event("approval.requested", f"Approval requested: {body.action} on {body.target}", severity="warning")
        return apr

    @app.post("/api/v1/approvals/{approval_id}/decide")
    def decide_approval(approval_id: str, body: ApprovalDecision) -> dict[str, Any]:
        try:
            apr = coordinator.store.decide_approval(approval_id, body.decision)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="approval not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        coordinator.store.audit("operator", "approval.decide", approval_id, body.decision)
        return apr

    @app.get("/api/v1/settings")
    def get_settings() -> dict[str, Any]:
        return {
            "schema_version": 1,
            "settings": coordinator.store.get_settings(),
            "routing_modes": sorted(ROUTING_MODES),
            "effective_provider_order": list(coordinator.provider_order),
        }

    @app.put("/api/v1/settings")
    def put_settings(body: SettingsUpdate) -> dict[str, Any]:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if "routing_mode" in updates and updates["routing_mode"] not in ROUTING_MODES:
            raise HTTPException(status_code=400, detail="invalid routing_mode")
        if "provider_order" in updates:
            try:
                updates["provider_order"] = list(parse_provider_order(updates["provider_order"]))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updates.get("paid_api_fallback") is True:
            # Paid API fallback requires an explicit approval request — never silently enabled!
            apr = coordinator.store.add_approval("enable_paid_api_fallback", "settings", "Paid API fallback requested", "operator")
            coordinator.store.audit("operator", "settings.paid_api_blocked", "paid_api_fallback", f"approval {apr['id']} created")
            raise HTTPException(
                status_code=403,
                detail=f"Paid API fallback is disabled by default; approval {apr['id']} required.",
            )
        new_settings = coordinator.store.update_settings(updates)
        coordinator.store.audit("operator", "settings.update", "settings", json.dumps(updates))
        return {"schema_version": 1, "settings": new_settings}

    @app.post("/api/v1/control/pause")
    def pause_all() -> dict[str, Any]:
        s = coordinator.store.update_settings({"pause_all": True})
        coordinator.store.add_event("control.pause", "Execution paused by operator", severity="warning")
        coordinator.store.audit("operator", "control.pause", "global", "paused")
        return {"schema_version": 1, "dispatch_ready": coordinator.dispatch_ready, "dispatch_reason": coordinator.dispatch_reason, "settings": s}

    @app.post("/api/v1/control/resume")
    def resume_all() -> dict[str, Any]:
        s = coordinator.store.update_settings({"pause_all": False, "emergency_stop": False})
        coordinator.store.add_event("control.resume", "Execution resumed by operator (subject to isolation gate)")
        coordinator.store.audit("operator", "control.resume", "global", "resumed")
        return {"schema_version": 1, "dispatch_ready": coordinator.dispatch_ready, "dispatch_reason": coordinator.dispatch_reason, "settings": s}

    @app.post("/api/v1/control/emergency-stop")
    def emergency_stop() -> dict[str, Any]:
        s = coordinator.store.update_settings({"emergency_stop": True, "pause_all": True})
        coordinator.store.add_event("control.emergency_stop", "EMERGENCY STOP triggered by operator", severity="critical")
        coordinator.store.audit("operator", "control.emergency_stop", "global", "stopped")
        return {"schema_version": 1, "dispatch_ready": False, "dispatch_reason": "emergency_stop_active", "settings": s}

    @app.get("/api/v1/analytics")
    def analytics() -> dict[str, Any]:
        return {"schema_version": 1, **coordinator.analytics()}

    @app.get("/api/v1/audit")
    def audit(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
        return {"schema_version": 1, "entries": coordinator.store.list_audit(limit=limit)}

    @app.get("/api/v1/isolation/status")
    def isolation_status(run_probe: bool = Query(default=False)) -> dict[str, Any]:
        if not run_probe:
            all_signed_in = set(coordinator.auth_reports) == set(coordinator.adapters) and all(
                r.get("authentication") == "signed_in" for r in coordinator.auth_reports.values()
            )
            return {
                "schema_version": 1,
                "dispatch_ready": coordinator.dispatch_ready,
                "dispatch_reason": coordinator.dispatch_reason,
                "launcher_installed": coordinator._launcher is not None,
                "preflight": coordinator.isolation_preflight,
                "provider_auth_inside_container": "verified" if all_signed_in else "unverified",
                "note": "Pass ?run_probe=true to execute the disposable non-admin Windows AppContainer self-test.",
            }
        return {"schema_version": 1, **verify_appcontainer_boundary(check_outbound=False)}

    @app.get("/api/v1/failover/overview")
    def failover_overview() -> dict[str, Any]:
        settings = coordinator.store.get_settings()
        events = [
            e for e in coordinator.store.list_events(limit=200)
            if e["event_type"].startswith(("provider.", "handoff.", "role.", "task.failover"))
        ]
        return {
            "schema_version": 1,
            "auto_failover": bool(settings.get("auto_failover", True)),
            "routing_mode": settings.get("routing_mode", "autonomous"),
            "quota_warning_pct": settings.get("quota_warning_pct", 20),
            "quota_critical_pct": settings.get("quota_critical_pct", 10),
            "cooldown_seconds": settings.get("cooldown_seconds", 60),
            "retry_limit": settings.get("retry_limit", 2),
            "providers": coordinator.store.list_providers(),
            "roles": coordinator.store.list_roles(),
            "handoffs": coordinator.store.list_handoffs(),
            "checkpoints": coordinator.store.list_checkpoints(),
            "events": list(reversed(events[-50:])),
        }

    @app.post("/api/v1/failover/transfer")
    def failover_transfer(body: ManualTransferRequest) -> dict[str, Any]:
        if body.target_provider not in VALID_PROVIDERS:
            raise HTTPException(status_code=400, detail="invalid target_provider")
        try:
            return failover.transfer_task(body.task_id, body.target_provider, reason=body.reason, force_manual=True)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="task not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/failover/dry-run")
    def failover_dry_run(body: DryRunRequest) -> dict[str, Any]:
        """Read-only what-if for an outage; never mutates providers, tasks, or roles."""
        if body.provider_id not in VALID_PROVIDERS:
            raise HTTPException(status_code=400, detail="invalid provider_id")
        if body.state not in {"quota_exhausted", "rate_limited", "auth_required", "offline", "permission_blocked"}:
            raise HTTPException(status_code=400, detail="invalid state")
        return {"schema_version": 1, **failover.simulate_outage(body.provider_id, state=body.state)}

    @app.post("/api/v1/failover/report-outage")
    def report_outage(body: OutageReportRequest) -> dict[str, Any]:
        if body.provider_id not in VALID_PROVIDERS:
            raise HTTPException(status_code=400, detail="invalid provider_id")
        try:
            return failover.record_outage(
                body.provider_id,
                state=body.state,
                reason=body.reason,
                confidence=body.confidence,
                source=body.source,
                reset_at=body.reset_at,
                quota_remaining_pct=body.quota_remaining_pct,
                reconcile_tasks=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/failover/recover/{provider_id}")
    def recover_provider(provider_id: str, force: bool = Query(default=False)) -> dict[str, Any]:
        if provider_id not in VALID_PROVIDERS:
            raise HTTPException(status_code=404, detail="unknown provider")
        info = coordinator.adapters[provider_id].health()
        healthy = bool(info.get("installed")) and info.get("authentication") == "signed_in"
        return failover.attempt_recovery(provider_id, healthy=healthy, force=force)

    @app.get("/api/v1/handoffs")
    def list_handoffs(task_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"schema_version": 1, "handoffs": coordinator.store.list_handoffs(task_id=task_id)}

    @app.get("/api/v1/handoffs/{handoff_id}")
    def get_handoff(handoff_id: str) -> dict[str, Any]:
        h = coordinator.store.get_handoff(handoff_id)
        if not h:
            raise HTTPException(status_code=404, detail="handoff not found")
        return h

    @app.get("/api/v1/checkpoints")
    def list_checkpoints(task_id: str | None = Query(default=None)) -> dict[str, Any]:
        return {"schema_version": 1, "checkpoints": coordinator.store.list_checkpoints(task_id=task_id)}

    @app.get("/api/v1/roles")
    def list_roles() -> dict[str, Any]:
        return {"schema_version": 1, "roles": coordinator.store.list_roles()}

    dist = frontend_dist or (Path(os.environ["NEXUS_FRONTEND_DIST"]) if os.environ.get("NEXUS_FRONTEND_DIST") else None)
    if dist is not None and (Path(dist) / "index.html").is_file():
        # Registered last so every /api route and /health keep priority over the SPA.
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")
    return app
