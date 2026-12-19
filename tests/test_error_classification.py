"""Failover must follow what the provider CLI reported, never words that appear in the model's own answer."""
from __future__ import annotations

import json
import unittest

from nexus.adapters import (
    AntigravityAdapter, ClaudeAdapter, CodexAdapter, classify_claude_error, classify_cli_error, diagnostic_marker, diagnostic_text,
)
from nexus.council import AgentRequest, CliRunner


def j(**kw) -> str:
    return json.dumps(kw)


# Prose a model legitimately writes. Every one of these contains words the old whole-output matcher treated as failures.
PROSE = [
    "HTTP 429 means the server is rate limited; retry with exponential backoff.",
    "Check the network configuration, DNS and the firewall. Authentication is required for the admin route.",
    "Your quota planning should consider that the usage limit reached by tenants will reset monthly.",
    "A timeout of 30 seconds is reasonable. The sandbox denied permission to write; permission denied errors are common.",
    "Unauthorized access returns 401, not 403. Connection refused means nothing is listening.",
]


def assistant_events(text: str) -> list[str]:
    return [
        j(type="stream_event", event={"delta": {"type": "text_delta", "text": text}}),
        j(type="assistant", message={"content": [{"type": "text", "text": text}]}),
        j(type="item.completed", item={"type": "agent_message", "text": text}),
        j(type="result", subtype="success", is_error=False, result=text),
        j(event="user", message={"content": text}),
    ]


class ModelProseNeverFailsOver(unittest.TestCase):
    def test_prose_in_every_event_shape_yields_no_diagnostics(self) -> None:
        for text in PROSE:
            self.assertEqual(diagnostic_text(assistant_events(text)), "", text)
            for provider in ("claude", "codex", "antigravity"):
                self.assertIsNone(diagnostic_marker(provider, assistant_events(text)), text)

    def test_nonzero_exit_with_prose_is_a_plain_runtime_error_not_a_quota(self) -> None:
        for text in PROSE:
            for provider, adapter in (("claude", ClaudeAdapter(executable="claude")), ("codex", CodexAdapter(executable="codex")),
                                      ("antigravity", AntigravityAdapter(executable="agy"))):
                lines = assistant_events(text)
                runner = CliRunner({provider: adapter}, lambda spec, on_line, lines=lines: ([on_line(x) for x in lines], 1)[1])
                out = runner.run(AgentRequest(provider, "m", "high", "p", "x"), lambda t, c: None)
                self.assertEqual((out.status, out.error_code), ("failed", "runtime_error"), (provider, text))

    def test_old_behaviour_would_have_misclassified(self) -> None:
        # Documents the bug being fixed: the raw joined output of such a run contains the trigger words.
        raw = " ".join(assistant_events(PROSE[0])).casefold()
        self.assertIn("429", raw)
        self.assertIn("rate limit", raw)

    def test_incidental_numbers_and_words_in_stderr_are_not_errors(self) -> None:
        for line in ("warning: parser.py:429: deprecated call", "network namespace created", "dns cache warmed", "auth module loaded, 2 required plugins"):
            self.assertEqual(classify_cli_error(1, diagnostic_text([line])), "runtime_error", line)


