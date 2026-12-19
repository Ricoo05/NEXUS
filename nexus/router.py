"""Deterministic workload router, circuit breaker, failover, and master-prompt decomposer.

Provider-count agnostic: every routing decision is made over an ordered list of providers
(default failover order: claude -> antigravity -> codex, see `resolve_provider_order`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
import re
from typing import Any, Iterable, Mapping, Sequence

KNOWN_PROVIDERS = ("claude", "antigravity", "codex")
DEFAULT_PROVIDER_ORDER = ("claude", "antigravity", "codex")
PROVIDER_ORDER_ENV_VAR = "NEXUS_PROVIDER_ORDER"

_BASE_ROUTING_MODES = {
    "failover_chain",
    "autonomous",
    "automatic",
    "balanced",
    "max_throughput",
    "conservative",
    "manual",
}
ROUTING_MODES = _BASE_ROUTING_MODES | {f"{p}_only" for p in KNOWN_PROVIDERS} | {f"{p}_priority" for p in KNOWN_PROVIDERS}

UNAVAILABLE_PROVIDER_STATES = frozenset({"quota_exhausted", "auth_required", "permission_blocked", "offline"})

_BACKEND_HINTS = ("backend", "api", "database", "sql", "schema", "auth", "security", "algorithm", "scheduler", "migration", "adapter")
_FRONTEND_HINTS = ("frontend", "ui", "ux", "dashboard", "react", "css", "tailwind", "browser", "playwright", "docs", "documentation", "review")

# Specialty affinity (first match wins when eligible); everything else follows the failover order.
_BACKEND_AFFINITY = "codex"
_FRONTEND_AFFINITY = "antigravity"


def parse_provider_order(raw: str | Sequence[str]) -> tuple[str, ...]:
    """Validate an order such as 'claude,antigravity,codex'; omitted providers are appended in default order."""
    items = [x.strip().casefold() for x in (raw.split(",") if isinstance(raw, str) else raw) if str(x).strip()]
    unknown = [x for x in items if x not in KNOWN_PROVIDERS]
    if unknown:
        raise ValueError(f"unknown provider(s) in order: {unknown}; expected a subset of {list(KNOWN_PROVIDERS)}")
    if len(set(items)) != len(items):
        raise ValueError("duplicate provider in order")
    return tuple(items) + tuple(p for p in DEFAULT_PROVIDER_ORDER if p not in items)


def resolve_provider_order(
    explicit: str | Sequence[str] | None = None,
    *,
    settings_value: str | Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Precedence: explicit (CLI flag) > NEXUS_PROVIDER_ORDER env var > stored setting > default."""
    if explicit:
        return parse_provider_order(explicit)
    env_value = (os.environ if env is None else env).get(PROVIDER_ORDER_ENV_VAR, "").strip()
    if env_value:
        return parse_provider_order(env_value)
    if settings_value:
        return parse_provider_order(settings_value)
    return DEFAULT_PROVIDER_ORDER


@dataclass(frozen=True)
class RoutingDecision:
    provider: str
    reason: str


def _is_available(provider: dict[str, Any], now_iso: str) -> bool:
    if provider.get("paused"):
        return False
    state = provider.get("state", "unknown")
    # A provider that was never verified (not detected as installed, state still unknown) cannot take work.
    if provider.get("installed") is False and state == "unknown":
        return False
    if state in UNAVAILABLE_PROVIDER_STATES:
        return False
    cooldown_until = provider.get("cooldown_until")
    if cooldown_until and cooldown_until > now_iso:
        return False
    return True


is_provider_available = _is_available


