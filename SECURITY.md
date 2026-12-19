# Security Model & Honest Boundaries

NEXUS is built **fail-closed by default**: production dispatch refuses to run unless per-task containment and in-container authentication are both verified.

## Guarantees & Verified Controls

1. **Windows AppContainer Isolation (`nexus/isolation.py`)**
   - Non-admin AppContainer profile created per worker (`CreateAppContainerProfile`) with **only** `S-1-15-3-1` (`internetClient`).
   - **No** `LoopbackExempt` and **no** `privateNetworkClientServer` (`S-1-15-3-3`).
   - Strips inherited ACLs (`icacls /inheritance:r`) so stray capability SIDs (e.g., `%TEMP%` full-control ACEs) are never inherited into worker directories.
   - Refuses symlinks/junctions escaping assigned directories.
   - Empirically verified on Windows 11 Home (26300) and GitHub Actions `windows-latest`:
     - Assigned write allowed; unassigned write, create, delete, rename, traversal, and hardlink denied.
     - IPv4 `127.0.0.1` and IPv6 `[::1]` cooperative loopback write-helpers blocked.
     - Host Windows Named Pipes blocked.
     - Grandchild `cmd.exe` write denied.
     - Outbound HTTPS to `api.openai.com:443` and `daily-cloudcode-pa.googleapis.com:443` allowed.

2. **Billing & Credential Protection**
   - `paid_api_fallback` is locked **`false`** by default; `PUT /api/v1/settings` with `paid_api_fallback: true` returns HTTP `403` and creates a pending approval request.
   - `build_worker_env()` strips `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, `ANTHROPIC_API_KEY`, `AZURE_OPENAI_API_KEY`, and `CODEX_ACCESS_TOKEN` unless explicitly authorized.
   - Credentials are never extracted, copied, stored in project memory, or exposed to the frontend.
   - `nexus/redaction.py` redacts common keys, bearer tokens, and secret assignments across events, audit logs, memory, handoffs, and diffs.
   - `nexus/events_parser.py` explicitly drops hidden reasoning/thinking payloads.

3. **Localhost & Browser Safety**
   - API binds exclusively to `127.0.0.1:8765`.
   - CORS allows explicit loopback origins only (never `*`).
   - React renders agent/repo text safely without `dangerouslySetInnerHTML`.
   - Protected branches (`main`, `master`, `production`, `release`) are rejected by `validate_branch_name()`.

## Known Limitations (Not Yet Closed)

- **In-container provider authentication**: Host `~/.codex` and `~/.gemini` credentials are intentionally unreachable from inside AppContainer. Run `codex login --device-auth` / `agy.exe login --no-browser` inside an isolated worker profile before considering `dispatch_ready=True`.
- **Desktop apps / privileged MCP bridges**: Do not attach unrestricted host MCP servers (such as `agent-bridge`) to isolated worker processes.
- **No blanket bypass flags**: Do not use `--dangerously-skip-permissions` or `--dangerously-bypass-approvals-and-sandbox` in production workers.
- **Single-tenant loopback API**: Authentication is now required on the loopback API (see "Local API authentication"). The coordinator must still never be exposed beyond `127.0.0.1`.
- **Token file permissions on Windows**: `<db dir>/api_token` (default `~/.nexus/runtime/api_token`) is mode 0600 on POSIX. On Windows it relies on the user-profile ACL; no extra ACL hardening is applied or claimed.
- **`/health` is public** and reports `dispatch_ready`, `projects_indexed` and the version.
- **Cookie CSRF posture**: cookie-authenticated unsafe requests need `Sec-Fetch-Site` of `same-origin` or `none`. A request with no such header is allowed and rests on `SameSite=Strict`.

## Local API authentication (`nexus/apiauth.py`)

- A 256-bit per-install token is created on first start and stored in `<db dir>/api_token`. `python -m nexus --rotate-api-token` replaces it, which also ends every browser session.
- Programmatic clients send `Authorization: Bearer <token>`. Browsers use a stateless HMAC session cookie `nexus_session` (HttpOnly, SameSite=Strict, 7 days).
- The launcher gets a browser session without the token ever appearing in a URL: `POST /api/auth/nonce` (Bearer) returns a single-use nonce valid for 30 s, and `GET /auth/exchange?nonce=` sets the cookie and redirects to `/`. `POST /api/auth/login {token}` is the manual fallback and delays 0.25 s on a bad token.
- Public routes: `OPTIONS`, `GET/HEAD /health`, `GET /api/auth/status`, `POST /api/auth/login`, `GET /auth/exchange`, and static files that exist inside `frontend_dist`. Everything else, including `/docs`, `/openapi.json`, `/exams` and unknown paths, returns 401. Websockets are refused.
- A wrong Bearer token never falls back to the cookie.
- `NEXUS_API_TOKEN` and `NEXUS_API_TOKEN_FILE` are always stripped from worker environments.

## Failure classification

Provider failures are classified from diagnostics only: stderr, plain CLI lines and structured error events. Assistant text, deltas and successful results are never inspected, so model prose that mentions "429" or "quota" cannot trigger a failover. Providers forward only a fixed content-free marker (for example `quota exceeded`, `rate limit`, `not logged in`) when a run fails, never raw stderr.

## Prompt data fences

Stored thread history and project context are placed inside `<thread_history>` and `<project_context>` fences. Any literal fence tags inside that untrusted text are rewritten so it cannot close the fence early.
