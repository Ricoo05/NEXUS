"""Claude Code provider: auth classification, isolated-profile env, adapter command and errors."""
from __future__ import annotations

import contextlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from nexus import auth_setup
from nexus.adapters import ClaudeAdapter, classify_claude_error
from nexus.isolation import build_worker_env
from nexus.providers import classify_claude_auth, discover


def _status(method: str, **extra: object) -> str:
    return json.dumps({"loggedIn": method != "none", "authMethod": method, **extra})


class ClaudeAuthClassificationTests(unittest.TestCase):
    def test_subscription_login_is_signed_in(self) -> None:
        auth, details = classify_claude_auth(0, _status("claude.ai", configDirectory=r"C:\p\claude", loginExpiresAt="2027-01-01"))
        self.assertEqual(auth, "signed_in")
        self.assertEqual(details, {"config_directory": r"C:\p\claude", "login_expires_at": "2027-01-01"})

    def test_older_cli_without_optional_fields_still_signed_in(self) -> None:
        self.assertEqual(classify_claude_auth(0, _status("claude.ai")), ("signed_in", {}))

    def test_null_login_expiry_is_ignored(self) -> None:
        self.assertEqual(classify_claude_auth(0, _status("claude.ai", loginExpiresAt=None))[1], {})

    def test_non_subscription_methods_are_rejected(self) -> None:
        for method in ("api_key", "api_key_helper", "oauth_token", "third_party", "something_new"):
            auth, details = classify_claude_auth(0, _status(method))
            self.assertEqual(auth, "unsupported_auth_method", method)
            self.assertEqual(details["auth_method"], method)

    def test_exit_one_or_none_is_signed_out(self) -> None:
        self.assertEqual(classify_claude_auth(1, _status("none"))[0], "signed_out")
        self.assertEqual(classify_claude_auth(0, _status("none"))[0], "signed_out")
        # exit code is authoritative even if JSON claims the subscription method
        self.assertEqual(classify_claude_auth(1, _status("claude.ai"))[0], "signed_out")

    def test_free_text_is_never_trusted(self) -> None:
        for text in ("Logged in as someone", "signed in", "", "not json", "[]", "null"):
            self.assertEqual(classify_claude_auth(0, text)[0], "unknown", text)

    def test_wrapper_dispatches_by_provider(self) -> None:
        self.assertEqual(auth_setup._classify_auth_result(0, _status("claude.ai"), "", provider="claude"), "signed_in")
        # legacy text matching is unchanged for the other providers
        self.assertEqual(auth_setup._classify_auth_result(0, "Logged in", ""), "signed_in")

    def test_raw_output_and_tokens_never_surface(self) -> None:
        payload = _status("claude.ai", accessToken="sk-ant-oat01-SECRET", configDirectory="C:/p")
        _, details = classify_claude_auth(0, payload)
        self.assertNotIn("SECRET", json.dumps(details))


class ClaudeEnvTests(unittest.TestCase):
    def test_paid_and_token_env_stripped_and_config_dir_isolated(self) -> None:
        dirty = {
            "ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_BASE_URL": "http://x",
            "CLAUDE_CODE_OAUTH_TOKEN": "o", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_USE_VERTEX": "1",
            "OPENAI_API_KEY": "k", "GEMINI_API_KEY": "k", "PATH": "p", "CLAUDE_CONFIG_DIR": r"C:\host\.claude",
        }
        with tempfile.TemporaryDirectory() as tmp:
            env = build_worker_env(dirty, worker_home=Path(tmp))
            for key in dirty:
                if key not in {"PATH", "CLAUDE_CONFIG_DIR"}:
                    self.assertNotIn(key, env, key)
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(Path(tmp).resolve()))
            self.assertTrue(env["PATH"] == "p" or env["PATH"].endswith(";p"), env["PATH"])


class ClaudeAdapterTests(unittest.TestCase):
    def test_command_uses_print_mode_stream_json_and_no_paid_flags(self) -> None:
        cmd = ClaudeAdapter(executable="claude.exe").build_command("do it", Path("."), session_id="s1")
        self.assertEqual(cmd[:2], ["claude.exe", "-p"])
        self.assertIn("stream-json", cmd)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "s1")
        self.assertEqual(cmd[-1], "do it")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        self.assertNotIn("--console", cmd)

    def test_login_is_subscription_flow(self) -> None:
        self.assertEqual(ClaudeAdapter(executable="c.exe").login_command(), ["c.exe", "auth", "login"])

    def test_missing_cli_raises(self) -> None:
        with mock.patch("nexus.adapters.find_claude_executable", return_value=None):
            with self.assertRaises(FileNotFoundError):
                ClaudeAdapter().build_command("x", Path("."))

    def test_usage_is_unknown_never_invented(self) -> None:
        usage = ClaudeAdapter(executable="c.exe").collect_usage()
        self.assertEqual((usage.quota, usage.billing), ("unknown", "unknown"))

    def test_error_classification(self) -> None:
        cases = {
            "Claude AI usage limit reached|1760000000": "quota_exhausted",
            "You've hit your limit": "quota_exhausted",
            "Credit balance is too low": "quota_exhausted",
            '{"type":"rate_limit_error"}': "rate_limited",
            "429 Too Many Requests": "rate_limited",
            "Invalid API key · Please run /login": "auth_required",
            "OAuth token has expired": "auth_required",
            "something exploded": "runtime_error",
        }
        for text, expected in cases.items():
            self.assertEqual(classify_claude_error(1, text), expected, text)
        self.assertEqual(classify_claude_error(124, ""), "timeout")


