# NEXUS Command Center — User Guide

This guide covers operating the local NEXUS coordinator (`http://127.0.0.1:8765`) and Command Center UI (`http://127.0.0.1:5173`).

## 1. Start NEXUS

```powershell
.\start-nexus.ps1
```

Or run backend and frontend separately as documented in [README.md](../README.md).
The backend binds strictly to loopback (`127.0.0.1`) and keeps production dispatch **fail-closed** (`FAIL-CLOSED: isolation_unavailable`) until in-container provider authentication is verified.

## 2. Dashboard Screens (11 Views)

1. **Mission Control** — Live summary cards (`SOURCE: LIVE`), project registration/selection, and Master Prompt submission (deterministically decomposes into a non-overlapping DAG).
2. **Provider Ops** — Separate Codex and Antigravity panels showing CLI discovery (`RUN CLI DISCOVERY`), authentication status, observed runs/failures, `UNKNOWN` quota/billing markers, cooldown timers, and Pause/Resume controls.
3. **Failover & Roles** — Provider Intelligence & Failover module: automatic failover toggle, routing policy selector (10 modes including `autonomous`, `balanced`, `codex_only`, `antigravity_only`, `manual`), dynamic role assignments (7 roles), manual outage recording (labeled `user_reported`), manual task transfer, provider recovery check, handoff package inspector, and transition timeline.
4. **Task Graph** — Interactive React Flow DAG (zoom, pan, MiniMap colored by provider, left-to-right dependency edges). Click any node to inspect details, reassign provider, or cancel.
5. **Live Activity** — Bounded live event stream backed by Server-Sent Events (`/api/v1/events/stream`) with reconnect and provider/severity filters. Hidden model reasoning is never shown or fabricated.
6. **Git Operations** — Read-only repository inspector showing active branches, Git worktrees, base commits, changed files, and unified diffs.
7. **Review Center** — Cross-agent review findings with severity, file location, evidence, remediation, filtering, and decision controls.
8. **Analytics** — Measured coordinator database metrics only (task distribution, duration, retries, failovers). Missing quotas remain `unknown`.
9. **Project Memory** — Searchable, redacted shared engineering memory (decisions, contracts, checkpoints, known issues).
10. **Settings & Approvals** — Routing mode, retry limit, cooldown, quota thresholds (20% warning / 10% critical), deadline, review policy, and Approval Queue. Attempting to enable `paid_api_fallback` returns HTTP `403` and files an explicit approval request.
11. **Security & Audit** — Non-admin Windows AppContainer self-test (`RUN BOUNDARY SELF-TEST`) and immutable audit log.

## 3. Declarative Plan Import & Ledger Export

Import a validated DAG plan JSON (such as `samples/demo-plan.json`):

```powershell
$plan = Get-Content .\samples\demo-plan.json -Raw
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/v1/plans/import -ContentType "application/json" -Body $plan
```

Export a redacted, credential-free coordination snapshot:

```powershell
Invoke-RestMethod -Method Get -Uri http://127.0.0.1:8765/api/v1/ledger/export | ConvertTo-Json -Depth 6
```

## 4. Emergency Controls (Header Bar)

- **PAUSE** — Stops scheduling new tasks (`pause_all: true`).
- **RESUME** — Clears operator pause / emergency stop (still subject to the isolation gate).
- **E-STOP** — Triggers `emergency_stop: true` and `pause_all: true`, forcing `dispatch_ready: false` immediately in SQLite WAL.

## 5. Official In-Container Sign-In (Required Before Production Dispatch)

NEXUS never copies host `~/.codex` or `~/.gemini` credentials into isolated workers. Run:

```powershell
python -m nexus.auth_setup codex
python -m nexus.auth_setup antigravity
python -m nexus.auth_setup claude
```

Follow the official `codex login --device-auth`, `agy.exe login --no-browser` or `claude auth login` prompts inside each isolated worker profile (add `--launch`). Claude is only accepted when `claude auth status` reports `authMethod: "claude.ai"` (your subscription); API-key, Console, token-env and third-party logins are rejected and the provider is marked `auth_required`.

## 6. Known Limitations

- Remaining subscription quotas and exact billing balances remain `unknown` unless officially exposed by the provider CLIs.
- Simulated tests and benchmarks (`python -m nexus.benchmark`) never consume provider allowances and are explicitly tagged `simulated: true`.
- Real task execution remains gated off until both in-container logins succeed and end-to-end isolated execution is verified.
