# NEXUS — Cross-Provider Engineering Orchestrator

**NEXUS** unifies **Claude Code**, **Google Antigravity CLI (`agy.exe`)**, and **OpenAI Codex CLI** inside one fast, calm, Codex-style desktop workspace (default failover order `claude -> antigravity -> codex`). It runs official subscription-backed CLIs inside hardened Windows AppContainer isolation with dynamic scoped project ACLs, Combined-Intelligence Council synthesis, real-time streaming, cancellation, durable SQLite WAL threads, autonomous bidirectional quota-aware failover, and native single-window auto-close.

> **Security & billing invariants:**
> - **Fail-closed dispatch:** Live execution unlocks only after `verify_appcontainer_boundary()` passes inside a non-admin Windows AppContainer.
> - **Zero credential extraction:** Each provider signs in natively inside its own persistent AppContainer profile (`credentials_copied: false`).
> - **No silent paid API fallback:** `paid_api_env_stripped: true` and `paid_api_fallback: false` by default.
> - **Honest telemetry:** Quota and billing remain **`unknown`** unless officially exposed by the provider CLI.

## Quick Start (Windows 11)

One-time setup, then a single **NEXUS** Desktop icon:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File .\Install-DesktopShortcut.ps1
```

Double-click **NEXUS** on your Desktop (or run `.\Start-NEXUS.ps1`). It:
- Resolves Python + built `frontend\dist` automatically (falls back to `npm.cmd` / `vite.cmd` if `pnpm` is unavailable).
- Launches the loopback FastAPI backend + built UI in **~2.7–3.3s** while running zero-token AppContainer auth checks, CLI flag probes, and the isolation self-test in parallel in the background.
- Opens an isolated **Microsoft Edge App Mode** window (`%LOCALAPPDATA%\NEXUS\edge-app-profile`, never touching personal Edge tabs).
- **Closes automatically** when you close the main window (`Wait-NexusAppWindow` + backend `/api/lifecycle/{heartbeat,closing}` watchdog with 25s startup grace and 5.5s reload grace so `Ctrl+R` never kills the server).

`Stop-NEXUS.ps1` remains in the repository as a developer fallback (`Install-DesktopShortcut.ps1` removes redundant `NEXUS Stop.lnk` shortcuts by default). Developer hot-reload mode: `.\scripts\Start-NEXUS-Dev.ps1`.

### Optional: Native Tauri v2 Shell

`src-tauri/` wraps the built UI in a frameless native window with a system tray and global `Ctrl+Shift+N` shortcut. Requires Rust 1.94+ and WebView2. Start the backend first (`.\Start-NEXUS.ps1 -NoBrowser -NoAutoShutdown`), then run `cargo tauri dev` or `cargo tauri build`.

## V2 Desktop Workspace (`frontend/`)

React 18 + TypeScript + Vite + Tailwind CSS:
- **Collapsible Left Sidebar:** `+ New Thread`, searchable **Project Registry** (45+ scanned local + Codex projects with grouped Git worktrees, plus `All Projects`), opt-in `Sync AGENTS.md` modal, thread history, and bottom provider status pill.
- **Center Thread Canvas:** Clean streaming markdown thread view with honest live progress (`Running Claude, Antigravity… · Ns` + live partial preview; flips to `Synthesizing response…` only once synthesis starts), inline file-diff cards, and a collapsible **Compare** accordion for multi-model runs.
- **Composer & Controls:**
  - Modes: **Combined (Council)**, **3-Way Split**, **Auto Failover**, **Single AI**.
  - **Models & Reasoning Effort** popover: `Fast`, `Balanced`, `Max Intelligence` presets, per-provider enable/disable checkboxes persisted in `localStorage` (e.g. keep Codex unchecked when out of quota), verified status badges, and `custom model id` support.
  - Inline **Stop** button wired to `POST /api/threads/{id}/cancel` for immediate Job Object termination.
- **Slide-Over Right Drawer (closed by default):** Live Git diffs, failover chain order, honest `UNKNOWN` quota/billing status, AppContainer auth/isolation probes, raw event log, and emergency stop controls.
- **`Ctrl+K` Command Palette** (`Esc` closes popovers and drawer) and a top-level React `ErrorBoundary`.

## Official In-Container Authentication

```powershell
# Print official interactive login commands (never reads or copies host creds)
python -m nexus.auth_setup claude       # claude auth login (subscription only)
python -m nexus.auth_setup antigravity  # agy.exe login --no-browser
python -m nexus.auth_setup codex        # codex login --device-auth

