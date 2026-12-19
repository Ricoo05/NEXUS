# NEXUS local API v1

All endpoints bind only to loopback (`127.0.0.1:8765`). Responses are JSON (or `text/event-stream` for SSE) with automatic secret redaction. Values not measured are `unknown`. CORS allows explicit loopback origins only (`127.0.0.1:5173`, `localhost:5173`, `127.0.0.1:8765`, `localhost:8765`).

## Core status & planning
- `GET /api/v1/status` — `schema_version`, `service`, `timestamp_utc`, `source`, `dispatch_ready` (fail-closed `false`), `dispatch_reason`, `paid_api_fallback` (`false`), `pause_all`, `emergency_stop`, `pending_approvals`, `task_counts`, `providers`
- `GET /api/v1/projects` / `POST /api/v1/projects` — register/list local repositories
- `POST /api/v1/plans/submit` — deterministic master-prompt → validated DAG persisted transactionally (zero model tokens)

## Tasks & providers
- `GET /api/v1/tasks` / `POST /api/v1/tasks`
- `POST /api/v1/tasks/{id}/cancel`
- `POST /api/v1/tasks/{id}/reassign`
- `GET /api/v1/providers[?refresh=true]` — redacted CLI discovery
- `POST /api/v1/providers/{id}/pause` / `resume`

## Streaming, Git, reviews, memory, governance & security
- `GET /api/v1/events` & `GET /api/v1/events/stream` — monotonic Server-Sent Events (`Last-Event-ID` supported)
- `GET /api/v1/git/status[?project_id=...&diff_base=...]` — read-only branches, worktrees, commits, conflicts, bounded diff
- `GET /api/v1/reviews` / `POST /api/v1/reviews` / `POST /api/v1/reviews/{id}/decide`
- `GET /api/v1/memory[?q=...]` / `POST /api/v1/memory` — secret-redacted project memory
- `GET /api/v1/approvals` / `POST /api/v1/approvals` / `POST /api/v1/approvals/{id}/decide`
- `GET /api/v1/settings` / `PUT /api/v1/settings` — attempting `paid_api_fallback: true` returns HTTP `403` and logs an approval request
- `POST /api/v1/control/pause` | `resume` | `emergency-stop`
- `GET /api/v1/analytics` — measured DB metrics only; missing quotas remain `unknown`
- `GET /api/v1/audit`
- `GET /api/v1/isolation/status[?run_probe=true]` — runs non-admin Windows AppContainer self-test when requested
