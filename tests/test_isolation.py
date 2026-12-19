"""Tests for the non-admin Windows AppContainer isolation runner."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from nexus.isolation import (
    _probe_env,
    _validate_contained_path,
    appcontainer_profile,
    build_worker_env,
    find_foreign_appcontainer_aces,
    harden_directory_acl,
    verify_appcontainer_boundary,
)


class ProbeEnvTests(unittest.TestCase):
    def test_probe_env_keeps_only_the_system_powershell_module_path(self) -> None:
        # Without PSModulePath, PowerShell inside the AppContainer cannot load ConvertTo-Json / New-Object.
        with tempfile.TemporaryDirectory() as tmp:
            env = _probe_env(Path(tmp) / "home")
        module_path = Path(env["PSMODULEPATH"])
        self.assertEqual(module_path.parts[-4:], ("System32", "WindowsPowerShell", "v1.0", "Modules"))
        self.assertNotIn(";", env["PSMODULEPATH"])  # no user or Program Files module folders
        self.assertNotIn("NEXUS_API_TOKEN", env)


@unittest.skipUnless(os.name == "nt", "Windows AppContainer tests require Windows")
class AppContainerIsolationTests(unittest.TestCase):
    def test_verify_boundary_blocks_loopback_pipe_and_unassigned_writes(self) -> None:
        report = verify_appcontainer_boundary(check_outbound=False)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["foreign_appcontainer_aces"], [])
        self.assertTrue(report["child_checks"]["allowed_write"])
        self.assertTrue(report["child_checks"]["blocked_write_denied"])
        self.assertTrue(report["child_checks"]["create_denied"])
        self.assertTrue(report["child_checks"]["delete_denied"])
        self.assertTrue(report["child_checks"]["rename_denied"])
        self.assertTrue(report["child_checks"]["traversal_denied"])
        self.assertTrue(report["child_checks"]["hardlink_denied"])
        self.assertTrue(report["child_checks"]["ipv4_loopback_blocked"])
        self.assertIn(report["child_checks"]["ipv6_loopback_blocked"], (True, None))
        self.assertTrue(report["child_checks"]["named_pipe_blocked"])
        self.assertTrue(report["grandchild_cmd_denied"])
        self.assertEqual(report["markers"], {"ipv4": False, "ipv6": False, "pipe": False})
        # Production dispatch remains fail-closed until in-container auth is verified.
        self.assertFalse(report["production_dispatch_ready"])

    def test_build_worker_env_strips_paid_api_keys_by_default(self) -> None:
        env = build_worker_env(
            {"PATH": "C:\\Windows", "OPENAI_API_KEY": "sk-test", "GEMINI_API_KEY": "gm-test"},
            allow_paid_api_env=False,
        )
        self.assertIn("PATH", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("GEMINI_API_KEY", env)

    def test_harden_directory_acl_strips_foreign_capability_sids(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nexus-acl-test-") as tmp:
            target = Path(tmp) / "isolated"
            target.mkdir()
            with appcontainer_profile("nexus.acltest") as (_, _, sid_str):
                harden_directory_acl(target, sid_str, grant="(RX)")
                foreign = find_foreign_appcontainer_aces(target, allowed_sids=[sid_str])
                self.assertEqual(foreign, [])

    def test_validate_contained_path_rejects_escape(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nexus-path-test-") as tmp:
            base = Path(tmp) / "base"
            outside = Path(tmp) / "outside.txt"
            base.mkdir()
            outside.write_text("secret\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                _validate_contained_path(base, outside)


if __name__ == "__main__":
    unittest.main()
