import unittest
from nexus.planning import Task, normalized_path, ready_candidates


def task(key, paths=("src/file.py",), provider="codex", deps=(), status="planned", project="p"):
    return Task(key, project, provider, deps, paths, status)


class PlanningTests(unittest.TestCase):
    def test_parallel_candidates_and_overlap(self):
        tasks = [task("a", ("Src",)), task("b", ("src/file.py",), "antigravity"),
                 task("c", ("docs",), "antigravity")]
        self.assertEqual(ready_candidates(tasks, {"codex", "antigravity"}), ["a", "c"])

    def test_dependency_and_provider_unavailable(self):
        tasks = [task("a", status="running"), task("b", ("docs",), "antigravity", ("a",))]
        self.assertEqual(ready_candidates(tasks, {"antigravity"}), [])
        tasks[0] = task("a", status="done")
        self.assertEqual(ready_candidates(tasks, {"antigravity"}), ["b"])
        self.assertEqual(ready_candidates(tasks, set()), [])

    def test_duplicate_missing_and_cycle_rejected(self):
        for tasks in ([task("a"), task("a")], [task("a", deps=("missing",))],
                      [task("a", deps=("b",)), task("b", deps=("a",))]):
            with self.assertRaises(ValueError):
                ready_candidates(tasks, {"codex"})

    def test_unsafe_paths_rejected(self):
        for value in ("../x", "C:\\x", "/root", "src/../../a", "file:stream", "."):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalized_path(value)


if __name__ == "__main__":
    unittest.main()
