# NEXUS architecture v1

## Authority and components

The coordinator is the sole authority for project registration, assignments, leases, worktrees, verification and integration. SQLite in WAL mode is the canonical transactional runtime ledger; .nexus/TASK_LEDGER.json is a human-readable snapshot, not a writable authority. Versioned contracts and decisions live in this directory. Workers receive bounded context packets and submit evidence over a task-scoped interface, never direct coordinator database write access.

The backend exposes a versioned localhost API. Provider adapters discover availability and report authentication, quota and billing as unknown unless supported evidence is available. Scheduler validates a DAG and uses transactional leases and fencing. Completion requires verification, not process exit. Worktree per task; integration branch and independent review, no direct protected-main edits. Dashboard is a client of real backend contracts.

## Security invariant

No real provider worker is dispatched unless a verified per-task execution boundary confines every write path, including built-in tools, child processes, IPC, MCP and remote services. Merely using Git worktrees, Windows sandbox for shell commands, file attributes or pre-merge checks does not establish this guarantee. MXC has been shown to permit a sandboxed process to invoke a more-privileged local service that wrote a forbidden file; no unrestricted host bridge may be connected to workers. A provider that cannot meet this invariant remains blocked with isolation_unavailable. Simulation is clearly labelled and never used to claim physical isolation.

Verification commands are untrusted and require a policy boundary; argv alone does not make them safe. All paths are canonicalized and validated, including Windows drive, case and symlink behavior. Changes and effects need review and audit logs.

## Initial contracts

See contracts/task.schema.json and contracts/completion.schema.json. Contracts are versioned and changed before dependent UI work. Credentials stay in provider-controlled stores and never reach frontend or project memory.
