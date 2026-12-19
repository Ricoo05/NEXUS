# NEXUS

A local, cross-provider orchestration project under development. See [.nexus/PROJECT_CONTEXT.md](.nexus/PROJECT_CONTEXT.md) and [.nexus/ARCHITECTURE.md](.nexus/ARCHITECTURE.md). Real agent dispatch is intentionally blocked until full provider isolation, billing and authentication requirements have been verified.

## Run the read-only backend

Requires Python 3.11 or newer. From this directory in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m nexus
```

The monitor binds only to `127.0.0.1:8765`; its `/api/v1/status` and
`/api/v1/tasks` endpoints expose current state. The SQLite database is created
in `~/.nexus/runtime/`. There are currently no task-creation, execution,
scheduling, agent integration, review, or dashboard features. Both provider
statuses remain unknown. A deterministic dependency and path-overlap planner
is included, but it is not connected to task submission or worker dispatch.
Do not treat the monitor as an operational scheduler.

Run the current checks with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
