"""Static contract tests for the Windows launcher scripts and the Tauri v2 scaffold.

PowerShell and Rust are not executed here (CI is Linux); these tests pin the properties that matter and
that are easy to regress: no duplicate tray, no secrets, a real icon, the documented permissions, and the
health endpoint the launcher polls.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import struct
import unittest

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TauriScaffoldTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conf = json.loads(read(TAURI / "tauri.conf.json"))
        self.caps = json.loads(read(TAURI / "capabilities" / "default.json"))
        self.lib = read(TAURI / "src" / "lib.rs")

    def test_window_is_frameless_obsidian_and_wraps_the_built_frontend(self) -> None:
        window = self.conf["app"]["windows"][0]
        self.assertFalse(window["decorations"])
        self.assertEqual(window["backgroundColor"].lower(), "#07090d")
        self.assertEqual(window["label"], "main")
        self.assertEqual(self.conf["build"]["frontendDist"], "../frontend/dist")

    def test_tray_is_built_in_rust_only(self) -> None:
        """A declarative `trayIcon` in tauri.conf.json would create a second, duplicate tray icon."""
        self.assertNotIn("trayIcon", self.conf.get("app", {}))
        self.assertNotIn("trayIcon", json.dumps(self.conf))
        self.assertIn("TrayIconBuilder", self.lib)
        for label in ("Show NEXUS", "Rescan Projects", "Open Logs", "Quit"):
            self.assertIn(f'"{label}"', self.lib)
        self.assertIn("show_menu_on_left_click(false)", self.lib)

    def test_global_shortcut_conflict_is_logged_not_fatal_and_cleaned_up(self) -> None:
        self.assertIn("Code::KeyN", self.lib)
        self.assertIn("Modifiers::CONTROL | Modifiers::SHIFT", self.lib)
        self.assertIn("unregister_all", self.lib)
        register = self.lib.split("fn register_global_shortcut", 1)[1].split("pub fn run", 1)[0]
        self.assertIn("Err(err)", register)
        self.assertNotIn("unwrap()", register)
        self.assertNotIn("expect(", register)
        self.assertNotIn("panic!", register)

    def test_capabilities_cover_window_controls_and_nothing_dangerous(self) -> None:
        perms = set(self.caps["permissions"])
        for needed in (
            "core:window:allow-start-dragging",
            "core:window:allow-minimize",
            "core:window:allow-toggle-maximize",
            "core:window:allow-close",
            "core:event:allow-listen",
        ):
            self.assertIn(needed, perms)
        # No filesystem, shell, opener or http capability is ever exposed to the webview.
        self.assertFalse([p for p in perms if re.match(r"(fs|shell|opener|http|process|dialog):", p)])
        self.assertEqual(self.caps["windows"], ["main"])

    def test_csp_only_allows_the_loopback_coordinator(self) -> None:
        csp = self.conf["app"]["security"]["csp"]
        self.assertIn("http://127.0.0.1:8765", csp)
        self.assertNotIn("*", csp.replace("'self'", ""))
        self.assertNotIn("unsafe-eval", csp)

    def test_cargo_manifest_pins_the_documented_toolchain(self) -> None:
        cargo = read(TAURI / "Cargo.toml")
        self.assertIn('rust-version = "1.94"', cargo)
        self.assertIn('features = ["tray-icon"', cargo)
        self.assertIn("tauri-plugin-global-shortcut", cargo)

    def test_every_bundle_icon_exists(self) -> None:
        for icon in self.conf["bundle"]["icon"]:
            self.assertTrue((TAURI / icon).is_file(), icon)


class IconTests(unittest.TestCase):
    def test_nexus_ico_is_a_valid_multi_size_icon(self) -> None:
        data = (ROOT / "assets" / "nexus.ico").read_bytes()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual((reserved, kind), (0, 1))
        self.assertGreaterEqual(count, 5)
        widths = []
        for i in range(count):
            entry = data[6 + 16 * i : 22 + 16 * i]
            width, _h, _c, _r, _planes, _bpp, size, offset = struct.unpack("<BBBBHHII", entry)
            widths.append(width or 256)
            self.assertGreater(size, 0)
            self.assertLessEqual(offset + size, len(data))
        self.assertIn(256, widths)
        self.assertIn(16, widths)


class LauncherScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.start = read(ROOT / "Start-NEXUS.ps1")
        self.stop = read(ROOT / "Stop-NEXUS.ps1")
        self.install = read(ROOT / "Install-DesktopShortcut.ps1")
        self.common = read(ROOT / "scripts" / "NexusCommon.ps1")
        self.verify = read(ROOT / "scripts" / "Verify-NEXUS-Windows.ps1")

    def test_no_case_insensitive_duplicate_script_names(self) -> None:
        names = [p.name.lower() for p in list(ROOT.glob("*.ps1")) + list((ROOT / "scripts").glob("*.ps1"))]
        self.assertEqual(len(names), len(set(names)), names)

    def test_start_resolves_root_sets_env_and_polls_health(self) -> None:
        self.assertIn("$PSScriptRoot", self.start)
        for token in ("PYTHONPATH", "NEXUS_WORKSPACE_ROOTS", "--frontend-dist", "-WindowStyle Hidden", "Get-NexusHealth"):
            self.assertIn(token, self.start)
        self.assertIn(".nexus", self.common)
        self.assertIn("'logs'", self.common)
        self.assertIn("'run'", self.common)
        self.assertIn("Documents\\Codex", self.start)
        self.assertIn("Test-NexusPort", self.start)  # never a duplicate server
        self.assertIn("/health", self.common)

    def test_launcher_strips_paid_api_env_vars(self) -> None:
        for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
            self.assertIn(var, self.start)

    def test_edge_app_mode_with_fallbacks(self) -> None:
        self.assertIn("--app=", self.common)
        self.assertIn("msedge.exe", self.common)
        self.assertIn("chrome.exe", self.common)

    def test_pid_tracking_and_stop_guard_against_pid_reuse(self) -> None:
        self.assertIn("backend.pid", self.common)
        self.assertIn("Stop-NexusProcessTree", self.stop)
        self.assertIn("Remove-NexusPidFiles", self.stop)
        self.assertRegex(self.common, r"notmatch '\(\?i\)nexus'")

    def test_shortcut_installer(self) -> None:
        for token in ("WScript.Shell", "SpecialFolders", "NEXUS.lnk", "-WindowStyle Hidden", "IncludeStopShortcut", "IconLocation"):
            self.assertIn(token, self.install)

    def test_scripts_never_touch_credentials(self) -> None:
        for name, text in (("start", self.start), ("stop", self.stop), ("install", self.install), ("verify", self.verify)):
            self.assertNotRegex(text, r"(?i)auth\.json|credentials\.json|oauth_token|Get-Content[^\n]*(auth-profiles|profile_dir)", name)

    def test_verify_script_is_zero_token_and_reports_the_four_parts(self) -> None:
        self.assertGreaterEqual(self.verify.count("'--check'"), 2)  # claude/codex args plus the antigravity branch
        self.assertIn("nexus.auth_setup", self.verify)
        self.assertNotIn("--launch'", self.verify)  # never starts an interactive login on its own
        for section in ("TEST PASS COUNTS", "ZERO-TOKEN --check STATUS", "DISCOVERED PROJECTS", "DESKTOP ICON"):
            self.assertIn(section, self.verify)

    def test_backend_exposes_the_health_route_the_launcher_polls(self) -> None:
        self.assertIn('"/health"', read(ROOT / "nexus" / "api.py"))


if __name__ == "__main__":
    unittest.main()
