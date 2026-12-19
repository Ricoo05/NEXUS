"""Official interactive auth helper for isolated AppContainer profiles.

NEVER extracts, copies, or inspects OAuth tokens or credential files.
Prints exact commands or launches the provider's official interactive login flow
(`codex login --device-auth` or `agy.exe login --no-browser`) only when explicitly invoked.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys


def get_official_auth_instructions(provider: str, local_tools: Path | None = None) -> dict[str, object]:
    if provider == "codex":
        exe = shutil.which("codex") or "codex"
        return {
            "provider": "codex",
            "command": [exe, "login", "--device-auth"],
            "flow": "device_auth",
            "note": (
                "Run this inside the isolated worker profile with CODEX_HOME pointed at the worker's "
                "dedicated directory. Never copy host ~/.codex credentials."
            ),
        }
    if provider == "antigravity":
        candidate = (local_tools / "agy.exe") if local_tools is not None else None
        exe = str(candidate) if candidate is not None and candidate.is_file() else (shutil.which("agy") or "agy.exe")
        return {
            "provider": "antigravity",
            "command": [exe, "login", "--no-browser"],
            "flow": "no_browser_code_paste",
            "note": (
                "Run this inside the isolated worker profile with HOME/USERPROFILE (or acp --app-data-dir) "
                "pointed at the worker's dedicated directory. Paste the authorization code from your browser. "
                "Never copy host ~/.gemini credentials."
            ),
        }
    raise ValueError(f"unknown provider: {provider}")


def main(argv: list[str] | None = None) -> int:
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=["codex", "antigravity"])
    parser.add_argument("--local-tools", type=Path, default=None)
    args = parser.parse_args(argv)
    print(json.dumps(get_official_auth_instructions(args.provider, args.local_tools), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
