"""Run the NEXUS local loopback server with optional automatic single-window shutdown."""
import argparse
import os
from pathlib import Path
import threading
import time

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
    parser.add_argument(
        "--rotate-api-token",
        action="store_true",
        help="Replace the per-install API token (signs out every browser session and client).",
    )
    parser.add_argument(
        "--no-auto-shutdown",
        action="store_true",
        help="Disable the UI lifecycle watchdog (keep server running after the app window closes).",
    )
    args = parser.parse_args(argv)
    order = tuple(parse_provider_order(args.provider_order)) if args.provider_order else None
    dist = Path(args.frontend_dist) if args.frontend_dist else None
    server_holder: list[uvicorn.Server] = []

    def _trigger_shutdown() -> None:
        if server_holder:
            server_holder[0].should_exit = True

        def _force_exit() -> None:
            time.sleep(3.5)
            os._exit(0)

        threading.Thread(target=_force_exit, name="nexus-exit-guard", daemon=True).start()

    app = create_app(
        default_database_path(),
        provider_order=order,
        frontend_dist=dist,
        auto_unlock_live=True,
        auto_shutdown=not args.no_auto_shutdown,
        rotate_api_token=args.rotate_api_token,
        shutdown_callback=_trigger_shutdown,
    )
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port)
    server = uvicorn.Server(config)
    server_holder.append(server)
    server.run()


if __name__ == "__main__":
    main()
