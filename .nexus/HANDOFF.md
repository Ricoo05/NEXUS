# Coordination handoff

Architecture and schemas in this repository are canonical for NEXUS. Agents use distinct branches and worktrees with non-overlapping owned paths. Do not modify another agent's worktree. Do not expose the existing `agent-bridge` privileged MCP server to isolated provider workers.

## Current status
- Codex outage (reported by user as exhausted credits; confidence `user_reported`, source `user_report`) is documented in `.nexus/reports/codex-outage-handoff.md`.
- Antigravity implemented the Windows AppContainer isolation runner, autonomous bidirectional quota-aware failover engine, expanded v1 API + SSE stream, and the full 11-screen NEXUS Command Center frontend on branch `nexus/antigravity/platform`.
- Production dispatch remains **fail-closed** (`dispatch_ready: false`, `dispatch_reason: "isolation_unavailable"`) until in-container provider authentication is verified with official `codex login --device-auth` / `agy.exe login --no-browser`.
