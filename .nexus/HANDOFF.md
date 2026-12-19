# Coordination handoff

Architecture and schemas in this repository are canonical for NEXUS. Agents use distinct branches and worktrees with non-overlapping owned paths. Do not modify another agent's worktree. Do not expose the existing `agent-bridge` privileged MCP server to isolated provider workers.

## Current status
- Codex outage (reported by user as exhausted credits; confidence `user_reported`, source `user_report`) is documented in `.nexus/reports/codex-outage-handoff.md`.
- Antigravity implemented the Windows AppContainer isolation runner, autonomous bidirectional quota-aware failover engine, expanded v1 API + SSE stream, and the full 11-screen NEXUS Command Center frontend on branch `nexus/antigravity/platform`.
- Production dispatch remains **fail-closed** (`dispatch_ready: false`, `dispatch_reason: "isolation_unavailable"`) until in-container provider authentication is verified with official `codex login --device-auth` / `agy.exe login --no-browser`.

## Priority from Rico (2026-12-20): Phase 1 before more features
Rico asked for this order. Finish these, each with tests, before starting new feature work:
1. **Local API token.** The loopback API needs a per-install token on every request. The Host/Origin guard in PR #7 (`nexus/localguard.py`) is a good start, but it is not authentication.
2. **Antigravity adapter permissions.** `nexus/adapters.py` still passes `--dangerously-skip-permissions` to `agy` in both plan and accept-edits modes. SECURITY.md says this flag is not used, so remove it or make the code and SECURITY.md agree.
3. **Prompts on the command line.** All adapters pass the prompt as a CLI argument (`-p <prompt>` for Antigravity). Pass it over stdin or a task-scoped temp file instead, so prompts don't show in process listings and don't hit command-line length limits.
4. **Limit detector.** `classify_cli_error` in `nexus/adapters.py` matches keywords anywhere in the whole output, so text like "429", "network" or "auth ... required" in normal model output can trigger a false failover. Classify from exit codes and the provider's own error lines or structured error events, and add tests with real quota, rate-limit and normal outputs.

Also open PRs for work that CI has not checked yet: `nexus/claude/adaptive-council` (commits newer than PR #7), `nexus/claude/ui-integrated`, `nexus/claude/ui-polish` and `nexus/antigravity/fresh-topic-ui`. PRs #5, #6 and #7 are waiting for Rico to merge; don't merge them yourselves.
