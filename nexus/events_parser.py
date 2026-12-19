"""Normalized streaming event parsers for Claude Code (-p --output-format stream-json), Codex CLI (--json)
and Antigravity CLI (--output-format stream-json).

Handles malformed lines safely, redacts secrets, extracts session continuation IDs and
observable error/quota classifications, and NEVER fabricates hidden chain-of-thought
reasoning or token-to-subscription-credit conversions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from typing import Any

from .adapters import classify_claude_error, classify_cli_error
from .redaction import redact_text


@dataclass(frozen=True)
class ParsedEvent:
    provider: str
    event_type: str  # message | tool_call | session | error | usage | completion | raw
    severity: str = "info"
    message: str = ""
    session_id: str | None = None
    error_class: str | None = None
    reset_at: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _extract_reset_at(payload: dict[str, Any]) -> str | None:
    for key in ("reset_at", "resets_at", "retry_after_iso"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return redact_text(val.strip())[:64]
    return None


def parse_codex_jsonl_line(line: str) -> ParsedEvent | None:
    """Parse a single JSONL line emitted by `codex exec --json`."""
    raw = line.strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ParsedEvent(
            provider="codex",
            event_type="raw",
            severity="info",
            message=redact_text(raw)[:500],
        )
    if not isinstance(payload, dict):
        return ParsedEvent(provider="codex", event_type="raw", message=redact_text(str(payload))[:500])

    etype = str(payload.get("type") or payload.get("event") or "raw")
    session_id = payload.get("thread_id") or payload.get("session_id")
    session_str = str(session_id) if isinstance(session_id, str) and session_id else None

    if etype in {"error", "turn.failed", "failed"}:
        msg = redact_text(str(payload.get("message") or payload.get("error") or raw))[:500]
        return ParsedEvent(
            provider="codex",
            event_type="error",
            severity="error",
            message=msg,
            session_id=session_str,
            error_class=classify_cli_error(1, msg),
            reset_at=_extract_reset_at(payload),
        )
    if etype in {"thread.started", "session.started"}:
        return ParsedEvent(
            provider="codex",
            event_type="session",
            message=f"Codex session started ({session_str or 'unknown'})",
            session_id=session_str,
        )
    if etype in {"turn.completed", "completed"}:
        return ParsedEvent(
            provider="codex",
            event_type="completion",
            message="Codex turn completed",
            session_id=session_str,
            metadata={"quota": "unknown", "billing": "unknown"},
        )
    if etype in {"item.started", "item.completed"} and isinstance(payload.get("item"), dict):
        item = payload["item"]
        item_type = str(item.get("type") or "item")
        # Never surface hidden reasoning payloads if a future format ever included one.
        if item_type == "reasoning":
            return None
        summary = redact_text(str(item.get("command") or item.get("text") or item_type))[:300]
        return ParsedEvent(
            provider="codex",
            event_type="tool_call" if item_type in {"command_execution", "tool_call", "mcp_tool_call"} else "message",
            message=f"{item_type}: {summary}",
            session_id=session_str,
        )
    return ParsedEvent(
        provider="codex",
        event_type="message",
        message=redact_text(str(payload.get("message") or etype))[:300],
        session_id=session_str,
    )


def parse_antigravity_stream_line(line: str) -> ParsedEvent | None:
    """Parse a single NDJSON line emitted by `agy.exe --output-format stream-json`."""
    raw = line.strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ParsedEvent(
            provider="antigravity",
            event_type="raw",
            severity="info",
            message=redact_text(raw)[:500],
        )
    if not isinstance(payload, dict):
        return ParsedEvent(provider="antigravity", event_type="raw", message=redact_text(str(payload))[:500])

    etype = str(payload.get("type") or payload.get("event") or "raw")
    conv_id = payload.get("conversation_id") or payload.get("session_id")
    session_str = str(conv_id) if isinstance(conv_id, str) and conv_id else None

    if etype in {"error", "failed"}:
        msg = redact_text(str(payload.get("error") or payload.get("message") or raw))[:500]
        return ParsedEvent(
            provider="antigravity",
            event_type="error",
            severity="error",
            message=msg,
            session_id=session_str,
            error_class=classify_cli_error(1, msg),
            reset_at=_extract_reset_at(payload),
        )
    # Never surface private thinking/reasoning deltas.
    if etype in {"thought", "thinking", "reasoning"}:
        return None
    if etype in {"result", "done", "completed"}:
        status = str(payload.get("status") or "completed")
        if status.casefold() in {"error", "failed"}:
            msg = redact_text(str(payload.get("error") or payload.get("message") or "execution failed"))[:500]
            return ParsedEvent(
                provider="antigravity",
                event_type="error",
                severity="error",
                message=msg,
                session_id=session_str,
                error_class=classify_cli_error(1, msg),
                reset_at=_extract_reset_at(payload),
            )
        return ParsedEvent(
            provider="antigravity",
            event_type="completion",
            message=f"Antigravity turn {status}",
            session_id=session_str,
            metadata={"quota": "unknown", "billing": "unknown"},
        )
    if etype in {"tool_call", "tool_result"}:
        tool_name = redact_text(str(payload.get("name") or payload.get("tool") or "tool"))[:100]
        return ParsedEvent(
            provider="antigravity",
            event_type="tool_call",
            message=f"{etype}: {tool_name}",
            session_id=session_str,
        )
    return ParsedEvent(
        provider="antigravity",
        event_type="message",
        message=redact_text(str(payload.get("text") or payload.get("message") or etype))[:300],
        session_id=session_str,
    )


def _epoch_to_iso(value: Any) -> str | None:
    """Convert a plausible epoch-seconds reset time reported by the CLI to ISO-8601 (no guessing)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 1_000_000_000 <= float(value) <= 100_000_000_000:
        return None
    return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_claude_stream_line(line: str) -> ParsedEvent | None:
    """Parse a single NDJSON line emitted by `claude -p --output-format stream-json`.

    Private thinking blocks and tool-result echoes are dropped; cost/usage figures reported by the CLI
    are NOT converted into quota or billing claims (both stay `unknown`).
    """
    raw = line.strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ParsedEvent(provider="claude", event_type="raw", message=redact_text(raw)[:500])
    if not isinstance(payload, dict):
        return ParsedEvent(provider="claude", event_type="raw", message=redact_text(str(payload))[:500])

    etype = str(payload.get("type") or "raw")
    sid = payload.get("session_id")
    session_str = str(sid) if isinstance(sid, str) and sid else None

    if etype == "system":
        if payload.get("subtype") == "init":
            return ParsedEvent(
                provider="claude",
                event_type="session",
                message=f"Claude session started ({session_str or 'unknown'})",
                session_id=session_str,
            )
        return None
    if etype == "rate_limit_event":
        info = payload.get("rate_limit_info")
        info = info if isinstance(info, dict) else {}
        if str(info.get("status", "")).casefold() in {"rejected", "blocked", "exceeded", "limit_reached"}:
            reset = _epoch_to_iso(info.get("resetsAt")) or _extract_reset_at(info)
            return ParsedEvent(
                provider="claude",
                event_type="error",
                severity="error",
                message="Claude rate limit reached",
                session_id=session_str,
                error_class="rate_limited",
                reset_at=reset,
            )
        return None
    if etype == "assistant":
        message = payload.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        if isinstance(blocks, list):
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    name = redact_text(str(block.get("name") or "tool"))[:100]
                    return ParsedEvent(
                        provider="claude", event_type="tool_call", message=f"tool_use: {name}", session_id=session_str
                    )
            texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            text = " ".join(t for t in texts if isinstance(t, str) and t).strip()
            if text:
                return ParsedEvent(provider="claude", event_type="message", message=redact_text(text)[:300], session_id=session_str)
        return None  # thinking / empty blocks are never surfaced
    if etype == "result":
        subtype = str(payload.get("subtype") or "")
        failed = bool(payload.get("is_error")) or subtype.startswith("error")
        if failed:
            msg = redact_text(str(payload.get("result") or payload.get("error") or subtype or "execution failed"))[:500]
            return ParsedEvent(
                provider="claude",
                event_type="error",
                severity="error",
                message=msg,
                session_id=session_str,
                error_class=classify_claude_error(1, f"{subtype} {msg}"),
                reset_at=_extract_reset_at(payload),
            )
        return ParsedEvent(
            provider="claude",
            event_type="completion",
            message="Claude turn completed",
            session_id=session_str,
            metadata={"quota": "unknown", "billing": "unknown"},
        )
    return None


def parse_provider_stream(provider: str, text: str) -> list[ParsedEvent]:
    parsers = {
        "claude": parse_claude_stream_line,
        "codex": parse_codex_jsonl_line,
        "antigravity": parse_antigravity_stream_line,
    }
    if provider not in parsers:
        raise ValueError(f"unknown provider: {provider}")
    parser = parsers[provider]
    events: list[ParsedEvent] = []
    for line in text.splitlines():
        ev = parser(line)
        if ev is not None:
            events.append(ev)
    return events
