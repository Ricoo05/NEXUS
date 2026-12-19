"""Run the initial read-only monitor on loopback only."""
import argparse
from pathlib import Path

import uvicorn

from .api import create_app
from .router import PROVIDER_ORDER_ENV_VAR, parse_provider_order
from .store import default_database_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider-order",
        default=None,
        help=f"Failover order, e.g. claude,antigravity,codex (default). Overrides ${PROVIDER_ORDER_ENV_VAR}.",
    )
    parser.add_argument(
        "--frontend-dist",
        default=None,
        help="Serve this built frontend (the Vite dist directory) from the same loopback port. Overrides $NEXUS_FRONTEND_DIST.",
    )
    parser.add_argument("--port", type=int, default=8765, help="Loopback port (the host is always 127.0.0.1).")
    args = parser.parse_args(argv)
    order = tuple(parse_provider_order(args.provider_order)) if args.provider_order else None
    dist = Path(args.frontend_dist) if args.frontend_dist else None
    uvicorn.run(
        create_app(
            default_database_path(),
            provider_order=order,
            frontend_dist=dist,
            auto_unlock_live=True,
        ),
        host="127.0.0.1",
        port=args.port,
    )


if __name__ == "__main__":
    main()
