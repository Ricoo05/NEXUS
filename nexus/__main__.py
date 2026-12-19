"""Run the initial read-only monitor on loopback only."""
import argparse
from pathlib import Path

import uvicorn

from .api import create_app
from .router import PROVIDER_ORDER_ENV_VAR, parse_provider_order


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider-order",
        default=None,
        help=f"Failover order, e.g. claude,antigravity,codex (default). Overrides ${PROVIDER_ORDER_ENV_VAR}.",
    )
    args = parser.parse_args(argv)
    order = tuple(parse_provider_order(args.provider_order)) if args.provider_order else None
    database = Path.home() / ".nexus" / "runtime" / "coordinator.sqlite3"
    uvicorn.run(create_app(database, provider_order=order), host="127.0.0.1", port=8765)


if __name__ == "__main__":
    main()
