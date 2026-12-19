from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest import TestCase, mock

from nexus.providers import discover


class DiscoveryTests(TestCase):
    @mock.patch("nexus.providers.codex_search_roots", return_value=[])
    @mock.patch("nexus.providers.shutil.which", return_value=None)
    def test_missing_is_unknown_and_does_not_run(self, *_):
        with mock.patch("nexus.providers.subprocess.run") as run:
            result = discover("codex")
        self.assertFalse(result["installed"])
        self.assertEqual(result["billing"], "unknown")
        run.assert_not_called()

    @mock.patch("nexus.providers.shutil.which", return_value="codex")
    def test_auth_output_is_redacted(self, _):
        with mock.patch("nexus.providers.subprocess.run", side_effect=[
            CompletedProcess([], 0, "codex-cli 0.179.0-alpha.5.1", ""),
            CompletedProcess([], 0, "Logged in using ChatGPT: private@example.test", ""),
        ]) as run:
            result = discover("codex")
        self.assertEqual(result["authentication"], "signed_in")
        self.assertNotIn("private@example.test", str(result))
        self.assertEqual(result["quota"], "unknown")
        self.assertEqual(result["billing"], "unknown")
        self.assertEqual(run.call_args_list[1].args[0], ["codex", "login", "status"])

    @mock.patch("nexus.providers.shutil.which", return_value="codex")
    def test_timeout_stays_unknown(self, _):
        with mock.patch("nexus.providers.subprocess.run", side_effect=TimeoutExpired("codex", 10)):
            self.assertEqual(discover("codex")["authentication"], "unknown")

    @mock.patch("nexus.providers.shutil.which", return_value="codex")
    def test_negative_auth_text_is_not_misread_as_logged_in(self, _):
        with mock.patch("nexus.providers.subprocess.run", side_effect=[
            CompletedProcess([], 0, "1.2.3", ""),
            CompletedProcess([], 0, "Not logged in", ""),
        ]):
            self.assertEqual(discover("codex")["authentication"], "signed_out")
