"""Wave 4 tests: AppContainer environment isolation, paid-key stripping, and auth_setup helpers."""
from __future__ import annotations

import sys

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from nexus.auth_setup import _classify_auth_result, get_official_auth_instructions
from nexus.isolation import (
    _encode_win_env,
    appcontainer_profile,
    build_worker_env,
    grant_acl,
    harden_directory_acl,
    run_in_appcontainer,
)


class Wave4IsolationAndAuthTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "wchar_t is 2 bytes only on Windows; the env block is a Win32 API structure")
    def test_encode_win_env_sorted_double_nul(self) -> None:
        buf = _encode_win_env({"z_var": "last", "A_VAR": "first", "BAD=KEY": "skip", "NUL": "a\x00b"})
        raw = bytes(buf).decode("utf-16-le")
        self.assertEqual(raw, "A_VAR=first\x00z_var=last\x00\x00")

    def test_build_worker_env_isolates_all_profile_dirs_and_strips_paid_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "worker-home"
            env = build_worker_env(
                {
                    "PATH": "C:\\Windows\\System32",
                    "OPENAI_API_KEY": "sk-test",
                    "GEMINI_API_KEY": "AIza-test",
                },
                worker_home=home,
                allow_paid_api_env=False,
            )
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertEqual(env["CODEX_HOME"], str(home.resolve()))
            self.assertEqual(env["HOME"], str(home.resolve()))
            self.assertEqual(env["USERPROFILE"], str(home.resolve()))
            self.assertTrue(Path(env["APPDATA"]).is_dir())
            self.assertTrue(Path(env["LOCALAPPDATA"]).is_dir())
            self.assertTrue(Path(env["TEMP"]).is_dir())

    @unittest.skipUnless(os.name == "nt", "Windows AppContainer required")
    def test_run_in_appcontainer_passes_sanitized_unicode_env(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="nexus-w4-env-"))
        try:
            with appcontainer_profile("nexus.w4env") as (profile_name, ac_sid, sid_str):
                ws = tmp / "ws"
                home = tmp / "home"
                ws.mkdir()
                home.mkdir()
                out_json = ws / "env.json"
                out_json.write_text("", encoding="utf-8")
                ps1 = ws / "dump_env.ps1"
                ps_out = str(out_json).replace("'", "''")
                # Build JSON directly without ConvertTo-Json so the test does not depend on
                # PSModulePath auto-loading inside the stripped AppContainer environment.
                ps1.write_text(
                    "$ErrorActionPreference = 'Stop'\n"
                    "function JsonVal($v) { if ($null -eq $v) { 'null' } else { '\"' + (($v -replace '\\\\', '\\\\') -replace '\"', '\\\"') + '\"' } }\n"
                    "$json = '{\"openai\":' + (JsonVal $env:OPENAI_API_KEY)"
                    " + ',\"gemini\":' + (JsonVal $env:GEMINI_API_KEY)"
                    " + ',\"codex_home\":' + (JsonVal $env:CODEX_HOME)"
                    " + ',\"userprofile\":' + (JsonVal $env:USERPROFILE)"
                    " + ',\"marker\":' + (JsonVal $env:NEXUS_ENV_MARKER) + '}'\n"
                    f"[IO.File]::WriteAllText('{ps_out}', $json, [Text.UTF8Encoding]::new($false))\n",
                    encoding="utf-8",
                )
                harden_directory_acl(tmp, sid_str, grant="(RX)")
                harden_directory_acl(ws, sid_str, grant="(RX)")
                harden_directory_acl(home, sid_str, grant="(OI)(CI)(M)")
                grant_acl(out_json, sid_str, "(M)")
                grant_acl(ps1, sid_str, "(R)")

                env = build_worker_env(
                    {
                        **os.environ,
                        "OPENAI_API_KEY": "sk-should-be-stripped",
                        "GEMINI_API_KEY": "AIza-should-be-stripped",
                        "NEXUS_ENV_MARKER": "isolated-ok",
                    },
                    worker_home=home,
                    allow_paid_api_env=False,
                )
                ps_exe = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
                res = run_in_appcontainer(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                    ws,
                    profile_name=profile_name,
                    ac_sid=ac_sid,
                    sid_str=sid_str,
                    env=env,
                    allow_paid_api_env=False,
                    allow_internet=False,
                    timeout_seconds=60,
                )
                self.assertEqual(res.exit_code, 0, msg=f"timed_out={res.timed_out} stderr={res.stderr}")
                data = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertIsNone(data["openai"])
                self.assertIsNone(data["gemini"])
                self.assertEqual(data["codex_home"], str(home.resolve()))
                self.assertEqual(data["userprofile"], str(home.resolve()))
                # Arbitrary host env vars are strictly dropped when worker_home is isolated.
                self.assertIsNone(data["marker"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_auth_setup_instructions_and_classification(self) -> None:
        codex_info = get_official_auth_instructions("codex", executable="codex.exe")
        agy_info = get_official_auth_instructions("antigravity", executable="agy.exe")
        self.assertEqual(codex_info["command"], ["codex.exe", "login", "--device-auth"])
        self.assertEqual(agy_info["command"], ["agy.exe", "login", "--no-browser"])
        self.assertEqual(_classify_auth_result(0, "Logged in using ChatGPT", ""), "signed_in")
        self.assertEqual(_classify_auth_result(0, "Not logged in", ""), "signed_out")
        self.assertEqual(_classify_auth_result(2, "error", ""), "unknown")


if __name__ == "__main__":
    unittest.main()
