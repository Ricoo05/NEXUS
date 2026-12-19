"""Explicit boundary between isolated subscription CLIs and commercial API adapters."""
from enum import Enum
from pathlib import Path
from typing import Any, Protocol


class ProviderExecutionMode(str, Enum):
    LOCAL_CLI = "local_cli"
    BYOK_API = "byok_api"


class ExecutionAdapter(Protocol):
    provider_id: str
    mode: ProviderExecutionMode

    def health(self) -> dict[str, Any]: ...

    def execute(
        self, prompt: str, worktree: Path, *, session_id: str | None = None, timeout_seconds: int = 300
    ) -> Any: ...


def require_execution_mode(adapter: ExecutionAdapter, requested: ProviderExecutionMode) -> None:
    """Reject an unavailable execution mode without attempting to bill another one."""
    if adapter.mode != requested:
        raise ValueError(f"adapter does not support {requested.value}")
