"""Deterministic planning only: these functions never run a provider."""
from dataclasses import dataclass
from pathlib import PureWindowsPath
import posixpath


@dataclass(frozen=True)
class Task:
    id: str
    project_id: str
    provider: str
    dependencies: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    status: str = "planned"


def normalized_path(value: str) -> str:
    """Reject unsafe lexical paths. This is not a filesystem sandbox."""
    if not value or "\x00" in value or ":" in value:
        raise ValueError("invalid path")
    if PureWindowsPath(value).is_absolute() or value.startswith(("/", "\\")):
        raise ValueError("absolute path")
    parts = value.replace("\\", "/").split("/")
    if any(part == ".." for part in parts):
        raise ValueError("parent traversal")
    normalized = posixpath.normpath(value.replace("\\", "/"))
    if normalized in (".", ""):
        raise ValueError("empty path")
    return normalized.casefold()


def scopes_overlap(left: Task, right: Task) -> bool:
    if left.project_id != right.project_id:
        return False
    for a in map(normalized_path, left.allowed_paths):
        for b in map(normalized_path, right.allowed_paths):
            if a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                return True
    return False


def ready_candidates(tasks: list[Task], available: set[str]) -> list[str]:
    """Return possible tasks in stable order; no leases or execution implied."""
    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("duplicate task id")
    if any(not t.allowed_paths for t in tasks):
        raise ValueError("task requires a scope")
    for task in tasks:
        for path in task.allowed_paths:
            normalized_path(path)
        if any(dep not in by_id for dep in task.dependencies):
            raise ValueError("unknown dependency")

    visiting, visited = set(), set()

    def visit(key):
        if key in visiting:
            raise ValueError("dependency cycle")
        if key not in visited:
            visiting.add(key)
            for dependency in by_id[key].dependencies:
                visit(dependency)
            visiting.remove(key)
            visited.add(key)

    for key in by_id:
        visit(key)

    running = [t for t in tasks if t.status in {"leased", "running"}]
    selected = []
    for task in sorted(tasks, key=lambda t: t.id):
        if task.status != "planned" or task.provider not in available:
            continue
        if not all(by_id[d].status == "done" for d in task.dependencies):
            continue
        if any(scopes_overlap(task, other) for other in running + selected):
            continue
        if any(task.provider == other.provider for other in running + selected):
            continue
        selected.append(task)
    return [task.id for task in selected]