class RealProviderFailuresAreClassified(unittest.TestCase):
    CASES = [
        # (provider, line, expected)
        ("claude", j(type="result", subtype="success", is_error=True, result="Claude AI usage limit reached|1766000000"), "quota_exhausted"),
        ("claude", j(type="result", is_error=True, result="You've hit your limit · resets 3am"), "quota_exhausted"),
        ("claude", j(type="system", subtype="api_retry", error_status=429, error="rate_limit"), "rate_limited"),
        ("claude", j(type="result", is_error=True, result="API Error: 529 overloaded_error"), "rate_limited"),
        ("claude", j(type="result", is_error=True, result="Invalid API key · Please run /login"), "auth_required"),
        ("claude", "Error: Not logged in", "auth_required"),
        ("codex", j(type="error", message="exceeded retry limit, last status: 429 Too Many Requests"), "rate_limited"),
        ("codex", j(type="turn.failed", error={"message": "You exceeded your current quota, please check your plan and billing details."}), "quota_exhausted"),
        ("codex", j(type="error", message="unexpected status 401 Unauthorized: Missing bearer or basic authentication"), "auth_required"),
        ("codex", "Error: connect ECONNREFUSED 127.0.0.1:443", "network_error"),
        ("antigravity", j(type="error", error={"code": 429, "status": "RESOURCE_EXHAUSTED",
                                                "message": "Quota exceeded for quota metric 'Generate Content API requests per minute'. Please retry in 12s"}), "rate_limited"),
        ("antigravity", j(type="error", error="You have exhausted your capacity on this model. Your quota will reset after 3h."), "quota_exhausted"),
        ("antigravity", "Error: not signed in. Run agy login", "auth_required"),
        ("antigravity", "fatal: Permission denied (publickey).", "permission_blocked"),
        ("codex", "getaddrinfo ENOTFOUND api.openai.com", "network_error"),
        ("codex", "request timed out after 90s", "timeout"),
    ]

    def test_fixtures(self) -> None:
        for provider, line, expected in self.CASES:
            classify = classify_claude_error if provider == "claude" else classify_cli_error
            self.assertEqual(classify(1, diagnostic_text([line])), expected, (provider, line))

    def test_exit_code_124_is_a_timeout_with_no_text(self) -> None:
        self.assertEqual(classify_cli_error(124, ""), "timeout")
        self.assertEqual(classify_claude_error(124, ""), "timeout")

    def test_error_alongside_prose_uses_only_the_error(self) -> None:
        lines = assistant_events("The 429 status code is fine here.") + [j(type="error", message="You exceeded your current quota")]
        self.assertEqual(classify_cli_error(1, diagnostic_text(lines)), "quota_exhausted")

    def test_markers_round_trip_to_the_same_class(self) -> None:
        for provider, line, expected in self.CASES:
            marker = diagnostic_marker(provider, [line])
            self.assertIsNotNone(marker, line)
            classify = classify_claude_error if provider == "claude" else classify_cli_error
            self.assertEqual(classify(1, diagnostic_text([marker])), expected, (provider, line, marker))
            self.assertNotIn("1766000000", marker)  # provider text never leaks through the marker

    def test_runner_maps_real_errors_to_failover_statuses(self) -> None:
        cases = [("claude", j(type="result", is_error=True, result="Claude AI usage limit reached|1766000000"), "quota", "quota_exhausted"),
                 ("codex", j(type="error", message="429 Too Many Requests"), "quota", "rate_limited"),
                 ("antigravity", "Error: not signed in", "failed", "auth_required")]
        adapters = {"claude": ClaudeAdapter(executable="claude"), "codex": CodexAdapter(executable="codex"), "antigravity": AntigravityAdapter(executable="agy")}
        for provider, line, status, code in cases:
            out = CliRunner(adapters, lambda spec, on_line, line=line: (on_line(line), 1)[1]).run(AgentRequest(provider, "m", "high", "p", "x"), lambda t, c: None)
            self.assertEqual((out.status, out.error_code), (status, code), provider)


class AdapterCommandSafety(unittest.TestCase):
    def test_no_permission_bypass_flags_in_any_mode(self) -> None:
        from pathlib import Path
        for mode in ("read", "write"):
            for adapter in (ClaudeAdapter(executable="claude"), CodexAdapter(executable="codex"), AntigravityAdapter(executable="agy")):
                cmd = adapter.build_command("hello", Path("."), access_mode=mode)
                joined = " ".join(cmd).casefold()
                for banned in ("dangerously", "bypass", "skip-permissions", "yolo", "danger-full-access", "--full-auto"):
                    self.assertNotIn(banned, joined, (type(adapter).__name__, mode))

    def test_read_mode_never_asks_for_write_capability(self) -> None:
        from pathlib import Path
        codex = CodexAdapter(executable="codex").build_command("p", Path("."), access_mode="read")
        self.assertEqual(codex[codex.index("--sandbox") + 1], "read-only")
        agy = AntigravityAdapter(executable="agy").build_command("p", Path("."), access_mode="read")
        self.assertEqual(agy[agy.index("--mode") + 1], "plan")
        claude = ClaudeAdapter(executable="claude").build_command("p", Path("."), access_mode="read")
        self.assertNotIn("Edit", claude[claude.index("--allowedTools") + 1:claude.index("--max-turns")])


if __name__ == "__main__":
    unittest.main()
