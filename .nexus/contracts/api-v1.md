# NEXUS local API v1 — bootstrap contract

All endpoints bind only to loopback. JSON responses, no credentials, prompts or full agent transcripts. These endpoints describe actual coordinator state; values not measured are `unknown`.

## GET /api/v1/status

Returns HTTP 200 with `{ "schema_version": 1, "service": "nexus", "dispatch_ready": false, "dispatch_reason": "isolation_unavailable", "providers": [{ "id": "codex"|"antigravity", "state": "unknown"|"available"|"busy"|"offline"|"auth_required"|"rate_limited"|"quota_exhausted"|"permission_blocked", "quota": "unknown", "billing": "unknown" }] }`. Readiness must remain false until real safety and billing checks exist.

## GET /api/v1/tasks

Returns HTTP 200 `{ "schema_version": 1, "tasks": [] }`, with each task containing `id`, `provider`, `objective`, `status` and `dependencies`. Empty is valid. Task data must come from the transactional coordinator ledger, not sample/demo data.

This bootstrap contract defines read-only monitoring only. UI controls for creating or starting tasks must remain disabled until real endpoints and isolation are implemented. Extend this document before adding controls.
