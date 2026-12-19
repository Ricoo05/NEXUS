"""Standardized provider adapters for Codex CLI, Antigravity CLI, and CI simulation."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Protocol

from .isolation import build_worker_env
from .providers import discover
from .redaction import redact_text


@dataclass(frozen=True)
class UsageObservation:
    provider: str
    quota: str = "unknown"
    billing: str = "unknown"
    observed_tokens: int | None = None
    source: str = "unavailable"


@dataclass(frozen=True)
class AdapterResult:
    provider: str
    status: str  # completed | failed | cancelled | blocked
    error_class: str | None = None
    summary: str = ""
    artifacts: tuple[str, ...] = ()
    session_id: str | None = None
    duration_ms: int = 0
    usage: UsageObservation = field(default_factory=lambda: UsageObservation(provider="unknown"))
    simulated: bool = False


class ProviderAdapter(Protocol):
    provider_id: str
    simulated: bool

    def health(self) -> dict[str, Any]: ...
    def build_command(self, prompt: str, worktree: Path, *, session_id: str | None = None, timeout_seconds: int = 300) -> list[str]: ...
    def collect_usage(self) -> UsageObservation: ...
    def classify_error(self, returncode: int, output: str) -> str: ...


def classify_cli_error(returncode: int, output: str) -> str:
    text = (output or "").casefold()
    if returncode == 124 or "timed out" in text or "timeout" in text:
        return "timeout"
    if "quota" in text or "insufficient_quota" in text or "exceeded your current quota" in text:
        return "quota_exhausted"
    if "rate limit" in text or "too many requests" in text or "429" in text:
        return "rate_limited"
    if "not logged in" in text or "not signed in" in text or "unauthorized" in text or "auth" in text and "required" in text:
        return "auth_required"
    if "permission denied" in text or "access is denied" in text or "sandbox" in text and "denied" in text:
        return "permission_blocked"
    if "connection refused" in text or "connection reset" in text or "network" in text or "getaddrinfo" in text or "dns" in text:
        return "network_error"
    return "runtime_error"


class CodexAdapter:
    """Official OpenAI Codex CLI adapter (zero credential extraction, paid API env stripped)."""

    provider_id = "codex"
    simulated = False

    def __init__(self, executable: str | None = None):
        self.executable = executable or shutil.which("codex")

    def health(self) -> dict[str, Any]:
        return discover("codex")

    def login_command(self) -> list[str]:
        """Official interactive device-code auth flow for isolated environments."""
        exe = self.executable or "codex"
        return [exe, "login", "--device-auth"]

    def build_command(
        self,
        prompt: str,
        worktree: Path,
        *,
        session_id: str | None = None,
        timeout_seconds: int = 300,
    ) -> list[str]:
        if not self.executable:
            raise FileNotFoundError("codex CLI not installed")
        base = [self.executable, "exec"]
        if session_id:
            base.extend(["resume", session_id])
        base.extend(["-C", str(worktree), "--sandbox", "workspace-write", "--json", prompt])
        return base

    def worker_env(self, worker_home: Path | None = None, *, allow_paid_api_env: bool = False) -> dict[str, str]:
        return build_worker_env(worker_home=worker_home, allow_paid_api_env=allow_paid_api_env)

    def collect_usage(self) -> UsageObservation:
        # Codex CLI does not expose a guaranteed programmatic remaining-quota percentage.
        return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="not_exposed")

    def classify_error(self, returncode: int, output: str) -> str:
        return classify_cli_error(returncode, output)


class AntigravityAdapter:
    """Official Google Antigravity CLI (`agy.exe`) adapter."""

    provider_id = "antigravity"
    simulated = False

    def __init__(self, local_tools: Path | None = None, executable: str | None = None):
        self.local_tools = local_tools
        if executable:
            self.executable = executable
        else:
            candidate = (local_tools / "agy.exe") if local_tools is not None else None
            self.executable = str(candidate) if candidate is not None and candidate.is_file() else shutil.which("agy")

    def health(self) -> dict[str, Any]:
        return discover("antigravity", local_tools=self.local_tools)

    def login_command(self) -> list[str]:
        """Official interactive no-browser auth flow for isolated environments."""
        exe = self.executable or "agy.exe"
        return [exe, "login", "--no-browser"]

    def build_command(
        self,
        prompt: str,
        worktree: Path,
        *,
        session_id: str | None = None,
        timeout_seconds: int = 300,
    ) -> list[str]:
        if not self.executable:
            raise FileNotFoundError("agy CLI not installed")
        cmd = [
            self.executable,
            "--no-server",
            "--sandbox",
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{int(max(timeout_seconds, 1))}s",
        ]
        if session_id:
            cmd.extend(["--conversation", session_id])
        cmd.extend(["-p", prompt])
        return cmd

    def worker_env(self, worker_home: Path | None = None, *, allow_paid_api_env: bool = False) -> dict[str, str]:
        return build_worker_env(worker_home=worker_home, allow_paid_api_env=allow_paid_api_env)

    def collect_usage(self) -> UsageObservation:
        """Query `agy.exe usage --json` safely; leave unverified metrics as 'unknown'."""
        if not self.executable:
            return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="not_installed")
        try:
            proc = subprocess.run(
                [self.executable, "usage", "--json"],
                stdin=subprocess.DEVNULL,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="cli_error")
            payload = json.loads(proc.stdout)
            if not isinstance(payload, dict):
                return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="unrecognized")
            # Never fabricate percentages or equate tokens with credits.
            raw_quota = payload.get("quota_status")
            quota = redact_text(str(raw_quota)) if isinstance(raw_quota, str) and raw_quota else "unknown"
            return UsageObservation(provider=self.provider_id, quota=quota, billing="unknown", source="agy_usage_json")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="unavailable")

    def classify_error(self, returncode: int, output: str) -> str:
        return classify_cli_error(returncode, output)


class SimulatedAdapter:
    """Explicitly labeled simulated adapter for reproducible CI tests (never claims isolation)."""

    simulated = True

    def __init__(self, provider_id: str, *, mode: str = "success", summary: str = "simulated completion"):
        self.provider_id = provider_id
        self.mode = mode
        self.summary = summary
        self.calls: list[str] = []

    def health(self) -> dict[str, Any]:
        state = {
            "success": "available",
            "quota_exhausted": "quota_exhausted",
            "rate_limited": "rate_limited",
            "auth_required": "auth_required",
        }.get(self.mode, "offline")
        return {
            "id": self.provider_id,
            "installed": True,
            "authentication": "simulated",
            "version": "simulated",
            "quota": "unknown",
            "billing": "unknown",
            "state": state,
            "simulated": True,
        }

    def build_command(self, prompt: str, worktree: Path, *, session_id: str | None = None, timeout_seconds: int = 300) -> list[str]:
        return ["simulated", self.provider_id]

    def execute_simulated(self, task_id: str, prompt: str) -> AdapterResult:
        self.calls.append(task_id)
        if self.mode == "success":
            return AdapterResult(
                provider=self.provider_id,
                status="completed",
                summary=self.summary,
                duration_ms=10,
                usage=UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="simulated"),
                simulated=True,
            )
        return AdapterResult(
            provider=self.provider_id,
            status="failed",
            error_class=self.mode,
            summary=f"simulated {self.mode}",
            duration_ms=5,
            usage=UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="simulated"),
            simulated=True,
        )

    def collect_usage(self) -> UsageObservation:
        return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="simulated")

    def classify_error(self, returncode: int, output: str) -> str:
        return self.mode