def select_provider(
    objective: str,
    providers: list[dict[str, Any]],
    *,
    mode: str = "balanced",
    preferred: str | None = None,
    active_counts: dict[str, int] | None = None,
    now_iso: str | None = None,
    order: Sequence[str] | None = None,
) -> RoutingDecision | None:
    """Choose an eligible provider deterministically with an understandable explanation."""
    if mode not in ROUTING_MODES:
        raise ValueError(f"unsupported routing mode: {mode}")
    ts = now_iso or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    by_id = {p["id"]: p for p in providers}
    counts = active_counts or {}
    ranking = [p for p in (order or DEFAULT_PROVIDER_ORDER)] + [p for p in by_id if p not in (order or DEFAULT_PROVIDER_ORDER)]
    rank = {p: i for i, p in enumerate(ranking)}

    if mode == "manual":
        if not preferred or preferred not in by_id:
            return None
        if not _is_available(by_id[preferred], ts):
            return None
        return RoutingDecision(provider=preferred, reason=f"manual assignment to {preferred}")

    if mode.endswith("_only"):
        target = mode[: -len("_only")]
        if target in by_id and _is_available(by_id[target], ts):
            return RoutingDecision(target, f"routing mode {mode}")
        return None

    eligible = sorted((pid for pid, p in by_id.items() if _is_available(p, ts)), key=lambda pid: rank[pid])
    if not eligible:
        return None
    if len(eligible) == 1:
        sole = eligible[0]
        others = [pid for pid in ranking if pid in by_id and pid != sole]
        return RoutingDecision(sole, f"{', '.join(others) or 'no other provider'} unavailable; routed eligible task to {sole}")

    if mode.endswith("_priority"):
        target = mode[: -len("_priority")]
        if target in eligible:
            return RoutingDecision(target, f"routing mode {mode}")
        return RoutingDecision(eligible[0], f"{mode} target unavailable; failover order selected {eligible[0]}")

    def least_busy(candidates: list[str]) -> str:
        return min(candidates, key=lambda pid: (counts.get(pid, 0), rank[pid]))

    if mode == "failover_chain":
        return RoutingDecision(eligible[0], f"failover_chain selected first eligible provider in order ({eligible[0]})")
    if mode == "max_throughput":
        pick = least_busy(eligible)
        return RoutingDecision(pick, f"max_throughput selected less-busy provider ({pick})")
    if mode == "conservative":
        # Prefer the provider with fewer recent observed failures; failover order breaks ties.
        pick = min(eligible, key=lambda pid: (int(by_id[pid].get("observed_failures", 0)), rank[pid]))
        return RoutingDecision(pick, f"conservative selected lower-failure provider ({pick})")

    # automatic / balanced / autonomous: keyword-affinity first, load balance second.
    text = objective.casefold()
    be_score = sum(1 for kw in _BACKEND_HINTS if kw in text)
    fe_score = sum(1 for kw in _FRONTEND_HINTS if kw in text)
    if be_score > fe_score and _BACKEND_AFFINITY in eligible:
        return RoutingDecision(_BACKEND_AFFINITY, f"balanced affinity matched backend/core ({be_score} vs {fe_score})")
    if fe_score > be_score and _FRONTEND_AFFINITY in eligible:
        return RoutingDecision(_FRONTEND_AFFINITY, f"balanced affinity matched frontend/docs/review ({fe_score} vs {be_score})")
    pick = least_busy(eligible)
    return RoutingDecision(pick, f"balanced tie-breaker selected less-busy provider ({pick})")


def compute_backoff_seconds(retries: int, base_seconds: int = 15, max_seconds: int = 600) -> int:
    """Bounded exponential backoff."""
    exp = max(0, int(retries))
    return min(int(base_seconds) * (2 ** min(exp, 6)), int(max_seconds))


def next_cooldown_iso(seconds: int) -> str:
    target = datetime.now(timezone.utc) + timedelta(seconds=max(1, int(seconds)))
    return target.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _pick(preferences: Iterable[str], eligible: Sequence[str], order: Sequence[str], *, avoid: Iterable[str] = ()) -> str:
    """First preferred provider that is eligible (and not in `avoid`), else follow failover order."""
    avoid_set = set(avoid)
    for pool in (
        [p for p in preferences if p in eligible and p not in avoid_set],
        [p for p in order if p in eligible and p not in avoid_set],
        [p for p in preferences if p in eligible],
        [p for p in order if p in eligible],
    ):
        if pool:
            return pool[0]
    return next(iter(preferences))  # nothing eligible: keep the specialty owner; failover/blocking handles it later


def decompose_master_prompt(
    project_id: str,
    prompt: str,
    *,
    eligible: Sequence[str] | None = None,
    order: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically decompose a single master prompt into a non-overlapping DAG (zero model tokens).

    Backend/core -> codex, frontend/docs -> antigravity, and the independent review goes to a provider
    that did not write either slice (claude by default), degrading gracefully when providers are down.
    """
    cleaned = prompt.strip()
    if not cleaned:
        raise ValueError("master prompt must not be empty")
    ranking = tuple(order or DEFAULT_PROVIDER_ORDER)
    pool = tuple(eligible) if eligible is not None else KNOWN_PROVIDERS
    backend_provider = _pick(("codex", "claude", "antigravity"), pool, ranking)
    frontend_provider = _pick(("antigravity", "claude", "codex"), pool, ranking)
    review_provider = _pick(("claude", "antigravity", "codex"), pool, ranking, avoid={backend_provider, frontend_provider})
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned.casefold()).strip("-")[:18] or "task"
    short = cleaned[:140]
    backend_id = f"{slug}-backend"
    frontend_id = f"{slug}-frontend"
    review_id = f"{slug}-review"
    return [
        {
            "id": backend_id,
            "project_id": project_id,
            "provider": backend_provider,
            "objective": f"Implement backend/contract slice: {short}",
            "dependencies": [],
            "allowed_paths": ["backend", "src/api", "tests/backend"],
            "priority": 10,
            "routing_reason": f"deterministic decomposition: backend/core assigned to {backend_provider}",
        },
        {
            "id": frontend_id,
            "project_id": project_id,
            "provider": frontend_provider,
            "objective": f"Implement UI/dashboard and browser verification: {short}",
            "dependencies": [],
            "allowed_paths": ["frontend", "docs"],
            "priority": 20,
            "routing_reason": f"deterministic decomposition: frontend/docs assigned to {frontend_provider} (parallel)",
        },
        {
            "id": review_id,
            "project_id": project_id,
            "provider": review_provider,
            "objective": f"Independent read-only cross-agent review and verification summary: {short}",
            "dependencies": [backend_id, frontend_id],
            "allowed_paths": [".nexus/reports"],
            "priority": 30,
            "routing_reason": f"deterministic decomposition: review assigned to {review_provider} (depends on both implementation slices)",
        },
    ]
