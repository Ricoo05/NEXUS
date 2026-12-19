"""Official interactive auth helper for isolated AppContainer profiles.

NEVER copies, reads, inspects, or logs tokens from host or AppContainer profiles.
Each official CLI keeps its own OAuth token inside its isolated profile directory.
Prints exact commands, checks isolated login status, or launches the provider's
official interactive login flow (`codex login --device-auth`,
`agy.exe login --no-browser` or `claude auth login`) directly inside a dedicated
persistent Windows AppContainer profile with sanitized environment variables
(no paid API keys).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any

from .config import ProviderExecutionMode, load_config
from .providers import (
    CLAUDE_SUBSCRIPTION_AUTH_METHOD,
    SUPPORTED_PROVIDERS,
    classify_claude_auth,
    default_profile_root,
    find_claude_executable,
    find_codex_executable,
)
from .isolation import (
    build_worker_env,
    find_foreign_appcontainer_aces,
    grant_acl,
    harden_directory_acl,
    persistent_appcontainer_profile,
    run_in_appcontainer,
)


def _resolve_executable(
    provider: str,
    *,
    local_tools: Path | None = None,
    executable: str | None = None,
) -> str:
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"unknown provider: {provider}")
    if executable:
        return executable
    config = load_config()
    if provider in config.executables:
        return str(config.executables[provider])
    if provider == "codex":
        return find_codex_executable() or "codex"
    if provider == "antigravity":
        for directory in _tool_directories(local_tools or config.tools_dir):
            candidate = directory / "agy.exe"
            if candidate.is_file():
                return str(candidate)
        return shutil.which("agy") or "agy.exe"
    if provider == "claude":
        return find_claude_executable() or "claude"


def _tool_directories(configured: Path | None) -> list[Path]:
    from .projects import _resolve_worktree_main

    if configured is not None:
        return [configured]
    checkout = Path(__file__).resolve().parents[1]
    primary = _resolve_worktree_main(checkout) or checkout
    directories = [checkout / ".nexus/runtime/tools", primary / ".nexus/runtime/tools"]
    if local := os.environ.get("LOCALAPPDATA"):
        directories.append(Path(local) / "agy" / "bin")
    return directories



_STATUS_ARGS = {
    "codex": ["login", "status"],
    "antigravity": ["login", "--status"],
    "claude": ["auth", "status"],
}
_LOGIN_ARGS = {
    "codex": ["login", "--device-auth"],
    "antigravity": ["login", "--no-browser"],
    "claude": ["auth", "login"],
}


def get_official_auth_instructions(
    provider: str,
    local_tools: Path | None = None,
    executable: str | None = None,
) -> dict[str, Any]:
    exe = _resolve_executable(provider, local_tools=local_tools, executable=executable)
    if provider == "codex":
        return {
            "provider": "codex",
            "command": [exe, "login", "--device-auth"],
            "flow": "device_auth",
            "profile_name": "nexus.auth.codex",
            "note": (
                "Run with --launch to authenticate inside a persistent Windows AppContainer "
                "with CODEX_HOME pointed at the worker's dedicated directory. "
                "Never copy host ~/.codex credentials."
            ),
        }
    if provider == "claude":
        return {
            "provider": "claude",
            "command": [exe, "auth", "login"],
            "flow": "subscription_oauth",
            "profile_name": "nexus.auth.claude",
            "note": (
                "Run with --launch to authenticate inside a persistent Windows AppContainer "
                "with CLAUDE_CONFIG_DIR pointed at the worker's dedicated directory and paid "
                "API environment variables stripped. Sign in with your Claude subscription "
                "(never --console). Never copy host ~/.claude credentials."
            ),
        }
    return {
        "provider": "antigravity",
        "command": [exe, "login", "--no-browser"],
        "flow": "no_browser_code_paste",
        "profile_name": "nexus.auth.antigravity",
        "note": (
            "Run with --launch to authenticate inside a persistent Windows AppContainer "
            "with HOME/USERPROFILE/APPDATA/LOCALAPPDATA pointed at the worker's dedicated "
            "directory. Paste the authorization code from your browser. "
            "Never copy host ~/.gemini credentials."
        ),
    }


def _classify_auth_result(exit_code: int, stdout: str, stderr: str, provider: str | None = None) -> str:
    if provider == "claude":
        return classify_claude_auth(exit_code, stdout)[0]
    output = (stdout + "\n" + stderr).casefold()
    if "not logged in" in output or "not signed in" in output:
        return "signed_out"
    if exit_code == 0 and (
        (provider == "codex" and "logged in using chatgpt" in output)
        or (provider == "antigravity" and "signed in as " in output and "(google oauth)" in output)
        or (provider is None and ("logged in" in output or "signed in" in output))
    ):
        return "signed_in"
    if exit_code == 0 and ("logged in" in output or "signed in" in output):
        return "unsupported_auth_method"
    return "unknown"


def _prepare_profile_dir(provider: str, profile_root: Path, sid_str: str) -> tuple[Path, list[str]]:
    root = profile_root.resolve()
    target = root / provider
    profile_dir = target.resolve()
    if profile_dir != target:
        raise PermissionError("isolated profile path must not redirect")
    profile_dir.mkdir(parents=True, exist_ok=True)
    harden_directory_acl(profile_dir, sid_str, grant="(OI)(CI)(M)")
    # Create isolated subdirs so build_worker_env points APPDATA/LOCALAPPDATA/TEMP inside profile_dir.
    build_worker_env({}, worker_home=profile_dir)
    foreign = find_foreign_appcontainer_aces(profile_dir, allowed_sids=[sid_str])
    return profile_dir, foreign


def probe_isolated_auth(
    provider: str,
    *,
    profile_root: Path | None = None,
    local_tools: Path | None = None,
    executable: str | None = None,
    grant_local_exe_rx: bool = False,
) -> dict[str, Any]:
    """Check login status inside a persistent hardened AppContainer without copying host creds."""
    if load_config().execution_mode != ProviderExecutionMode.LOCAL_CLI:
        return {"provider": provider, "authentication": "unknown", "error": "local_cli mode required",
                "credentials_copied": False}
    exe = _resolve_executable(provider, local_tools=local_tools, executable=executable)
    exe_path = Path(exe)
    if not exe_path.is_file():
        return {
            "provider": provider,
            "authentication": "unknown",
            "installed": False,
            "error": f"Executable not found: {exe}",
            "credentials_copied": False,
        }

    status_args = _STATUS_ARGS[provider]
    root = profile_root or default_profile_root()
    with persistent_appcontainer_profile(f"nexus.auth.{provider}") as (profile_name, ac_sid, sid_str):
        profile_dir, foreign = _prepare_profile_dir(provider, root, sid_str)
        if foreign:
            return {
                "provider": provider,
                "profile_name": profile_name,
                "appcontainer_sid": sid_str,
                "authentication": "unknown",
                "error": f"Foreign AppContainer ACEs detected on profile dir: {foreign}",
                "credentials_copied": False,
            }
        if grant_local_exe_rx and local_tools is not None and exe_path.resolve().is_relative_to(local_tools.resolve()):
            grant_acl(exe_path, sid_str, "(RX)")
        env = build_worker_env(worker_home=profile_dir, allow_paid_api_env=False)
        try:
            res = run_in_appcontainer(
                [str(exe_path), *status_args],
                profile_dir,
                block_children=True,
                profile_name=profile_name,
                ac_sid=ac_sid,
                sid_str=sid_str,
                env=env,
                allow_internet=True,
                timeout_seconds=15,
            )
        except PermissionError as exc:
            return {
                "provider": provider,
                "profile_name": profile_name,
                "appcontainer_sid": sid_str,
                "profile_dir": str(profile_dir),
                "authentication": "unknown",
                "launch_error": str(exc),
                "credentials_copied": False,
            }
        extra: dict[str, Any] = {}
        if res.timed_out:
            auth = "unknown"
        elif provider == "claude":
            auth, extra = classify_claude_auth(res.exit_code, res.stdout)
        else:
            auth = _classify_auth_result(res.exit_code, res.stdout, res.stderr, provider)
        report = {
            "provider": provider,
            "profile_name": profile_name,
            "appcontainer_sid": sid_str,
            "profile_dir": str(profile_dir),
            "exit_code": res.exit_code,
            "timed_out": res.timed_out,
            "authentication": auth,
            "credentials_copied": False,
            "paid_api_env_stripped": True,
        }
        report.update(extra)
        return report


def launch_isolated_login(
    provider: str,
    *,
    profile_root: Path | None = None,
    local_tools: Path | None = None,
    executable: str | None = None,
    grant_local_exe_rx: bool = False,
) -> int:
    """Launch official interactive provider sign-in directly inside the hardened AppContainer."""
    if load_config().execution_mode != ProviderExecutionMode.LOCAL_CLI:
        raise PermissionError("local_cli mode required for isolated sign-in")
    exe = _resolve_executable(provider, local_tools=local_tools, executable=executable)
    exe_path = Path(exe)
    if not exe_path.is_file():
        print(f"Executable not found: {exe}", file=sys.stderr)
        return 2
    login_args = _LOGIN_ARGS[provider]
    root = profile_root or default_profile_root()
    with persistent_appcontainer_profile(f"nexus.auth.{provider}") as (profile_name, ac_sid, sid_str):
        profile_dir, foreign = _prepare_profile_dir(provider, root, sid_str)
        if foreign:
            print(f"Refusing launch: foreign AppContainer ACEs on {profile_dir}: {foreign}", file=sys.stderr)
            return 3
        if grant_local_exe_rx and local_tools is not None and exe_path.resolve().is_relative_to(local_tools.resolve()):
            grant_acl(exe_path, sid_str, "(RX)")
        env = build_worker_env(worker_home=profile_dir, allow_paid_api_env=False)
        print(f"[NEXUS] Launching official {provider} sign-in inside AppContainer {profile_name} ({sid_str})")
        print(f"[NEXUS] Isolated profile dir: {profile_dir}")
        res = run_in_appcontainer(
            [str(exe_path), *login_args],
            profile_dir,
            profile_name=profile_name,
            ac_sid=ac_sid,
            sid_str=sid_str,
            env=env,
            allow_internet=True,
            interactive=True,
        )
        return res.exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=list(SUPPORTED_PROVIDERS))
    parser.add_argument("--local-tools", type=Path, default=None)
    parser.add_argument("--executable", type=str, default=None)
    parser.add_argument("--profile-root", type=Path, default=None)
    parser.add_argument("--grant-local-exe-rx", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check isolated login status inside AppContainer")
    mode.add_argument("--launch", action="store_true", help="Run official interactive login inside AppContainer")
    args = parser.parse_args(argv)

    if args.check:
        report = probe_isolated_auth(
            args.provider,
            profile_root=args.profile_root,
            local_tools=args.local_tools,
            executable=args.executable,
            grant_local_exe_rx=args.grant_local_exe_rx,
        )
        print(json.dumps(report, indent=2))
        return 0 if report.get("authentication") == "signed_in" else 1
    if args.launch:
        return launch_isolated_login(
            args.provider,
            profile_root=args.profile_root,
            local_tools=args.local_tools,
            executable=args.executable,
            grant_local_exe_rx=args.grant_local_exe_rx,
        )
    print(json.dumps(get_official_auth_instructions(args.provider, args.local_tools, args.executable), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
