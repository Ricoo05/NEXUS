"""Read-only provider CLI discovery; never invokes a model or exposes output."""
from pathlib import Path
import shutil
import subprocess


def discover(provider: str, local_tools: Path | None = None) -> dict:
    if provider not in {"codex", "antigravity"}:
        raise ValueError("unknown provider")
    if provider == "codex":
        executable = shutil.which("codex")
        auth_args = ["login", "status"]
    else:
        candidate = (local_tools / "agy.exe") if local_tools is not None else None
        executable = str(candidate) if candidate is not None and candidate.is_file() else shutil.which("agy")
        auth_args = ["login", "--status"]
    result = {"id": provider, "installed": bool(executable), "authentication": "unknown",
              "quota": "unknown", "billing": "unknown", "version": "unknown"}
    if not executable:
        return result
    try:
        version = subprocess.run([executable, "--version"], capture_output=True, text=True,
                                 timeout=10, stdin=subprocess.DEVNULL, check=False)
        if version.returncode == 0:
            # Limit output: never surface arbitrary provider CLI output as a version.
            import re
            match = re.search(r"\b\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?\b", version.stdout)
            if match:
                result["version"] = match.group(0)
        auth = subprocess.run([executable, *auth_args], capture_output=True, text=True,
                              timeout=10, stdin=subprocess.DEVNULL, check=False)
        output = (auth.stdout + "\n" + auth.stderr).casefold()
        if "not logged in" in output or "not signed in" in output:
            result["authentication"] = "signed_out"
        elif auth.returncode == 0 and ("logged in" in output or "signed in" in output):
            result["authentication"] = "signed_in"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return result
