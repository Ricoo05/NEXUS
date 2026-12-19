# NEXUS — Cross-Provider Engineering Orchestrator

**NEXUS** coordinates **Claude Code**, **Google Antigravity CLI (`agy.exe`)** and **OpenAI Codex CLI** side by side (default failover order `claude -> antigravity -> codex`) using official subscription-backed CLIs, deterministic DAG scheduling, autonomous bidirectional quota-aware failover, transactional SQLite WAL state, cross-agent review, and a real-time **Command Center** dashboard.

> **Security invariant (fail-closed):** Production agent dispatch remains **`dispatch_ready: false` (`isolation_unavailable`)** until in-container provider authentication and complete process-tree/IPC isolation are verified. Quota and billing remain **`unknown`** unless officially exposed. Separately billed API fallback is **disabled by default** (`paid_api_fallback: false`).

## Quick Start (Windows 11)

One-time setup, then a Desktop icon:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File .\Install-DesktopShortcut.ps1 -IncludeStopShortcut
```

Double-click **NEXUS** on the Desktop (or run `.\Start-NEXUS.ps1`). It builds the UI on first run, starts the loopback
backend + UI as one hidden process (logs in `.nexus\logs\`, PID in `.nexus\run\`), waits for `/health`, and opens the Command
Matrix in an Edge App Mode window (falls back to Chrome, then your default browser). It never starts a second server, and it
indexes `%USERPROFILE%\Documents\Codex` plus this repo (override with `NEXUS_WORKSPACE_ROOTS`, e.g. `codex=C:\path;local=D:\repos`).
Stop it with `.\Stop-NEXUS.ps1`. Developer mode with hot reload: `.\scripts\Start-NEXUS-Dev.ps1`.

Verify everything on your machine in one run (zero-token provider checks, native tests, live scan, shortcut, launcher smoke test):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Verify-NEXUS-Windows.ps1
```

### Native shell (optional): Tauri v2

`src-tauri/` wraps the built UI in a frameless native window with a system tray (`Show NEXUS`, `Rescan Projects`, `Open Logs`, `Quit`)
and a global `Ctrl+Shift+N` shortcut (focuses the command composer; a key conflict is logged, never fatal). Requires **Rust 1.94+**
and the Microsoft **WebView2** runtime (preinstalled on Windows 11). The shell talks to the backend on `127.0.0.1:8765`, so start
that first (`.\Start-NEXUS.ps1 -NoBrowser`).

```powershell
cargo install tauri-cli --version "^2" --locked
cd frontend; pnpm install; pnpm build; cd ..
cargo tauri dev      # or: cargo tauri build  (NSIS installer)
```

Closing the window hides it to the tray; use the tray **Quit** to exit. Regenerate the icon set with `python scripts/make_icon.py`.

## Official In-Container Authentication (Never Copy Host Credentials)

```powershell
# Show exact official commands (no credentials read or copied)
python -m nexus.auth_setup codex        # codex login --device-auth
python -m nexus.auth_setup antigravity  # agy.exe login --no-browser
python -m nexus.auth_setup claude       # claude auth login (subscription only)

# Zero-token status checks inside each isolated AppContainer (exit 0 only when signed in)
python -m nexus.auth_setup claude --check
python -m nexus.auth_setup antigravity --check
python -m nexus.auth_setup codex --check
```

Failover order defaults to `claude -> antigravity -> codex`. Override it with the
`NEXUS_PROVIDER_ORDER` environment variable (for example `codex,claude,antigravity`),
`python -m nexus --provider-order ...`, or the `provider_order` setting
(precedence: flag, env var, setting, default). `codex.exe` is discovered automatically,
including versioned `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` folders;
`--executable` always wins.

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

## Shared Project Registry (Claude + Antigravity + Codex see the same projects)

NEXUS indexes every project under its workspace roots into a normalized **Project Manifest** (id, name, root, origin
`codex|antigravity|claude|local`, branch, remote with credentials stripped, dirty flag, detected stack, summary,
grouped Git worktrees, last activity). Discovery is bounded and read-only: it skips `node_modules`, `.venv`, `dist`,
`build`, `.git`, `__pycache__`, `.nexus/logs`, never follows symlinked directories, and folds linked worktrees into their
parent project.

- Roots: `NEXUS_WORKSPACE_ROOTS` (`;` on Windows, `:` elsewhere; optional `origin=path`) or, by default, `~\Documents\Codex`
  (Windows) plus the NEXUS repo root. Add/remove more with `POST /api/projects/roots` or the UI.
- API: `GET /api/projects`, `POST /api/projects/rescan`, `POST /api/projects/roots`,
  `GET /api/projects/{id}/context`, `POST /api/projects/{id}/sync-context`, `POST /api/projects/{id}/ledger`.
- CLI: `python -m nexus.projects roots | scan | list | sync <id> [--dry-run]`.
- Every dispatched task (and every failover handoff) carries a compact **Shared Project Context Packet**: the project
  manifest, the shared ledger (decisions, completed work, active errors, file-scope boundaries), recent cross-AI handoffs
  and an index of all other projects. It is rendered as data, not instructions.