class ClaudeDiscoverTests(unittest.TestCase):
    def _run(self, status_stdout: str, status_rc: int) -> dict:
        calls: list[tuple[list[str], dict | None]] = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs.get("env")))
            if "--version" in cmd:
                return mock.Mock(returncode=0, stdout="2.1.330 (Claude Code)", stderr="")
            return mock.Mock(returncode=status_rc, stdout=status_stdout, stderr="")

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("nexus.providers.find_claude_executable", return_value="claude.exe"), \
                mock.patch("subprocess.run", side_effect=fake_run), \
                mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "leak"}):
            info = discover("claude", profile_root=Path(tmp))
            env = calls[-1][1]
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(Path(tmp) / "claude"))
            self.assertNotIn("ANTHROPIC_API_KEY", env)
        return info

    def test_signed_in_subscription(self) -> None:
        info = self._run(_status("claude.ai"), 0)
        self.assertEqual((info["installed"], info["authentication"], info["version"]), (True, "signed_in", "2.1.330"))
        self.assertEqual((info["quota"], info["billing"]), ("unknown", "unknown"))

    def test_signed_out(self) -> None:
        self.assertEqual(self._run(_status("none"), 1)["authentication"], "signed_out")

    def test_not_installed(self) -> None:
        with mock.patch("nexus.providers.find_claude_executable", return_value=None):
            info = discover("claude")
        self.assertEqual((info["installed"], info["authentication"]), (False, "unknown"))


class ClaudeProbeTests(unittest.TestCase):
    """Drive probe_isolated_auth/launch with the AppContainer layer mocked (Windows-only in production)."""

    @staticmethod
    @contextlib.contextmanager
    def _fake_profile(_name):
        yield ("nexus.auth.claude", object(), "S-1-15-2-TEST")

    def _probe(self, stdout: str, rc: int, tmp: str) -> tuple[dict, mock.Mock]:
        exe = Path(tmp) / "claude.exe"
        exe.write_bytes(b"MZ")
        runner = mock.Mock(return_value=mock.Mock(exit_code=rc, stdout=stdout, stderr="", timed_out=False))
        with mock.patch.object(auth_setup, "persistent_appcontainer_profile", self._fake_profile), \
                mock.patch.object(auth_setup, "harden_directory_acl"), \
                mock.patch.object(auth_setup, "find_foreign_appcontainer_aces", return_value=[]), \
                mock.patch.object(auth_setup, "run_in_appcontainer", runner):
            report = auth_setup.probe_isolated_auth("claude", profile_root=Path(tmp) / "profiles", executable=str(exe))
        return report, runner

    def test_signed_in_report_schema_matches_other_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report, runner = self._probe(_status("claude.ai", configDirectory="C:/x"), 0, tmp)
            for key in ("provider", "profile_name", "appcontainer_sid", "profile_dir", "exit_code", "timed_out",
                        "authentication", "credentials_copied", "paid_api_env_stripped"):
                self.assertIn(key, report)
            self.assertEqual(report["authentication"], "signed_in")
            self.assertIs(report["credentials_copied"], False)
            self.assertIs(report["paid_api_env_stripped"], True)
            args = runner.call_args
            self.assertEqual(args.args[0][1:], ["auth", "status"])
            self.assertEqual(args.kwargs["env"]["CLAUDE_CONFIG_DIR"], report["profile_dir"])
            self.assertNotIn("ANTHROPIC_API_KEY", args.kwargs["env"])

    def test_api_key_login_is_not_signed_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report, _ = self._probe(_status("api_key"), 0, tmp)
            self.assertEqual(report["authentication"], "unsupported_auth_method")

    def test_check_exit_code_requires_signed_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(auth_setup, "probe_isolated_auth", return_value={"authentication": "unsupported_auth_method"}):
            self.assertEqual(auth_setup.main(["claude", "--check"]), 1)
        with mock.patch.object(auth_setup, "probe_isolated_auth", return_value={"authentication": "signed_in"}):
            self.assertEqual(auth_setup.main(["claude", "--check"]), 0)

    def test_instructions_and_choices(self) -> None:
        info = auth_setup.get_official_auth_instructions("claude", executable="claude.exe")
        self.assertEqual(info["command"], ["claude.exe", "auth", "login"])
        self.assertEqual(info["profile_name"], "nexus.auth.claude")
        self.assertNotIn("--console", info["command"])

    def test_missing_executable_reports_not_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = auth_setup.probe_isolated_auth("claude", executable=str(Path(tmp) / "nope.exe"))
            self.assertFalse(report["installed"])
            self.assertIs(report["credentials_copied"], False)


if __name__ == "__main__":
    unittest.main()


class ClaudeLoggedInFlagTests(unittest.TestCase):
    def test_logged_in_false_is_never_signed_in_even_with_subscription_method(self) -> None:
        from nexus.providers import classify_claude_auth

        auth, _ = classify_claude_auth(0, '{"loggedIn": false, "authMethod": "claude.ai"}')
        self.assertEqual(auth, "signed_out")
        auth, _ = classify_claude_auth(0, '{"loggedIn": true, "authMethod": "claude.ai"}')
        self.assertEqual(auth, "signed_in")
