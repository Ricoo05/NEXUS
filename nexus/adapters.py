"""Standardized provider adapters for Claude Code, Codex CLI, Antigravity CLI, and CI simulation."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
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


_ERROR_EVENT_TYPES = frozenset({"error", "fatal", "turn.failed", "turn_failed", "stream_error", "api_error"})
_DIAGNOSTIC_LIMIT = 4000


def _event_message(obj: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for key in ("error", "message", "result", "detail", "reason"):
        value = obj.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, Mapping):
            parts.extend(str(value[k]) for k in ("message", "type", "code", "status") if isinstance(value.get(k), (str, int)))
    for key in ("error_status", "status"):
        if isinstance(obj.get(key), int) and obj[key] >= 400:
            parts.append(f"http status {obj[key]}")
    return " ".join(parts)


def diagnostic_text(lines: Any) -> str:
    """What the provider CLI itself reported as a failure, and nothing else.

    Kept: plain (non-JSON) lines, which are stderr and CLI diagnostics, and structured error events (`type: error`,
    `turn.failed`, `is_error: true`, API-retry events carrying an error). Dropped: every assistant, delta and result event that
    is not an error, so a model that writes "HTTP 429 means rate limited" or "check the network" can never trigger a failover.
    """
    if isinstance(lines, str):
        lines = lines.splitlines()
    kept: list[str] = []
    for raw in lines:
        line = (raw or "").strip()
        if not line:
            continue
        if not line.startswith("{"):
            kept.append(line)
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            kept.append(line)
            continue
        if not isinstance(obj, dict):
            continue
        inner = obj.get("msg") if isinstance(obj.get("msg"), dict) else obj
        etype = str(inner.get("type", obj.get("type", ""))).casefold()
        is_error = obj.get("is_error") is True or inner.get("is_error") is True
        if is_error or etype in _ERROR_EVENT_TYPES or "error" in inner or "error" in obj or str(obj.get("subtype", "")).casefold().startswith("error"):
            message = _event_message(inner) or _event_message(obj)
            if message:
                kept.append(message)
    return "\n".join(kept)[-_DIAGNOSTIC_LIMIT:]


_RE_TIMEOUT = re.compile(r"\b(?:timed out|timeout expired|deadline exceeded|etimedout|request timeout|operation timed out)\b")
_RE_QUOTA = re.compile(
    r"insufficient_quota|exceeded your (?:current )?quota|quota (?:exceeded|exhausted|reached)|(?:usage|spend(?:ing)?) limit (?:reached|exceeded)"
    r"|hit your (?:usage )?limit|(?:limit|quota) will reset|exhausted your capacity|credit balance is too low|out of credits|billing hard limit|resource_exhausted"
)
_RE_QUOTA_SHORT_WINDOW = re.compile(r"per (?:minute|second)|retry (?:in|after)|try again in")
_RE_RATE = re.compile(r"rate[ _-]?limit(?:ed)?|too many requests|rate_limit_error|overloaded_error|\boverloaded\b|(?:status|http|code|error)\W{0,4}429\b|\b429\W{1,3}too many")
_RE_AUTH = re.compile(
    r"not logged in|not signed in|please (?:log|sign) ?in|run /login|claude auth login|codex login|agy(?:\.exe)? login|invalid api key"
    r"|oauth token (?:has )?expired|authentication[_ ]error|\bunauthorized\b|invalid_grant|\b(?:auth(?:entication|orization)?|login|sign[- ]?in|credentials?)\s+(?:is\s+|are\s+|was\s+)?required\b"
    r"|(?:status|http|code)\W{0,4}401\b"
)
_RE_PERMISSION = re.compile(r"permission denied|access is denied|\beacces\b|operation not permitted|sandbox[^.\n]{0,40}denied|denied by (?:the )?sandbox")
_RE_NETWORK = re.compile(
    r"connection (?:refused|reset|aborted)|\beconn(?:refused|reset|aborted)\b|\benotfound\b|getaddrinfo|dns (?:lookup|resolution|error)"
    r"|network (?:is )?unreachable|network error|name resolution|tls handshake|ssl: "
)


def classify_cli_error(returncode: int, output: str) -> str:
    """Classify a failed run from provider diagnostics (see `diagnostic_text`), never from model prose.

    Pass `diagnostic_text(raw_lines)`. Unknown text stays `runtime_error`; a per-minute quota message is a rate limit.
    """
    text = (output or "").casefold()
    if returncode == 124 or _RE_TIMEOUT.search(text):
        return "timeout"
    if _RE_QUOTA.search(text):
        return "rate_limited" if _RE_QUOTA_SHORT_WINDOW.search(text) and "will reset" not in text and "exhausted your capacity" not in text else "quota_exhausted"
    if _RE_RATE.search(text):
        return "rate_limited"
    if _RE_AUTH.search(text):
        return "auth_required"
    if _RE_PERMISSION.search(text):
        return "permission_blocked"
    if _RE_NETWORK.search(text):
        return "network_error"
    return "runtime_error"


# Fixed, content-free lines that a launcher may forward instead of provider text (they classify back to the same class).
CANONICAL_MARKERS = {
    "quota_exhausted": "quota exceeded",
    "rate_limited": "rate limit",
    "auth_required": "not logged in",
    "timeout": "timed out",
    "network_error": "connection refused",
    "permission_blocked": "permission denied",
}


def diagnostic_marker(provider: str, lines: Any) -> str | None:
    """Classify provider diagnostics and return a canonical marker line, or None when there is nothing to report.

    Lets a launcher keep error payloads, tool output and reasoning out of messages while still telling the orchestrator *why*
    a run failed (quota, rate limit, sign-in), which drives failover and the provider cooldown.
    """
    text = diagnostic_text(lines)
    if not text:
        return None
    error = (classify_claude_error if provider == "claude" else classify_cli_error)(1, text)
    return CANONICAL_MARKERS.get(error)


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


_CLAUDE_QUOTA = re.compile(r"usage limit reached|hit your (?:usage )?limit|limit will reset|credit balance is too low|exceeded your current quota|insufficient_quota|claude ai usage limit")
_CLAUDE_AUTH = re.compile(r"not logged in|please run /login|run claude auth login|invalid api key|oauth token has expired|authentication_error|\bunauthorized\b")


def classify_claude_error(returncode: int, output: str) -> str:
    """Map real Claude Code failures to NEXUS error classes; unknown text stays `runtime_error`."""
    text = (output or "").casefold()
    if returncode == 124 or _RE_TIMEOUT.search(text):
        return "timeout"
    if _CLAUDE_QUOTA.search(text):
        return "quota_exhausted"
    if "rate_limit_error" in text or _RE_RATE.search(text):
        return "rate_limited"
    if _CLAUDE_AUTH.search(text):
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
