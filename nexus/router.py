"""Deterministic workload router, circuit breaker, failover, and master-prompt decomposer."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Any

ROUTING_MODES = {
    "autonomous",
    "automatic",
    "balanced",
    "codex_only",
    "antigravity_only",
    "codex_priority",
    "antigravity_priority",
    "max_throughput",
    "conservative",
    "manual",
}

_BACKEND_HINTS = ("backend", "api", "database", "sql", "schema", "auth", "security", "algorithm", "scheduler", "migration", "adapter")
_FRONTEND_HINTS = ("frontend", "ui", "ux", "dashboard", "react", "css", "tailwind", "browser", "playwright", "docs", "documentation", "review")


@dataclass(frozen=True)
class RoutingDecision:
    provider: str
    reason: str


def _is_available(provider: dict[str, Any], now_iso: str) -> bool:
    if provider.get("paused"):
        return False
    state = provider.get("state", "unknown")
    if state in {"quota_exhausted", "auth_required", "permission_blocked", "offline"}:
        return False
    cooldown_until = provider.get("cooldown_until")
    if cooldown_until and cooldown_until > now_iso:
        return False
    return True


def select_provider(
    objective: str,
    providers: list[dict[str, Any]],
    *,
    mode: str = "balanced",
    preferred: str | None = None,
    active_counts: dict[str, int] | None = None,
    now_iso: str | None = None,
) -> RoutingDecision | None:
    """Choose an eligible provider deterministically with an understandable explanation."""
    if mode not in ROUTING_MODES:
        raise ValueError(f"unsupported routing mode: {mode}")
    ts = now_iso or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    by_id = {p["id"]: p for p in providers}
    counts = active_counts or {}

    if mode == "manual":
        if not preferred or preferred not in by_id:
            return None
        if not _is_available(by_id[preferred], ts):
            return None
        return RoutingDecision(provider=preferred, reason=f"manual assignment to {preferred}")

    if mode == "codex_only":
        return RoutingDecision("codex", "routing mode codex_only") if _is_available(by_id["codex"], ts) else None
    if mode == "antigravity_only":
        return RoutingDecision("antigravity", "routing mode antigravity_only") if _is_available(by_id["antigravity"], ts) else None

    codex_ok = _is_available(by_id["codex"], ts)
    agy_ok = _is_available(by_id["antigravity"], ts)
    if not codex_ok and not agy_ok:
        return None
    if codex_ok and not agy_ok:
        return RoutingDecision("codex", "antigravity unavailable; routed eligible task to codex")
    if agy_ok and not codex_ok:
        return RoutingDecision("antigravity", "codex unavailable; routed eligible task to antigravity")

    if mode == "codex_priority":
        return RoutingDecision("codex", "routing mode codex_priority")
    if mode == "antigravity_priority":
        return RoutingDecision("antigravity", "routing mode antigravity_priority")
    if mode == "max_throughput":
        pick = "codex" if counts.get("codex", 0) <= counts.get("antigravity", 0) else "antigravity"
        return RoutingDecision(pick, f"max_throughput selected less-busy provider ({pick})")
    if mode == "conservative":
        # Prefer the provider with fewer recent observed failures.
        c_fail = int(by_id["codex"].get("observed_failures", 0))
        a_fail = int(by_id["antigravity"].get("observed_failures", 0))
        pick = "codex" if c_fail <= a_fail else "antigravity"
        return RoutingDecision(pick, f"conservative selected lower-failure provider ({pick})")

    # automatic / balanced: keyword-affinity first, load balance second.
    text = objective.casefold()
    be_score = sum(1 for kw in _BACKEND_HINTS if kw in text)
    fe_score = sum(1 for kw in _FRONTEND_HINTS if kw in text)
    if be_score > fe_score:
        return RoutingDecision("codex", f"balanced affinity matched backend/core ({be_score} vs {fe_score})")
    if fe_score > be_score:
        return RoutingDecision("antigravity", f"balanced affinity matched frontend/docs/review ({fe_score} vs {be_score})")
    pick = "codex" if counts.get("codex", 0) <= counts.get("antigravity", 0) else "antigravity"
    return RoutingDecision(pick, f"balanced tie-breaker selected less-busy provider ({pick})")


def compute_backoff_seconds(retries: int, base_seconds: int = 15, max_seconds: int = 600) -> int:
    """Bounded exponential backoff."""
    exp = max(0, int(retries))
    return min(int(base_seconds) * (2 ** min(exp, 6)), int(max_seconds))


def next_cooldown_iso(seconds: int) -> str:
    target = datetime.now(timezone.utc) + timedelta(seconds=max(1, int(seconds)))
    return target.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def decompose_master_prompt(project_id: str, prompt: str) -> list[dict[str, Any]]:
    """Deterministically decompose a single master prompt into a non-overlapping DAG (zero model tokens)."""
    cleaned = prompt.strip()
    if not cleaned:
        raise ValueError("master prompt must not be empty")
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned.casefold()).strip("-")[:18] or "task"
    short = cleaned[:140]
    backend_id = f"{slug}-backend"
    frontend_id = f"{slug}-frontend"
    review_id = f"{slug}-review"
    return [
        {
            "id": backend_id,
            "project_id": project_id,
            "provider": "codex",
            "objective": f"Implement backend/contract slice: {short}",
            "dependencies": [],
            "allowed_paths": ["backend", "src/api", "tests/backend"],
            "priority": 10,
            "routing_reason": "deterministic decomposition: backend/core assigned to codex",
        },
        {
            "id": frontend_id,
            "project_id": project_id,
            "provider": "antigravity",
            "objective": f"Implement UI/dashboard and browser verification: {short}",
            "dependencies": [],
            "allowed_paths": ["frontend", "docs"],
            "priority": 20,
            "routing_reason": "deterministic decomposition: frontend/docs assigned to antigravity (parallel)",
        },
        {
            "id": review_id,
            "project_id": project_id,
            "provider": "antigravity",
            "objective": f"Independent read-only cross-agent review and verification summary: {short}",
            "dependencies": [backend_id, frontend_id],
            "allowed_paths": [".nexus/reports"],
            "priority": 30,
            "routing_reason": "deterministic decomposition: review depends on both implementation slices",
        },
    ]
