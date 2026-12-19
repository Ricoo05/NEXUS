"""The text-only launcher, with the Windows-only pieces faked: what it passes to the OS boundary and what it lets through."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch

from nexus import provider_boundary as pb
from nexus.council import LaunchSpec
from nexus.isolation import _scrub_prompt_file

SID = "S-1-15-2-1-2-3-4-5-6-7"


class LauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "profile"
        self.home.mkdir()
        self.exe = {p: str(Path(self.tmp.name) / f"{p}.exe") for p in ("claude", "codex", "antigravity")}
        self.coord = SimpleNamespace(dispatch_ready=True, profile_root=Path(self.tmp.name),
                                     adapters={p: SimpleNamespace(executable=e, mode=pb.ProviderExecutionMode.LOCAL_CLI, provider_id=p) for p, e in self.exe.items()})
        self.runs: list[dict] = []
        self.stdout: list[str] = []
        self.result = SimpleNamespace(exit_code=0, stderr="", timed_out=False)
        self.report_hook = None
        self.workdir_existed_during_run = False

        def fake_probe(provider, **kw):
            if self.report_hook:
                self.report_hook()
            return {"provider": provider, "profile_name": "nexus.auth." + provider, "authentication": "signed_in", "exit_code": 0,
                    "timed_out": False, "paid_api_env_stripped": True, "credentials_copied": False, "appcontainer_sid": SID}

        @contextmanager
        def fake_profile(name):
            yield name, object(), SID

        def fake_run(argv, cwd, **kw):
            self.runs.append(dict(argv=argv, cwd=cwd, **kw))
            self.workdir_existed_during_run = Path(cwd).is_dir()
            for line in self.stdout:
                kw["on_line"](line)
            return self.result

        for target, value in {"probe_isolated_auth": fake_probe, "persistent_appcontainer_profile": fake_profile,
                              "_prepare_profile_dir": lambda provider, root, sid: (self.home, []), "harden_directory_acl": lambda *a, **k: None,
                              "run_in_appcontainer": fake_run}.items():
            patcher = patch.object(pb, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.launch = pb.make_launcher(self.coord)

    def spec(self, provider="codex", prompt="the question", **kw) -> LaunchSpec:
        argv = [self.exe[provider], "exec", "-C", "C:/secret/project", "--resume", "sess", "--sandbox", "workspace-write", prompt]
        return LaunchSpec(argv=argv, cwd=kw.pop("cwd", None), timeout_seconds=kw.pop("timeout_seconds", 60), provider=provider,
                          cancel_event=kw.pop("cancel_event", None), access_mode="write")

    def test_prompt_travels_on_stdin_never_in_the_command_line(self) -> None:
        got: list[str] = []
        self.stdout = [json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}})]
        self.assertEqual(self.launch(self.spec(prompt="PRIVATE-PROMPT-123"), got.append), 0)
        run = self.runs[0]
        self.assertNotIn("PRIVATE-PROMPT-123", " ".join(run["argv"]))
        self.assertIn("PRIVATE-PROMPT-123", run["stdin_text"])
        self.assertIn("Text response only", run["stdin_text"])
        self.assertEqual(run["argv"][-1], "-")

    def test_every_provider_gets_a_rebuilt_restricted_command(self) -> None:
        for provider in ("claude", "codex", "antigravity"):
            self.runs.clear()
            self.stdout = [json.dumps({"type": "result", "result": "ok"})]
            self.launch(self.spec(provider), lambda line: None)
            argv = self.runs[0]["argv"]
            joined = " ".join(argv)
            for forbidden in ("C:/secret/project", "--resume", "workspace-write", "dangerously", "--add-dir", "bypass"):
                self.assertNotIn(forbidden, joined, (provider, forbidden))
            self.assertTrue(self.runs[0]["block_children"], provider)
            self.assertFalse(self.runs[0]["allow_paid_api_env"], provider)

    def test_worker_gets_a_throwaway_directory_not_a_project_and_it_is_removed(self) -> None:
        self.stdout = [json.dumps({"type": "result", "result": "ok"})]
        self.launch(self.spec(), lambda line: None)
        cwd = Path(self.runs[0]["cwd"])
        self.assertTrue(self.workdir_existed_during_run)
        self.assertTrue(cwd.name.startswith("nexus-text-"))
        self.assertFalse(cwd.exists())

    def test_worker_environment_has_no_coordinator_or_paid_secrets(self) -> None:
        with patch.dict(os.environ, {"NEXUS_API_TOKEN": "t" * 40, "OPENAI_API_KEY": "sk-live", "ANTHROPIC_API_KEY": "sk-ant", "PATH": "/bin"}):
            self.stdout = [json.dumps({"type": "result", "result": "ok"})]
            self.launch(self.spec(), lambda line: None)
        env = {k.upper(): v for k, v in self.runs[0]["env"].items()}
        for name in ("NEXUS_API_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
            self.assertNotIn(name, env)
        self.assertEqual(Path(env["HOME"]), self.home.resolve())

    def test_refuses_anything_that_is_not_a_plain_text_request(self) -> None:
        with self.assertRaises(PermissionError):
            self.launch(self.spec(cwd=Path(self.tmp.name)), lambda line: None)  # a project directory was requested
        bad = self.spec()
        bad.argv[0] = "/elsewhere/codex.exe"
        with self.assertRaises(PermissionError):
            self.launch(bad, lambda line: None)
        self.coord.dispatch_ready = False
        with self.assertRaises(PermissionError):
            self.launch(self.spec(), lambda line: None)
        self.assertEqual(self.runs, [])

    def test_unverified_sign_in_never_reaches_the_boundary(self) -> None:
        with patch.object(pb, "probe_isolated_auth", lambda provider, **kw: {"provider": provider, "authentication": "signed_out"}):
            with self.assertRaises(PermissionError):
                self.launch(self.spec(), lambda line: None)
        self.assertEqual(self.runs, [])

    def test_cancel_before_start_and_during_the_sign_in_probe(self) -> None:
        early = threading.Event(); early.set()
        self.assertEqual(self.launch(self.spec(cancel_event=early), lambda line: None), 130)
        late = threading.Event()
        self.report_hook = late.set  # the operator cancels while the (slow) probe is running
        self.assertEqual(self.launch(self.spec(cancel_event=late), lambda line: None), 130)
        self.assertEqual(self.runs, [])

    def test_only_answer_text_is_forwarded_and_it_is_redacted(self) -> None:
        got: list[str] = []
        self.stdout = [
            json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hidden reasoning"}}),
            json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "cat secrets", "aggregated_output": "TOOL-OUT"}}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "key sk-abcdefghijklmnopqrstuvwxyz is here"}}),
            "not json at all",
        ]
        self.assertEqual(self.launch(self.spec(), got.append), 0)
        blob = "\n".join(got)
        for leaked in ("hidden reasoning", "TOOL-OUT", "cat secrets", "sk-abcdefghijklmnopqrstuvwxyz", "not json"):
            self.assertNotIn(leaked, blob)
        self.assertIn("is here", blob)

    def test_provider_error_events_become_fixed_markers_on_failure_only(self) -> None:
        got: list[str] = []
        self.stdout = [json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Claude AI usage limit reached|1766000000 for acct a@b.c"})]
        self.result = SimpleNamespace(exit_code=1, stderr="", timed_out=False)
        self.assertEqual(self.launch(self.spec("claude"), got.append), 1)
        self.assertEqual(got, ["quota exceeded"])  # classified, with none of the provider's text

    def test_stderr_is_classified_not_forwarded(self) -> None:
        got: list[str] = []
        self.result = SimpleNamespace(exit_code=1, stderr="Error: 429 Too Many Requests (request id 99, user a@b.c)", timed_out=False)
        self.assertEqual(self.launch(self.spec("codex"), got.append), 1)
        self.assertEqual(got, ["rate limit"])

    def test_retry_events_that_recovered_do_not_leave_a_failure_marker(self) -> None:
        got: list[str] = []
        self.stdout = [json.dumps({"type": "system", "subtype": "api_retry", "error_status": 429, "error": "rate_limit"}),
                       json.dumps({"type": "result", "result": "final answer"})]
        self.assertEqual(self.launch(self.spec("claude"), got.append), 0)
        self.assertNotIn("rate limit", got)

    def test_exit_zero_without_text_is_a_failure_and_timeout_is_124(self) -> None:
        self.assertEqual(self.launch(self.spec(), lambda line: None), 1)
        self.result = SimpleNamespace(exit_code=-1, stderr="", timed_out=True)
        self.assertEqual(self.launch(self.spec(), lambda line: None), 124)

    def test_timeout_is_capped(self) -> None:
        self.stdout = [json.dumps({"type": "result", "result": "ok"})]
        self.launch(self.spec(timeout_seconds=99999), lambda line: None)
        self.assertEqual(self.runs[-1]["timeout_seconds"], 180)


class ScrubTests(unittest.TestCase):
    def test_prompt_file_is_emptied_even_if_deletion_would_fail(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "stdin.txt").write_text("PRIVATE")
            _scrub_prompt_file(Path(d))
            self.assertEqual((Path(d) / "stdin.txt").read_bytes(), b"")
            _scrub_prompt_file(None)
            _scrub_prompt_file(Path(d) / "missing")


if __name__ == "__main__":
    unittest.main()
