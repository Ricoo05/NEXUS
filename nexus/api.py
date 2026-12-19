"""Read-only local monitoring API. Provider dispatch deliberately fails closed."""
from pathlib import Path
from fastapi import FastAPI
from .store import Store


def create_app(database: Path) -> FastAPI:
    store = Store(database)
    app = FastAPI(title="NEXUS", version="0.1.0")

    @app.get("/api/v1/status")
    def status():
        return {
            "schema_version": 1,
            "service": "nexus",
            "dispatch_ready": False,
            "dispatch_reason": "isolation_unavailable",
            "providers": [
                {"id": name, "state": "unknown", "quota": "unknown", "billing": "unknown"}
                for name in ("codex", "antigravity")
            ],
        }

    @app.get("/api/v1/tasks")
    def tasks():
        return {"schema_version": 1, "tasks": store.list_tasks()}

    return app
