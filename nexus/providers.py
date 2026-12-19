"""Read-only provider CLI discovery; never invokes a model or exposes output."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterable, Mapping

SUPPORTED_PROVIDERS = ("claude", "antigravity", "codex")  # default failover order
# `claude auth status` reports `authMethod`; only the subscription login is acceptable.
CLAUDE_SUBSCRIPTION_AUTH_METHOD = "claude.ai"


def default_profile_root(env: Mapping[str, str] | None = None) -> Path:
    base = (os.environ if env is None else env).get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "NEXUS" / "auth-profiles"


def classify_claude_auth(exit_code: int, stdout: str) -> tuple[str, dict[str, Any]]:
    """Classify `claude auth status` from its JSON plus exit code (never from free text).

    Returns (authentication, details). Only whitelisted, non-secret fields are surfaced; the raw
    CLI output is never returned, stored, or logged.
    """
    try:
        data = json.loads((stdout or "").strip())
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        return "unknown", {}
    details: dict[str, Any] = {}
    for src_key, out_key in (("configDirectory", "config_directory"), ("loginExpiresAt", "login_expires_at")):
        value = data.get(src_key)
        if isinstance(value, str) and value:
            details[out_key] = value
    method = data.get("authMethod")
    if exit_code != 0 or method == "none" or data.get("loggedIn") is False:
        return "signed_out", details
    if method == CLAUDE_SUBSCRIPTION_AUTH_METHOD and data.get("loggedIn") is True:
        return "signed_in", details
    # Logged in, but not through the subscription (api_key, api_key_helper, oauth_token,
    # third_party, or an unknown/missing value): never accepted, since it may bill an API account.
    if isinstance(method, str) and method:
        details["auth_method"] = method
    return "unsupported_auth_method", details

_SHIM_SUFFIXES = (".cmd", ".bat", ".ps1")


def _environ(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _newest_valid_file(candidates: Iterable[Path]) -> Path | None:
    """Return the most recently modified regular file (ties broken by path, deterministically)."""
    valid: list[tuple[int, str, Path]] = []
    for candidate in candidates:
        try:
            if candidate.is_file():
                valid.append((candidate.stat().st_mtime_ns, str(candidate), candidate))
        except OSError:
            continue
    if not valid:
        return None
    valid.sort(key=lambda item: (item[0], item[1]))
    return valid[-1][2]


def _is_shim(path: str) -> bool:
    return path.lower().endswith(_SHIM_SUFFIXES)


def _prefer_real_binary(on_path: str | None, discovered: Path | None) -> str | None:
    """Prefer a PATH hit, except a script shim (cannot run in an AppContainer) loses to a real .exe."""
    if on_path and not (_is_shim(on_path) and discovered is not None):
        return on_path
    return str(discovered) if discovered is not None else on_path


def codex_search_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    """Directories whose versioned `<hash>\\codex.exe` children may hold the desktop-bundled Codex CLI."""
    local = _environ(env).get("LOCALAPPDATA")
    return [Path(local) / "OpenAI" / "Codex" / "bin"] if local else []


def claude_search_dirs(env: Mapping[str, str] | None = None) -> list[Path]:
    """Default native-installer location of `claude.exe` (`%USERPROFILE%\\.local\\bin`)."""
    profile = _environ(env).get("USERPROFILE") or _environ(env).get("HOME")
    return [Path(profile) / ".local" / "bin"] if profile else []


def find_codex_executable(
    env: Mapping[str, str] | None = None,
    *,
    roots: Iterable[Path] | None = None,
) -> str | None:
    """Locate Codex without hardcoding a version hash: PATH, else newest valid `bin\\<hash>\\codex.exe`."""
    candidates: list[Path] = []
    for root in (codex_search_roots(env) if roots is None else roots):
        candidates.append(Path(root) / "codex.exe")
        try:
            candidates.extend(Path(root).glob("*/codex.exe"))
        except OSError:
            continue
    return _prefer_real_binary(shutil.which("codex"), _newest_valid_file(candidates))


def find_claude_executable(
    env: Mapping[str, str] | None = None,
    *,
    dirs: Iterable[Path] | None = None,
) -> str | None:
    """Locate Claude Code: PATH, else `%USERPROFILE%\\.local\\bin\\claude.exe`."""
    candidates = [Path(d) / "claude.exe" for d in (claude_search_dirs(env) if dirs is None else dirs)]
    return _prefer_real_binary(shutil.which("claude"), _newest_valid_file(candidates))


def _claude_status_env(profile_dir: Path) -> dict[str, str]:
    """Environment for a host-side, read-only `claude auth status` against the ISOLATED profile only."""
    from .isolation import build_worker_env

    env = build_worker_env(dict(os.environ), allow_paid_api_env=False)
    env["CLAUDE_CONFIG_DIR"] = str(profile_dir)
    return env


def discover(provider: str, local_tools: Path | None = None, *, profile_root: Path | None = None) -> dict:
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError("unknown provider")
    env: dict[str, str] | None = None
    if provider == "codex":
        executable = find_codex_executable()
        auth_args = ["login", "status"]
    elif provider == "claude":
        executable = find_claude_executable()
        auth_args = ["auth", "status"]
        env = _claude_status_env((profile_root or default_profile_root()) / "claude")
    else:
        candidate = (local_tools / "agy.exe") if local_tools is not None else None
        executable = str(candidate) if candidate is not None and candidate.is_file() else shutil.which("agy")
        auth_args = ["login", "--status"]
    result = {"id": provider, "installed": bool(executable), "authentication": "unknown",
              "quota": "unknown", "billing": "unknown", "version": "unknown"}
    if not executable:
        return result
    try:
        version = subprocess.run([executable, "--version"], capture_output=True, text=True,
                                 timeout=10, stdin=subprocess.DEVNULL, check=False, env=env)
        if version.returncode == 0:
            # Limit output: never surface arbitrary provider CLI output as a version.
            match = re.search(r"\b\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?\b", version.stdout)
            if match:
                result["version"] = match.group(0)
        auth = subprocess.run([executable, *auth_args], capture_output=True, text=True,
                              timeout=10, stdin=subprocess.DEVNULL, check=False, env=env)
        if provider == "claude":
            result["authentication"], _ = classify_claude_auth(auth.returncode, auth.stdout)
        else:
            output = (auth.stdout + "\n" + auth.stderr).casefold()
            if "not logged in" in output or "not signed in" in output:
                result["authentication"] = "signed_out"
            elif auth.returncode == 0 and ("logged in" in output or "signed in" in output):
                result["authentication"] = "signed_in"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return result
