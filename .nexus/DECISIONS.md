# Decisions

- 2026-12-19: Establish a new repository on integration branch. Existing agent-bridge remains a compatibility communication channel, not NEXUS runtime authority.
- 2026-12-19: SQLite WAL is canonical; JSON ledger is a generated/exported snapshot.
- 2026-12-19: Production dispatch fails closed until all provider write surfaces and IPC are physically contained and verified. Quota, billing and provider capabilities default to unknown.
- 2026-12-19: The installed Python is 3.11.9; prefer compatibility rather than falsely requiring 3.12 until a supported installation is available.
