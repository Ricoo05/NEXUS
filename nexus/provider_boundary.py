"""Local CLI text workers. Never grant the provider a project or host launcher."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import threading

from .adapters import diagnostic_marker
from .auth_setup import _prepare_profile_dir, default_profile_root, probe_isolated_auth
from .council import extract_stream_text
from .execution_mode import ProviderExecutionMode, require_execution_mode
from .isolation import build_worker_env, harden_directory_acl, persistent_appcontainer_profile, run_in_appcontainer
from .redaction import redact_text

_LOCKS = {pid: threading.Lock() for pid in ("claude", "codex", "antigravity")}


def guarded_argv(provider, argv):
    """Rebuild from approved switches. Never forward a workspace, resume ID or tool list."""
    exe, *options, prompt = argv
    if provider not in _LOCKS or not prompt.strip() or "\0" in prompt:
        raise ValueError("invalid text request")
    extras = []
    for flag in (("-m", "-c") if provider == "codex" else ("--model", "--effort")):
        if flag in options:
            value = options[options.index(flag) + 1]
            pattern = r'model_reasoning_effort="[a-z]+"' if flag == "-c" else r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
            if options.count(flag) != 1 or not re.fullmatch(pattern, value):
                raise ValueError("invalid model or effort")
            extras.extend([flag, value])
    prompt = ("Text response only. No tools, commands or workspace access. "
              "Give proposed changes as text. Never claim files were edited.\n\n" + prompt)
    if provider == "claude":
        return [exe, "-p", "--restricted", "--tools", "", "--strict-mcp-config",
                "--disable-slash-commands", "--no-session-persistence", "--output-format",
                "stream-json", "--verbose", "--permission-mode", "dontAsk", "--max-turns", "1",
                *extras], prompt
    if provider == "codex":
        return [exe, "--no-daemon", "exec", "--ignore-user-config", "--ignore-rules",
                "--no-subagents", "--ephemeral", "--sandbox", "read-only",
                "--skip-git-repo-check", "--json", *extras, "-"], prompt
    record = json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
    return [exe, "--no-server", "--sandbox", "--mode", "plan", "--disable-slash-commands",
            "--output-format", "stream-json", "--print-timeout", "90s", *extras,
            "--input-format", "stream-json"], record


def verified_auth(report, provider):
    return (report.get("provider") == provider and report.get("profile_name") == "nexus.auth." + provider
            and report.get("authentication") == "signed_in" and report.get("exit_code") == 0
            and report.get("timed_out") is False and report.get("paid_api_env_stripped") is True
            and report.get("credentials_copied") is False)


def check_profile(provider, home):
    if provider == "antigravity":
        config = home / ".gemini/config/mcp_config.json"
        if config.exists():
            if config.stat().st_size > 4096:
                raise PermissionError("unexpected MCP configuration")
            raw = config.read_text(encoding="utf-8-sig").strip()
            if raw and json.loads(raw) not in ({}, {"mcpServers": {}}):
                raise PermissionError("provider MCP configuration must be empty")


def make_launcher(coordinator):
    def launch(spec, on_line):
        provider = spec.provider
        adapter = coordinator.adapters[provider]
        require_execution_mode(adapter, ProviderExecutionMode.LOCAL_CLI)
        if (not coordinator.dispatch_ready or spec.cwd is not None or not adapter.executable
                or not Path(adapter.executable).is_absolute() or spec.argv[0] != adapter.executable):
            raise PermissionError("unverified worker or workspace")
        argv, prompt = guarded_argv(provider, spec.argv)
        root = coordinator.profile_root or default_profile_root()
        received = False
        markers: list[str] = []

        def output(line):
            nonlocal received
            try:
                marker = diagnostic_marker(provider, [line]) if line.lstrip().startswith("{") else None
                if marker and marker not in markers:
                    markers.append(marker)  # error events never reach a message; only their fixed class marker does, on failure
            except (ValueError, TypeError, RecursionError):
                pass
            try:
                parsed = extract_stream_text(line)
                if not parsed or parsed[1] != "text" or not parsed[2].strip() and parsed[0] != "delta":
                    return
                if json.loads(line).get("is_error"):
                    return
            except (ValueError, AttributeError, TypeError, RecursionError):
                return
            kind, _, text = parsed
            received |= bool(text.strip())
            safe = redact_text(text)
            if kind == "delta":
                event = {"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": safe}}}
            elif kind == "final":
                event = {"type": "result", "result": safe}
            else:
                event = {"type": "agent_message", "text": safe}
            on_line(json.dumps(event))

        with _LOCKS[provider]:
            if spec.cancel_event and spec.cancel_event.is_set():
                return 130
            report = probe_isolated_auth(provider, profile_root=root, executable=adapter.executable)
            if not verified_auth(report, provider):
                raise PermissionError("provider sign-in could not be verified")
            if spec.cancel_event and spec.cancel_event.is_set():  # the probe takes seconds; honour a cancel that arrived meanwhile
                return 130
            with persistent_appcontainer_profile("nexus.auth." + provider) as (name, ac_sid, sid):
                home, foreign = _prepare_profile_dir(provider, root, sid)
                if foreign or sid != report.get("appcontainer_sid"):
                    raise PermissionError("unexpected profile access")
                check_profile(provider, home)
                with tempfile.TemporaryDirectory(prefix="nexus-text-") as tmp:
                    work = Path(tmp)
                    harden_directory_acl(work, sid)
                    result = run_in_appcontainer(
                        argv, work, profile_name=name, ac_sid=ac_sid, sid_str=sid,
                        env=build_worker_env(worker_home=home), allow_paid_api_env=False,
                        allow_internet=True, block_children=True, on_line=output, stdin_text=prompt,
                        timeout_seconds=min(180, max(1, spec.timeout_seconds)), cancel_event=spec.cancel_event,
                    )
            if result.timed_out:
                return 124
            if result.exit_code or not received:
                # Keep provider diagnostics, tool payloads and reasoning out of messages.
                marker = (markers[0] if markers else None) or diagnostic_marker(provider, result.stderr.splitlines())
                if marker:
                    on_line(marker)
                return result.exit_code or 1
            return 0
    return launch
