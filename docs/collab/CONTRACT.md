# NEXUS V2 — Shared API Contract (v1)

Owner: **Claude lane** (`nexus/v2/orchestrator`). Consumers: Antigravity (frontend), Codex (store/dispatch).
Change requests go to `INBOX.jsonl` (`to: "claude"`), never by editing this file. Schema version: `1`.
Base URL: `http://127.0.0.1:8765` (loopback only). All bodies are JSON (UTF-8). Unknown fields MUST be ignored by consumers.

## Ground rules (carried over, non-negotiable)
- Dispatch is fail-closed. Live execution requires `dispatch_ready: true`. Otherwise a message is **rejected (409)** unless the
  request sets `"simulate": true`, in which case every event carries `"simulated": true` and no CLI is launched.
- Quota/billing are `unknown` unless a provider reports real telemetry. Never display invented percentages.
- Model ids and effort levels are **data**, served by `GET /api/models`. The UI must not hardcode them.
- Nothing here reads, returns or logs tokens/credentials.

---
## 1. `GET /api/models`
```json
{
  "schema_version": 1,
  "modes": ["council", "parallel_split", "failover", "single"],
  "providers": {
    "claude": {
      "execution_mode": "local_cli",
      "default_model": "opus",
      "models": [
        {"id": "opus", "label": "Opus 5.5", "efforts": ["low","medium","high","xhigh","max"], "default_effort": "high",
         "source": "user_specified", "verified": false}
      ],
      "custom_model_allowed": true,
      "flags": {"model": "--model", "effort": "--effort", "verified": false},
      "health": {"installed": true, "authentication": "signed_in", "state": "available", "quota": "unknown", "billing": "unknown"}
    },
    "codex":       {"...": "same shape; flags: -m and -c model_reasoning_effort=\"<e>\""},
    "antigravity": {"...": "same shape; flags: --model and --effort"}
  },
  "presets": {
    "fast":             {"claude": {"enabled": true, "model": "sonnet", "effort": "low"}, "codex": {...}, "antigravity": {...}},
    "balanced":         {"...": "..."},
    "max_intelligence": {"...": "..."}
  }
}
```
- `execution_mode`: `local_cli` | `byok_api` (Codex's `ProviderExecutionMode`; `byok_api` is the commercial adapter boundary).
- `verified: false` means the id/flag came from the user's brief and was never confirmed against the installed CLI.
  Show it, do not hide it. `flags.verified` becomes `true` only after a zero-token `--help` probe confirms the flag exists.
- `custom_model_allowed`: a free-text model id is accepted if it matches `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$`.
- `health` mirrors `/api/v1/providers` (no new telemetry is invented).

## 2. Threads
Thread object:
```json
{"id": "thr_01H...", "title": "string", "project_id": "finos-core | all-projects",
 "created_at": "ISO-8601Z", "updated_at": "ISO-8601Z", "message_count": 3, "last_mode": "council"}
```
- `POST /api/threads` body `{"project_id": "...", "title": "optional"}` → `201` thread. `project_id` is a manifest id or `all-projects`.
- `GET /api/threads?project_id=&limit=50` → `{"threads": [thread, ...]}` newest first.
- `GET /api/threads/{id}` → `{"thread": thread, "messages": [message, ...]}` oldest first. `404 {"error":"thread_not_found"}`.

Message object (one user turn + the run it triggered):
```json
{
  "id": "msg_...", "thread_id": "thr_...", "created_at": "...", "status": "queued|running|done|failed",
  "prompt": "...", "project_id": "...", "mode": "council", "preset": "balanced", "simulated": false,
  "provider_configs": {"claude": {"enabled": true, "model": "opus", "effort": "xhigh"}, "codex": {...}, "antigravity": {...}},
  "agents": {
    "claude": {"status": "ok|failed|quota|timeout|skipped|running", "model": "opus", "effort": "xhigh",
               "text": "raw response", "reasoning_summary": "string|null", "error_code": null,
               "duration_ms": 1234, "usage": {"input_tokens": null, "output_tokens": null}, "diff_ref": "string|null"}
  },
  "synthesis": {"provider": "claude", "status": "ok|failed|skipped", "text": "unified answer", "basis": ["claude","codex"]},
  "failover": [{"from": "claude", "to": "antigravity", "reason": "quota_exhausted", "checkpoint_id": "chk_...", "at": "..."}],
  "diff": null
}
```
`diff` (parallel_split / any mode that edits files): `{"parts": [{"provider","part_id","branch","worktree","files":["a.py"],"diff_ref"}], "summary": "string"}`.
`agents.*.text` is the raw, expandable per-AI response; `synthesis.text` is the single authoritative answer.

## 3. `POST /api/threads/{id}/messages`
Request:
```json
{"prompt": "...", "project_id": "optional (defaults to thread's)",
 "mode": "council | parallel_split | failover | single",
 "preset": "fast | balanced | max_intelligence | custom",
 "provider_configs": {"claude": {"enabled": true, "model": "opus", "effort": "xhigh"}, "codex": {...}, "antigravity": {...}},
 "primary": "claude", "simulate": false}
```
- `preset` fills any provider config you omit; `custom` requires every enabled provider to be listed. Explicit `provider_configs` entries always win.
- `mode=single` runs `primary` (default: first enabled provider). `failover` runs `primary` then hands off down the configured chain
  (`claude -> antigravity -> codex` by default). `council` runs all enabled providers in parallel then synthesises on the first healthy one.
- Response `202`: `{"message_id": "msg_...", "stream_url": "/api/threads/thr_.../stream?message_id=msg_...", "status": "queued", "simulated": false}`
- Errors: `404 thread_not_found`, `409 {"error":"dispatch_unavailable","reason":"isolation_unavailable"}`, `409 run_in_progress`,
  `422 {"error":"invalid_request","details":[{"field":"provider_configs.claude.model","msg":"..."}]}`.

## 4. `GET /api/threads/{id}/stream?message_id=…` (SSE, `text/event-stream`)
Each frame: `id: <seq>`, `event: <name>`, `data: <JSON>`. Reconnect with `Last-Event-ID` to replay missed events. A keep-alive comment (`: ping`)
is sent every 15 s. The envelope on every event: `{"seq": 7, "ts": "...", "thread_id": "...", "message_id": "...", "simulated": false, ...fields}`.

| event | fields |
|---|---|
| `agent_started` | `provider, model, effort, role` (`council_member`\|`split_part`\|`primary`\|`fallback`\|`synthesizer`), `part_id?` |
| `agent_delta` | `provider, text, channel` (`text`\|`reasoning_summary`) |
| `agent_done` | `provider, status` (`ok`\|`failed`\|`quota`\|`timeout`), `text?, error_code?, duration_ms, usage?, diff_ref?` |
| `failover_triggered` | `from, to, reason, checkpoint_id` |
| `synthesis_delta` | `provider, text` |
| `synthesis_done` | `provider, text, basis` (providers whose answers were used), `status` |
| `diff_ready` | `diff` (same shape as message.diff) |
| `message_done` | `status` (`done`\|`failed`), `message` (full message object) — always the last event |
| `error` | `code, msg` (run-level failure; followed by `message_done` with `status: failed`) |

## 5. Persistence contract (Codex `store.py`)
The orchestrator talks to storage only through this protocol (`nexus/council.py::ThreadStore`). Codex implements it in `store.py`;
until then an in-memory implementation is used.
```
create_thread(project_id, title) -> thread
list_threads(project_id=None, limit=50) -> [thread]
get_thread(thread_id) -> thread | None
list_messages(thread_id) -> [message]
get_message(message_id) -> message | None
save_message(message) -> None            # insert or replace by id
append_event(message_id, event) -> int   # returns seq; events are immutable
list_events(message_id, after_seq=0) -> [event]
```
All values are plain JSON-serialisable dicts exactly as shown above.
