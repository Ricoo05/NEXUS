"""Operator-owned local configuration. Never stores provider credentials."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from typing import Mapping

from .execution_mode import ProviderExecutionMode


@dataclass(frozen=True)
class NexusConfig:
    workspace_roots: tuple[str, ...] | None
    tools_dir: Path | None
    python_executable: Path
    executables: Mapping[str, Path]
    execution_mode: ProviderExecutionMode


def load_config(env: Mapping[str, str] | None = None) -> NexusConfig:
    environ = os.environ if env is None else env
    settings = Path(environ.get("NEXUS_CONFIG") or Path.home() / ".nexus" / "config.json").expanduser().resolve()
    try:
        data = json.loads(settings.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("NEXUS config must be a JSON object")

    def path_setting(value: object, *, relative_to: Path) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("NEXUS path settings must be nonempty strings")
        candidate = Path(value).expanduser()
        return (relative_to / candidate).resolve()

    def get_path(name: str, key: str, default: str | None = None) -> Path | None:
        if name in environ:
            return path_setting(environ[name], relative_to=Path.cwd())
        value = data.get(key, default)
        return path_setting(value, relative_to=settings.parent) if value is not None else None

    roots = data.get("workspace_roots")
    if roots is not None and (
        not isinstance(roots, list) or any(not isinstance(value, str) or not value.strip() for value in roots)
    ):
        raise ValueError("workspace_roots must be a JSON array of paths")
    if roots is not None:
        values = []
        for entry in roots:
            prefix, separator, value = entry.partition("=")
            if separator and prefix.lower() in {"codex", "antigravity", "claude", "local"}:
                values.append(f"{prefix}={path_setting(value, relative_to=settings.parent)}")
            else:
                values.append(str(path_setting(entry, relative_to=settings.parent)))
        roots = tuple(values)

    configured = data.get("executables", {})
    if not isinstance(configured, dict):
        raise ValueError("executables must be a JSON object")
    executables = {}
    for provider in ("codex", "claude", "antigravity"):
        override = environ.get(f"NEXUS_{provider.upper()}_EXE")
        if override is not None:
            executables[provider] = path_setting(override, relative_to=Path.cwd())
        elif provider in configured:
            executables[provider] = path_setting(configured[provider], relative_to=settings.parent)
    return NexusConfig(
        workspace_roots=roots,
        tools_dir=get_path("NEXUS_TOOLS_DIR", "tools_dir"),
        python_executable=get_path("NEXUS_PYTHON", "python_executable") or Path(sys.executable),
        executables=executables,
        execution_mode=ProviderExecutionMode(environ.get("NEXUS_EXECUTION_MODE", data.get("execution_mode", "local_cli"))),
    )
