# NEXUS — Cross-Provider Engineering Orchestrator

**NEXUS** coordinates **OpenAI Codex CLI** and **Google Antigravity CLI (`agy.exe`)** side by side using official subscription-backed CLIs, deterministic DAG scheduling, transactional SQLite WAL state, cross-agent review, and a real-time **Command Center** dashboard.

> **Security invariant (fail-closed):** Production agent dispatch remains **`dispatch_ready: false` (`isolation_unavailable`)** until in-container provider authentication and complete process-tree/IPC isolation are verified. Quota and billing remain **`unknown`** unless officially exposed. Separately billed API fallback is **disabled by default** (`paid_api_fallback: false`).

## Quick Start (Windows 11)

```powershell
.\start-nexus.ps1
```

Or run the two services manually:

```powershell
# 1. Loopback coordinator API (http://127.0.0.1:8765)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m nexus

# 2. Command Center UI (http://127.0.0.1:5173, proxied to /api -> 127.0.0.1:8765)
cd frontend
pnpm install
pnpm dev
```

## Official In-Container Authentication (Never Copy Host Credentials)

```powershell
# Show exact official commands (no credentials read or copied)
python -m nexus.auth_setup codex        # codex login --device-auth
python -m nexus.auth_setup antigravity  # agy.exe login --no-browser
```

## Verify Isolation Boundary (Zero Admin, Zero Docker, Zero WSL)

```powershell
python -m nexus.isolation --check-outbound
```

Verifies a non-admin Windows AppContainer (`S-1-15-3-1` `internetClient` only, no `LoopbackExempt`, no `privateNetworkClientServer`) with inherited capability SIDs stripped:
- Assigned file write **ALLOWED**
- Unassigned file write, create, delete, rename, parent traversal, and hardlink **DENIED**
- Cooperative IPv4 `127.0.0.1` and IPv6 `[::1]` HTTP write-helpers **BLOCKED**
- Host Windows Named Pipe **BLOCKED**
- Grandchild `cmd.exe` write **DENIED**
- Outbound HTTPS to `api.openai.com:443` and `daily-cloudcode-pa.googleapis.com:443` **CONNECTED**

## Architecture

- `nexus/isolation.py` — Hardened non-admin Windows AppContainer runner & self-test (`build_worker_env` strips paid API keys by default)
- `nexus/store.py` — Transactional SQLite WAL ledger (`tasks`, `task_meta`, `projects`, `providers`, `events`, `reviews`, `memory`, `approvals`, `settings`, `audit_log`)
- `nexus/adapters.py` — Official `CodexAdapter`, `AntigravityAdapter` (`agy.exe --no-server --sandbox --output-format stream-json`), and CI `SimulatedAdapter`
- `nexus/router.py` — 9 routing modes, bounded exponential backoff, quota-aware failover, and deterministic master-prompt DAG decomposer
- `nexus/coordinator.py` — Sole coordinator authority (fenced leases, crash recovery, failover, fail-closed gate, measured analytics)
- `nexus/worktrees.py` — Read-only Git inspection & protected-branch guardrails
- `nexus/redaction.py` — Automatic secret redaction for events, logs, memory, and diffs
- `nexus/api.py` — Loopback-only FastAPI v1 server with restricted CORS and real SSE event stream (`/api/v1/events/stream`)
- `frontend/` — React + TypeScript + Vite + Tailwind CSS + React Flow Command Center (10 screens, built with `pnpm`)

## Tests

```powershell
# Backend, isolation, failover, security, and live HTTP API tests
python -m unittest discover -s tests -v

# Frontend typecheck, Vitest, and production build
cd frontend
pnpm typecheck
pnpm test
pnpm build
```
