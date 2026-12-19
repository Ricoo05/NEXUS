import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus.exams import register_exam_routes
from nexus.provider_boundary import guarded_argv, check_profile


class ExamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.lib = root / "study_library"
        for folder in ("subjects27", ".local-exam-site", "responses"):
            (self.lib / folder).mkdir(parents=True)
        (root / ".nexus").mkdir()
        name = "gate-s27-ds-01.html"
        self.key = "GATE2027-S27-DS-01"
        paper = dict(code="ds", filename=name, testId=self.key, subject="<Data>", count=30, minutes=45)
        (self.lib / "subjects27/manifest.json").write_text(json.dumps([paper]))
        (self.lib / ".local-exam-site/registry.json").write_text(json.dumps({name: paper}))
        self.script = self.lib / "local-exam-site.mjs"
        self.script.write_bytes(b"fixture")
        digest = hashlib.sha256(b"fixture").hexdigest()
        (root / ".nexus/exam-launcher.json").write_text(json.dumps(dict(
            project_id="exam", root=str(root), node=str(self.script), node_sha256=digest, script_sha256=digest)))
        store = Mock(path=root / "db")
        store.get_project_manifest.return_value = {"root_path": str(root)}
        self.enterContext(patch("nexus.exams.default_database_path", return_value=store.path))
        self.enterContext(patch.object(Path, "home", return_value=root))
        self.run_mock = self.enterContext(patch("nexus.exams.subprocess.run"))
        app = FastAPI()
        register_exam_routes(app, store)
        self.client = TestClient(app, base_url="http://127.0.0.1:8765")
        self.url = "/api/exams/open/ds"
        self.headers = {"origin": "http://127.0.0.1:8765", "x-nexus-exam": "open"}

    def test_catalog_and_explicit_open(self):
        self.assertFalse(self.client.get("/api/exams/catalog?project_id=other").json()["available"])
        self.assertTrue(self.client.get("/api/exams/catalog?project_id=exam").json()["available"])
        self.assertIn("&lt;Data&gt;", self.client.get("/exams/").text)
        self.run_mock.assert_not_called()
        self.assertEqual(self.client.post(self.url, headers=self.headers).status_code, 200)
        self.assertEqual(self.run_mock.call_args.args[0][-2:], ["open", "gate-s27-ds-01.html"])

    def test_reject_untrusted_unknown_changed_and_submitted(self):
        for headers in ({}, dict(self.headers, origin="http://foreign.test")):
            self.assertEqual(self.client.post(self.url, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(self.url + ".html", headers=self.headers).status_code, 404)
        self.script.write_bytes(b"changed")
        self.assertEqual(self.client.post(self.url, headers=self.headers).status_code, 503)
        (self.lib / "responses" / (self.key + "-submission.json")).touch()
        self.assertEqual(self.client.post(self.url, headers=self.headers).status_code, 409)
        self.run_mock.assert_not_called()


class GuardTests(unittest.TestCase):
    def test_rebuild_and_bound_argv(self):
        for provider in ("claude", "codex", "antigravity"):
            cmd, prompt = guarded_argv(provider, ["cli", "--add-dir", "secret", "--dangerously-skip-permissions", "--resume"])
            self.assertNotIn("secret", cmd)
            self.assertNotIn("--dangerously-skip-permissions", cmd)
            self.assertNotIn("--resume", cmd)
            if provider == "antigravity":
                self.assertEqual(json.loads(prompt)["event"], "user")
                prompt = json.loads(prompt)["message"]["content"]
            self.assertTrue(prompt.endswith("--resume"))
        with self.assertRaises(ValueError):
            guarded_argv("codex", ["cli", "-c", "untrusted=true", "prompt"])

    def test_configured_mcp_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / ".gemini/config/mcp_config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"mcpServers":{"example":{}}}')
            with self.assertRaises(PermissionError):
                check_profile("antigravity", Path(tmp))
