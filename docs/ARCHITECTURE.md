# NEXUS Architecture

## Component Overview

```mermaid
flowchart LR
  UI["Command Center UI (React / TS / Vite / React Flow)"] --> API["Loopback FastAPI v1 (127.0.0.1:8765)"]
  API --> COORD["Deterministic Coordinator (nexus/coordinator.py)"]
  API --> FO["Failover Controller (nexus/failover.py)"]
  API --> SSE["SSE Event Stream (/api/v1/events/stream)"]
  COORD --> STORE["SQLite WAL Ledger (nexus/store.py)"]
  FO --> STORE
  COORD --> ROUTER["Router & DAG Decomposer (nexus/router.py)"]
  COORD --> WORKER["Worker Harness (nexus/worker.py)"]
  WORKER --> ISO["Windows AppContainer (S-1-15-3-1 only)"]
  ISO --> CODEX["codex exec --json"]
  ISO --> AGY["agy.exe --no-server --sandbox --output-format stream-json"]
```

## Bidirectional Quota-Aware Failover Flow

```mermaid
stateDiagram-v2
  [*] --> Available
  Available --> Busy: lease acquired
  Busy --> Available: verified completion
  Available --> RateLimited: 429 / rate limit
  Available --> QuotaExhausted: exhaustion confirmed or user_reported
  RateLimited --> Recovering: cooldown elapsed + health check
  QuotaExhausted --> Recovering: reset_at / cooldown + health check
  Recovering --> Available: second healthy check (hysteresis)
  QuotaExhausted --> PausedNoProvider: peer also unavailable
  PausedNoProvider --> Recovering: either provider passes health check
```

## Design Principles

1. **Deterministic Authority**: Ordinary software (not an LLM) owns scheduling, leases, fencing tokens, failover, role reassignment, and state persistence.
2. **Provider Independence**: Neither Codex nor Antigravity is a permanent single point of failure; `lead_engineering_agent` and all 7 roles reassign automatically when a provider becomes unavailable.
3. **Zero Fabricated Metrics**: Unknown quotas, billing modes, and reset times remain `unknown`. Token counts are never equated with subscription credits.
4. **Fail-Closed Dispatch**: Real worker execution stays blocked (`dispatch_ready=false`) until isolation and in-container authentication are both verified.
5. **Compatibility**: Extended task metadata lives in `task_meta` so Codex's original 5-column `tasks` bootstrap schema remains intact.