# Zero-token status checks inside each persistent AppContainer profile
python -m nexus.auth_setup claude --check
python -m nexus.auth_setup antigravity --check
python -m nexus.auth_setup codex --check
```

Override failover order via `NEXUS_PROVIDER_ORDER` (e.g. `codex,claude,antigravity`), `--provider-order`, or the `provider_order` setting. Override workspace scan roots via `NEXUS_WORKSPACE_ROOTS`. Override model defaults via `NEXUS_MODEL_CATALOG` or `~/.nexus/model_catalog.json`.

## Isolation & Universal Project Access

Run the standalone non-admin Windows AppContainer boundary self-test (no Docker, no WSL):

```powershell
python -m nexus.isolation --check-outbound
```

When a thread targets any indexed project (`@project`), NEXUS:
1. Resolves its real absolute `root_path` via `nexus/projects.py` and rejects drive roots, home root, Windows system directories, `AppData`, `auth-profiles`, and reparse points (`is_safe_project_dir()`).
2. Grants only that provider's AppContainer SID refcounted `(OI)(CI)(RX)` (read/analysis) or `(OI)(CI)(M)` (explicit `split_part` worktree edit) on that single directory and revokes it cleanly via `icacls /remove:g` on exit (`scoped_project_acl()`).
3. Scopes `GIT_CONFIG_*` `safe.directory` strictly to that project root (never `*`), appends `C:\Program Files\Git\cmd` to worker `PATH` when present, binds `stdin` to `NUL`, tails stdout live every 120ms, and enforces `KILL_ON_JOB_CLOSE` Job Object cleanup.
4. Injects a compact (`< 8 KB`), secret-redacted **context packet** (`root_path`, branch, `git status --short`, last 10 `git log --oneline` commits, top-level files, `README` and `TODO` excerpts; `@all-projects` receives a portfolio index with resolved paths).

### Verified CLI Execution Flags (Windows AppContainer)
- **Claude (`claude.exe`):** `--permission-mode dontAsk --permission-prompts none --disallowedTools Bash --allowedTools Read Glob Grep PowerShell --add-dir <project_root>` for read turns (`acceptEdits` + `Edit Write` for write turns). MSYS2 `bash.exe` crashes in AppContainer (`NtCreateDirectoryObject 0xC0000022`), so `PowerShell` is used instead while NTFS ACLs enforce read-only vs write.
- **Antigravity (`agy.exe`):** `--no-server --sandbox --mode plan --add-dir <project_root>` for read turns (`accept-edits` for write turns); no permission-bypass flag is ever passed, so a tool the mode does not allow is denied rather than silently approved. Verified real slugs: `gemini-helium-{low,medium,high,xhigh}` and `gemini-4-hydrogen-{low,medium,high,xhigh}` (`--effort` omitted when encoded in the slug).
- **Codex (`codex.exe`):** `--sandbox read-only --skip-git-repo-check` for read turns (`workspace-write` for write turns). Model slugs remain honestly marked `unverified` in `model_catalog.py` until live-tested.

## Architecture

- `nexus/isolation.py` — Hardened Windows AppContainer runner, `build_worker_env`, `is_safe_project_dir`, refcounted `scoped_project_acl`, Job Object cleanup, and self-test
- `nexus/auth_setup.py` — Persistent per-provider AppContainer profile login & zero-token `--check`
- `nexus/model_catalog.py` — Data-driven model & effort catalog, CLI flag verification (`probe_cli_flags`), and override loader
- `nexus/council.py` — Combined-Intelligence Council, 3-Way Split, Auto Failover, Single AI engine with live streaming deltas, `cancel_message`/`cancel_all`, and real `agy.exe`/`claude.exe` stream parsers
- `nexus/adapters.py` — Official `ClaudeAdapter`, `AntigravityAdapter`, `CodexAdapter`, and CI `SimulatedAdapter`
- `nexus/projects.py` — Read-only workspace discovery (worktree grouping, orphan filtering), rich `< 8 KB` repo snapshot context packets, and opt-in `AGENTS.md` / `CLAUDE.md` sync
- `nexus/store.py` — Transactional SQLite WAL ledger plus durable `StoreThreadStore`
- `nexus/failover.py` & `nexus/router.py` — Deterministic quota-aware failover, circuit breakers, cooldowns, checkpoints, and dynamic role reassignment
- `nexus/coordinator.py` — Sole coordinator authority, parallel startup auth checks, scoped AppContainer launcher, and measured analytics
- `nexus/api.py` & `nexus/__main__.py` — Loopback FastAPI v0.3.0 server with `/api/models`, `/api/threads`, `/api/threads/{id}/cancel`, `/api/lifecycle/{heartbeat,closing}`, SSE streams, and automatic single-window shutdown
- `Start-NEXUS.ps1`, `Stop-NEXUS.ps1`, `Install-DesktopShortcut.ps1`, `scripts/NexusCommon.ps1` — Silent Windows desktop launcher & single-icon installer

## Known Limitations

- Optional `rg.exe` on `PATH` is not bundled into the minimal AppContainer environment, so Claude's built-in `Glob`/`Grep` tools may fall back to `PowerShell` or `<project_context>`.
- Claude occasionally runs `git -C` directly before mounting `P:\` in AppContainer PowerShell 5.1 (in which case it relies on the live `git log` / `git status` already injected into `<project_context>`).
- Codex model IDs remain marked `unverified` in the catalog until tested live with available Codex quota.

## Tests & Benchmark

```powershell
# Backend, isolation, council, failover, project registry, and HTTP API tests
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests

# Deterministic zero-model-call scheduler benchmark
python -m nexus.benchmark

# Frontend typecheck, Vitest, and production build
cd frontend
pnpm typecheck   # or .\node_modules\.bin\tsc.cmd --noEmit
pnpm test        # or .\node_modules\.bin\vitest.cmd run
pnpm build       # or .\node_modules\.bin\vite.cmd build
```

Verified on Windows 11 (`nexus/v2/unified`): Backend **227/227 OK** (2 skipped), Frontend **8/8 Vitest** + clean TypeScript & Vite build, live Combined Council smoke tests (Claude `sonnet` + Antigravity `gemini-helium-low`, Codex disabled): `@atlas` **27.81s**, `@nexus` **36.27s**, cancel **0.83s**, leftover AppContainer ACEs **`[]`**, single-window auto-close **3.97s**.

## Documentation

- [User Guide](docs/USER_GUIDE.md)
- [Architecture & Mermaid Diagrams](docs/ARCHITECTURE.md)
- [Security Model](SECURITY.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Verified Provider Capabilities](.nexus/PROVIDER_CAPABILITIES.md)
- [API v1 Contract](.nexus/contracts/api-v1.md)
