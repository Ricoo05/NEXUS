"""Secret redaction helpers for events, logs, memory, and API responses."""
from __future__ import annotations

import re

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(
        r"(?i)\b(OPENAI_API_KEY|GEMINI_API_KEY|GOOGLE_API_KEY|ANTHROPIC_API_KEY|CODEX_ACCESS_TOKEN|access_token|refresh_token|api_key|password|secret)\s*([=:])\s*['\"]?[^\s'\",;]{6,}['\"]?"
    ),
)


def redact_text(value: str) -> str:
    """Redact common API keys, OAuth tokens, and credential assignments."""
    if not value:
        return ""
    out = value
    out = _SECRET_PATTERNS[0].sub("[REDACTED_OPENAI_KEY]", out)
    out = _SECRET_PATTERNS[1].sub("[REDACTED_GOOGLE_KEY]", out)
    out = _SECRET_PATTERNS[2].sub("[REDACTED_GITHUB_TOKEN]", out)
    out = _SECRET_PATTERNS[3].sub(r"\1 [REDACTED_TOKEN]", out)
    out = _SECRET_PATTERNS[4].sub(r"\1\2[REDACTED]", out)
    return out
