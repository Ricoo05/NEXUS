# Coordination handoff

Architecture and schemas in this repository are canonical for NEXUS. Agents use distinct branches and worktrees with non-overlapping owned paths. Do not modify another agent's worktree. Do not expose the existing agent-bridge's privileged MCP server to isolated provider workers.

First deliverables: provider capability verification, coordinator backend, and independently implemented dashboard using the versioned API contract. Production worker execution is blocked until containment, authentication, billing and provider interfaces are verified.
