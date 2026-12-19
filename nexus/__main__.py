"""Run the initial read-only monitor on loopback only."""
from pathlib import Path
import uvicorn
from .api import create_app


def main():
    database = Path.home() / ".nexus" / "runtime" / "coordinator.sqlite3"
    uvicorn.run(create_app(database), host="127.0.0.1", port=8765)


if __name__ == "__main__":
    main()
