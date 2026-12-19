from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nexus.isolation import is_safe_project_dir


_SYSTEM_DIR_VARS = ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "APPDATA", "LOCALAPPDATA")


class ProtectedHomeTests(unittest.TestCase):
    def setUp(self) -> None:
        # Windows keeps its temp directory under %LOCALAPPDATA%, which is blocked on purpose. Neutralise the system-dir
        # variables so these tests exercise only the protected-home rules, on every platform.
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in _SYSTEM_DIR_VARS:
            os.environ.pop(key, None)

    def test_credential_and_state_folders_are_never_project_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            names = [".nexus", ".nexus/runtime", ".ssh", ".aws", ".codex", ".claude", ".gemini", ".config/gcloud"]
            for name in names:
                (home / name).mkdir(parents=True)
            (home / "work" / "app").mkdir(parents=True)
            with patch.object(Path, "home", return_value=home):
                for name in names:
                    self.assertFalse(is_safe_project_dir(home / name), name)
                self.assertTrue(is_safe_project_dir(home / "work" / "app"))

    def test_directory_holding_a_custom_token_file_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "h"
            secrets = Path(tmp).resolve() / "elsewhere"
            home.mkdir()
            secrets.mkdir()
            (secrets / "tok").write_text("x")
            with patch.object(Path, "home", return_value=home), patch.dict(os.environ, {"NEXUS_API_TOKEN_FILE": str(secrets / "tok")}):
                self.assertFalse(is_safe_project_dir(secrets))


if __name__ == "__main__":
    unittest.main()