- **Opt-in sync** (`sync-context`) creates or appends `AGENTS.md` (single source of truth for Codex and Antigravity, kept
  under 24 KB), makes `CLAUDE.md` import it with `@AGENTS.md`, and writes `.nexus/project-memory.json`. It never overwrites
  existing text, never touches symlinks, and never writes secrets. Nothing is synced unless you ask.

## Industrial 3D Command Matrix (frontend)

`frontend/` is a React 18 + Vite + Tailwind app. Layout: top command bar (project pill, routing badge, `Ctrl+K`, 3D/2D toggle) |
left Shared Projects Explorer + workload/isolation telemetry | centre orchestration viewport | right Failover Chain Sequencer |
bottom command composer (`Ctrl+Enter`) and a multiplexed log console.

- **3D viewport** (`three` + `@react-three/fiber@8` + `drei`, lazy-loaded in its own chunk): a coordination hub and three provider cores
  (Claude amber, Antigravity cyan, Codex emerald) joined by conduits. Core state is derived only from real backend data
  (`components/matrix/matrixModel.ts`). A provider that was never verified is `UNKNOWN`, never `READY`.
- **WebGL is optional.** No WebGL, a lost context, or any render error drops to the 2D tactical graph with a visible notice;
  `prefers-reduced-motion` is honoured. Choose with the 3D/2D toggle (stored in `localStorage`).
- **Honest telemetry.** Quota percentages and the 20% / 10% markers appear only when the provider reports real telemetry; otherwise `UNKNOWN`.
  Isolation fields (`AppContainer SID`, `paid_api_env_stripped`, `credentials_copied`) show a real `--check` report or "not checked".
- Dispatch stays fail-closed until the isolation boundary is verified (the composer says "plans only").

```powershell
cd frontend
pnpm install
pnpm typecheck; pnpm test; pnpm build   # tests mock WebGL, so they pass without a GPU
```

## Architecture

- `nexus/isolation.py` — Hardened non-admin Windows AppContainer runner & self-test (`build_worker_env` strips paid API keys by default; `System32` PowerShell fallback for CI runners)
- `nexus/store.py` — Transactional SQLite WAL ledger (`tasks`, `task_meta`, `projects`, `providers`, `handoffs`, `checkpoints`, `roles`, `events`, `reviews`, `memory`, `approvals`, `settings`, `audit_log`)
- `nexus/adapters.py` — Official `CodexAdapter`, `AntigravityAdapter` (`agy.exe --no-server --sandbox --output-format stream-json`), and CI `SimulatedAdapter`
- `nexus/events_parser.py` — Redacted JSONL / `stream-json` parsers for Codex and Antigravity (drops private `reasoning`/`thought`/`thinking` deltas)
- `nexus/worker.py` — Fail-closed dispatch guard, worktree change collector, path-scope verifier, and `nexus.completion.v1` artifact builder
- `nexus/router.py` — 10 routing modes (including `autonomous`), bounded exponential backoff, quota-aware failover, and deterministic master-prompt DAG decomposer
- `nexus/failover.py` — Independent deterministic bidirectional failover, 20%/10% quota thresholds, handoff packages, checkpoints, dynamic role reassignment, and recovery hysteresis
- `nexus/coordinator.py` — Sole coordinator authority (fenced leases, crash recovery, stream ingestion, scope-checked completion, plan import, ledger export, fail-closed gate, measured analytics)
- `nexus/benchmark.py` — Deterministic zero-model-call local benchmark (`python -m nexus.benchmark`)
- `nexus/worktrees.py` — Read-only Git inspection & protected-branch guardrails
- `nexus/redaction.py` — Automatic secret redaction for events, logs, memory, handoffs, and diffs
- `nexus/api.py` — Loopback-only FastAPI v0.3.0 server with restricted CORS, real SSE event stream (`/api/v1/events/stream`), plan import (`/api/v1/plans/import`), and ledger export (`/api/v1/ledger/export`)
- `frontend/` — React + TypeScript + Vite + Tailwind CSS + React Flow Command Center (11 screens, built with `pnpm`)
- `samples/demo-plan.json` — Example declarative cross-provider DAG plan

## Documentation

- [User Guide](docs/USER_GUIDE.md)
- [Architecture & Mermaid Diagrams](docs/ARCHITECTURE.md)
- [Security Model](SECURITY.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Verified Provider Capabilities](.nexus/PROVIDER_CAPABILITIES.md)
- [API v1 Contract](.nexus/contracts/api-v1.md)

## Tests & Benchmark

```powershell
# Backend, isolation, failover, worker, parser, security, and live HTTP API tests
# (test-only deps: httpx for FastAPI's TestClient, pytest optional)
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v

# Zero-model-call deterministic scheduler benchmark
python -m nexus.benchmark

# Frontend typecheck, Vitest, and production build
cd frontend
pnpm typecheck
pnpm test
pnpm build
```
