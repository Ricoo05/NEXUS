"""Standardized provider adapters for Claude Code, Codex CLI, Antigravity CLI, and CI simulation."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Mapping, Protocol

from .execution_mode import ProviderExecutionMode
from .isolation import build_worker_env
from .model_catalog import build_model_args
from .providers import discover, find_claude_executable, find_codex_executable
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
    def build_command(
        self,
        prompt: str,
        worktree: Path,
        *,
        session_id: str | None = None,
        timeout_seconds: int = 300,
        model: str | None = None,
        effort: str | None = None,
        flag_support: Mapping[str, bool] | None = None,
        stream_partial: bool = False,
        access_mode: str = "read",
    ) -> list[str]: ...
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
    mode = ProviderExecutionMode.LOCAL_CLI
    simulated = False
    last_flag_warnings: list[str] = []

    def __init__(self, executable: str | None = None):
        self.executable = executable or find_codex_executable()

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
        model: str | None = None,
        effort: str | None = None,
        flag_support: Mapping[str, bool] | None = None,
        stream_partial: bool = False,
        access_mode: str = "read",
    ) -> list[str]:
        if not self.executable:
            raise FileNotFoundError("codex CLI not installed")
        sandbox = "workspace-write" if access_mode == "write" else "read-only"
        base = [self.executable, "exec"]
        if session_id:
            base.extend(["resume", session_id])
        base.extend(["-C", str(worktree), "--sandbox", sandbox, "--skip-git-repo-check", "--json"])
        extra, self.last_flag_warnings = build_model_args("codex", model, effort, supported=flag_support)
        base.extend(extra)
        base.append(prompt)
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
    mode = ProviderExecutionMode.LOCAL_CLI
    simulated = False
    last_flag_warnings: list[str] = []

    def __init__(self, local_tools: Path | None = None, executable: str | None = None):
        self.local_tools = local_tools
        if executable:
            self.executable = executable
        else:
            from .auth_setup import _tool_directories
            found = None
            for directory in _tool_directories(local_tools):
                candidate = directory / "agy.exe"
                if candidate.is_file():
                    found = str(candidate)
                    break
            self.executable = found or shutil.which("agy")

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
        model: str | None = None,
        effort: str | None = None,
        flag_support: Mapping[str, bool] | None = None,
        stream_partial: bool = False,
        access_mode: str = "read",
    ) -> list[str]:
        if not self.executable:
            raise FileNotFoundError("agy CLI not installed")
        agy_mode = "accept-edits" if access_mode == "write" else "plan"
        cmd = [
            self.executable,
            "--no-server",
            "--sandbox",
            "--mode",
            agy_mode,
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{int(max(timeout_seconds, 1))}s",
        ]
        if str(worktree) not in {"", "."} and worktree.is_dir():
            cmd.extend(["--add-dir", str(worktree)])
        if session_id:
            cmd.extend(["--conversation", session_id])
        extra, self.last_flag_warnings = build_model_args("antigravity", model, effort, supported=flag_support)
        cmd.extend(extra)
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


_CLAUDE_QUOTA_MARKERS = (
    "usage limit reached",
    "hit your limit",
    "limit reached",
    "limit will reset",
    "credit balance is too low",
    "exceeded your current quota",
    "insufficient_quota",
    "quota",
)
_CLAUDE_AUTH_MARKERS = (
    "not logged in",
    "please run /login",
    "run claude auth login",
    "invalid api key",
    "oauth token has expired",
    "authentication_error",
    "unauthorized",
)


def classify_claude_error(returncode: int, output: str) -> str:
    """Map real Claude Code failures to NEXUS error classes; unknown text stays `runtime_error`."""
    text = (output or "").casefold()
    if returncode == 124 or "timed out" in text:
        return "timeout"
    if any(marker in text for marker in _CLAUDE_QUOTA_MARKERS):
        return "quota_exhausted"
    if "rate_limit_error" in text or "rate limit" in text or "too many requests" in text or "overloaded" in text:
        return "rate_limited"
    if any(marker in text for marker in _CLAUDE_AUTH_MARKERS):
        return "auth_required"
    return classify_cli_error(returncode, output)


class ClaudeAdapter:
    """Official Claude Code CLI adapter: subscription login only, paid API env stripped.

    Billing and quota stay `unknown`: Claude Code exposes no verified programmatic remaining-quota
    figure, so failover relies on real rate-limit / quota-exhaustion errors, never on invented numbers.
    """

    provider_id = "claude"
    mode = ProviderExecutionMode.LOCAL_CLI
    simulated = False
    last_flag_warnings: list[str] = []

    def __init__(self, executable: str | None = None, profile_root: Path | None = None):
        self.executable = executable or find_claude_executable()
        self.profile_root = profile_root

    def health(self) -> dict[str, Any]:
        return discover("claude", profile_root=self.profile_root)

    def login_command(self) -> list[str]:
        """Official interactive subscription sign-in (never `--console`, which bills an API account)."""
        exe = self.executable or "claude"
        return [exe, "auth", "login"]

    def build_command(
        self,
        prompt: str,
        worktree: Path,
        *,
        session_id: str | None = None,
        timeout_seconds: int = 300,
        model: str | None = None,
        effort: str | None = None,
        flag_support: Mapping[str, bool] | None = None,
        stream_partial: bool = False,
        access_mode: str = "read",
    ) -> list[str]:
        if not self.executable:
            raise FileNotFoundError("claude CLI not installed")
        if access_mode == "write":
            perm_mode = "acceptEdits"
            allowed_tools = ["Read", "Glob", "Grep", "Edit", "Write", "PowerShell"]
        else:
            perm_mode = "dontAsk"
            allowed_tools = ["Read", "Glob", "Grep", "PowerShell"]
        # MSYS2 bash.exe crashes inside Windows AppContainer (NtCreateDirectoryObject 0xC0000022);
        # PowerShell works cleanly while the OS AppContainer ACL enforces read-only vs write scope.
        cmd = [
            self.executable,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            perm_mode,
            "--permission-prompts",
            "none",
            "--disallowedTools",
            "Bash",
            "--allowedTools",
            *allowed_tools,
            "--max-turns",
            "40",
        ]
        if str(worktree) not in {"", "."} and worktree.is_dir():
            cmd.extend(["--add-dir", str(worktree)])
        if session_id:
            cmd.extend(["--resume", session_id])
        extra, self.last_flag_warnings = build_model_args("claude", model, effort, supported=flag_support, stream_partial=stream_partial)
        cmd.extend(extra)
        cmd.append(prompt)
        return cmd

    def worker_env(self, worker_home: Path | None = None, *, allow_paid_api_env: bool = False) -> dict[str, str]:
        return build_worker_env(worker_home=worker_home, allow_paid_api_env=allow_paid_api_env)

    def collect_usage(self) -> UsageObservation:
        # No verified programmatic quota/billing telemetry: report unknown rather than guessing.
        return UsageObservation(provider=self.provider_id, quota="unknown", billing="unknown", source="not_exposed")

    def classify_error(self, returncode: int, output: str) -> str:
        return classify_claude_error(returncode, output)


class SimulatedAdapter:
    """Explicitly labeled simulated adapter for reproducible CI tests (never claims isolation)."""

    simulated = True

    def __init__(self, provider_id: str, *, mode: str = "success", summary: str = "simulated completion"):
        self.provider_id = provider_id
        self.mode = mode
        self.summary = summary
        self.calls: list[str] = []
        self.prompts: list[str] = []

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

    def build_command(self, prompt: str, worktree: Path, *, session_id: str | None = None, timeout_seconds: int = 300, **_model_options: Any) -> list[str]:
        return ["simulated", self.provider_id]

    def execute_simulated(self, task_id: str, prompt: str) -> AdapterResult:
        self.calls.append(task_id)
        self.prompts.append(prompt)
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
