"""Executable auto-discovery: no hardcoded version hashes, explicit overrides always win."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from nexus.auth_setup import _resolve_executable
from nexus.providers import find_claude_executable, find_codex_executable


def _touch(path: Path, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    os.utime(path, (mtime, mtime))
    return path


class CodexDiscoveryTests(unittest.TestCase):
    def test_selects_newest_valid_binary_across_hash_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_root = Path(tmp) / "OpenAI" / "Codex" / "bin"
            _touch(bin_root / "aaa111" / "codex.exe", 1_000)
            newest = _touch(bin_root / "ccc333" / "codex.exe", 3_000)
            _touch(bin_root / "bbb222" / "codex.exe", 2_000)
            (bin_root / "ddd444").mkdir()  # newest folder lacks a binary -> must be ignored
            os.utime(bin_root / "ddd444", (9_000, 9_000))
            with mock.patch("shutil.which", return_value=None):
                found = find_codex_executable({"LOCALAPPDATA": tmp})
            self.assertEqual(found, str(newest))

    def test_returns_none_when_nothing_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch("shutil.which", return_value=None):
            self.assertIsNone(find_codex_executable({"LOCALAPPDATA": tmp}))
            self.assertIsNone(find_codex_executable({}))

    def test_real_exe_on_path_wins_over_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _touch(Path(tmp) / "OpenAI" / "Codex" / "bin" / "aaa" / "codex.exe", 1_000)
            with mock.patch("shutil.which", return_value=r"C:\tools\codex.exe"):
                self.assertEqual(find_codex_executable({"LOCALAPPDATA": tmp}), r"C:\tools\codex.exe")

    def test_npm_cmd_shim_loses_to_real_exe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = _touch(Path(tmp) / "OpenAI" / "Codex" / "bin" / "aaa" / "codex.exe", 1_000)
            with mock.patch("shutil.which", return_value=r"C:\npm\codex.cmd"):
                self.assertEqual(find_codex_executable({"LOCALAPPDATA": tmp}), str(real))

    def test_shim_is_kept_when_no_real_exe_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch("shutil.which", return_value=r"C:\npm\codex.cmd"):
            self.assertEqual(find_codex_executable({"LOCALAPPDATA": tmp}), r"C:\npm\codex.cmd")

    def test_resolve_executable_auto_discovers_without_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = _touch(Path(tmp) / "OpenAI" / "Codex" / "bin" / "h1" / "codex.exe", 5_000)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}), mock.patch("shutil.which", return_value=None):
                self.assertEqual(_resolve_executable("codex"), str(real))

    def test_explicit_executable_override_always_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _touch(Path(tmp) / "OpenAI" / "Codex" / "bin" / "h1" / "codex.exe", 5_000)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                self.assertEqual(_resolve_executable("codex", executable=r"D:\custom\codex.exe"), r"D:\custom\codex.exe")


class ClaudeDiscoveryTests(unittest.TestCase):
    def test_finds_native_installer_location(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = _touch(Path(tmp) / ".local" / "bin" / "claude.exe", 1_000)
            with mock.patch("shutil.which", return_value=None):
                self.assertEqual(find_claude_executable({"USERPROFILE": tmp}), str(exe))

    def test_none_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch("shutil.which", return_value=None):
            self.assertIsNone(find_claude_executable({"USERPROFILE": tmp}))


if __name__ == "__main__":
    unittest.main()
