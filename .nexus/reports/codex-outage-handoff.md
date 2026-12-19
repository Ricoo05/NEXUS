# Codex Outage & Structured Engineering Handoff

## Outage record (honest provenance)
- **Provider**: `codex`
- **Reported state**: `quota_exhausted`
- **Confidence / source**: `user_reported` / `user_report` (NOT independently confirmed by automated provider billing API)
- **Transition type**: Manual user-directed continuity transition to Google Antigravity — NOT claimed as an automated NEXUS failover.
- **Preserved work**: All Codex commits on `integration` (`d9d9650`), `nexus/codex/backend`, and `NEXUS` contracts were preserved untouched.

## What Antigravity implemented on `nexus/antigravity/platform`
1. **Windows AppContainer Isolation Runner** (`nexus/isolation.py`, `tests/test_isolation.py`)
   - Non-admin AppContainer (`S-1-15-3-1` `internetClient` only; NO `LoopbackExempt`; NO `S-1-15-3-3`).
   - Strips inherited capability SIDs (`icacls /inheritance:r`) — caught stray `%TEMP%` `S-1-15-3-2968813833-...:(I)(F)` ACE!
   - Verified: assigned write allowed; unassigned write/create/delete/rename/traversal/hardlink denied; IPv4 & IPv6 loopback helpers blocked; host Windows Named Pipe blocked; grandchild `cmd.exe` write denied; outbound HTTPS to `api.openai.com:443` and `daily-cloudcode-pa.googleapis.com:443` succeeded.
   - `build_worker_env()` strips paid API keys by default.
   - Production dispatch remains **fail-closed** (`dispatch_ready=False`, `dispatch_reason="isolation_unavailable"`) because in-container provider authentication is not yet verified.
2. **Autonomous Bidirectional Failover & Registry** (`nexus/failover.py`, `nexus/store.py`, `nexus/coordinator.py`, `nexus/router.py`, `nexus/adapters.py`, `nexus/redaction.py`, `nexus/worktrees.py`, `nexus/auth_setup.py`, `tests/test_platform.py`, `tests/test_failover.py`)
   - Companion `task_meta` table preserves Codex's original 5-column `tasks` bootstrap schema.
   - Persistent `providers` registry (incl. `recovering`, `confidence`, `source`, `quota_remaining_pct`, `reset_at`, `rate_limit_state`, `recovery_stage`, `failure_streak`).
   - Durable `handoffs`, `checkpoints`, `roles`, `events`, `reviews`, `memory`, `approvals`, `settings`, `audit_log` tables.
   - Configurable warning/critical quota thresholds (20%/10%, active only when numeric quota exists; otherwise `unknown` + reactive failover).
   - Bidirectional failover (`codex <-> antigravity`), dynamic role reassignment (`lead_engineering_agent`, etc.), recovery hysteresis (`recovering` -> `available`), safe pause when both providers unavailable, paid API fallback locked `false` (`403` + approval request).
   - Official auth helper prints `codex login --device-auth` and `agy.exe login --no-browser` without extracting or copying credentials.
3. **NEXUS Command Center Frontend** (`frontend/`)
   - React + TypeScript + Vite + Tailwind CSS + React Flow (built with `pnpm 11.25.0`).
   - 11 screens: Mission Control, Provider Ops, **Failover & Roles**, Task Graph (React Flow DAG), Live Activity (SSE stream), Git Operations (read-only), Review Center, Analytics (measured only), Project Memory (secret-redacted), Settings & Approvals, Security & Audit (live AppContainer self-test).
   - One-command launcher (`start-nexus.ps1`) and GitHub Actions CI (`.github/workflows/ci.yml`).

## Review checklist for Codex upon recovery
- Verify `nexus/isolation.py` ACL hardening on Windows paths with spaces and multi-user setups.
- Verify `nexus/failover.py` race handling under concurrent outage + manual transfer calls.
- Verify `frontend/src/components/FailoverPanel.tsx` renders properly with real recovery events.
- Do not flip `dispatch_ready=True` until official in-container authentication (`codex login --device-auth`, `agy.exe login --no-browser`) passes end-to-end inside an isolated AppContainer.
