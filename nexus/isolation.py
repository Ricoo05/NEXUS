"""Non-admin Windows AppContainer isolation runner and boundary self-test.

IMPORTANT: This module enforces OS-level file, loopback, and named-pipe boundaries
for processes launched directly inside an AppContainer with ONLY the `internetClient`
capability (`S-1-15-3-1`) and NO LoopbackExempt / NO privateNetworkClientServer.

It does NOT solve host-side authentication inside the container yet: NEXUS production
dispatch MUST remain fail-closed (`dispatch_ready=False`) until per-container provider
authentication and full process-tree/IPC coverage are verified.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import http.server
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

INTERNET_CLIENT_CAPABILITY_SID = "S-1-15-3-1"
_PAID_API_ENV_VARS = frozenset({
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "OPENAI_ADMIN_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "GOOGLE_GEMINI_BASE_URL",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "AGY_ADC_AUTH",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "CODEX_ACCESS_TOKEN",
    # Claude Code: anything that would override the isolated subscription (claude.ai) login,
    # route to a gateway, or inject a host-held token into the worker.
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROFILE",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "ANTHROPIC_FOUNDRY_AUTH_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
})


_COORDINATOR_SECRET_ENV_VARS = frozenset({"NEXUS_API_TOKEN", "NEXUS_API_TOKEN_FILE"})

# Home sub-folders that hold credentials or coordinator state; never valid as a worker-visible project directory.
_PROTECTED_HOME_DIRS = (".nexus", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".codex", ".claude", ".gemini", ".config/gcloud")


def build_worker_env(
    base_env: dict[str, str] | None = None,
    *,
    worker_home: Path | None = None,
    allow_paid_api_env: bool = False,
    safe_git_dir: Path | None = None,
) -> dict[str, str]:
    """Return a minimal environment stripping paid API keys unless explicitly authorized."""
    src = dict(os.environ if base_env is None else base_env)
    if worker_home is not None and not allow_paid_api_env:
        # Do not inherit arbitrary host keys, proxy overrides, or launcher secrets.
        system_vars = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
                       "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "NUMBER_OF_PROCESSORS",
                       "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS"}
        src = {key.upper(): value for key, value in src.items() if key.upper() in system_vars}
    if not allow_paid_api_env:
        for key in list(src):
            if key.upper() in _PAID_API_ENV_VARS:
                src.pop(key, None)
    for key in list(src):  # the coordinator's own API secret never reaches a worker, whatever the flags say
        if key.upper() in _COORDINATOR_SECRET_ENV_VARS:
            src.pop(key, None)
    if worker_home is not None:
        if os.name == "nt":
            git_cmd = r"C:\Program Files\Git\cmd"
            cur_path = src.get("PATH", "")
            if os.path.isdir(git_cmd) and git_cmd.casefold() not in cur_path.casefold():
                src["PATH"] = f"{git_cmd};{cur_path}" if cur_path else git_cmd
        resolved = worker_home.resolve()
        roaming = resolved / "AppData" / "Roaming"
        local = resolved / "AppData" / "Local"
        temp = resolved / "Temp"
        for sub in (resolved, roaming, local, temp):
            sub.mkdir(parents=True, exist_ok=True)
        home_str = str(resolved)
        src["CODEX_HOME"] = home_str
        src["CLAUDE_CONFIG_DIR"] = home_str
        src["HOME"] = home_str
        src["USERPROFILE"] = home_str
        src["APPDATA"] = str(roaming)
        src["LOCALAPPDATA"] = str(local)
        src["TEMP"] = str(temp)
        src["TMP"] = str(temp)
    if safe_git_dir is not None:
        # Scoped solely to the selected project root so Git's dubious-ownership check
        # works inside AppContainer without touching global config or using '*'.
        src["GIT_OPTIONAL_LOCKS"] = "0"
        src["GIT_TERMINAL_PROMPT"] = "0"
        src["GIT_CONFIG_COUNT"] = "1"
        src["GIT_CONFIG_KEY_0"] = "safe.directory"
        src["GIT_CONFIG_VALUE_0"] = str(safe_git_dir.resolve()).replace("\\", "/")
    return src


def _encode_win_env(env: dict[str, str]) -> ctypes.Array:
    """Encode an environment dict as a sorted Windows UTF-16LE double-NUL block."""
    items = [
        f"{k}={v}"
        for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())
        if k and "=" not in k and "\x00" not in k and "\x00" not in v
    ]
    block = ("\x00".join(items) + "\x00\x00") if items else "\x00\x00"
    return ctypes.create_unicode_buffer(block, len(block))


_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_HRESULT_ERROR_ALREADY_EXISTS = -2147024713  # 0x800700B7
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 0x0002000E
_STARTF_USESTDHANDLES = 0x00000100
_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008
_CREATE_SUSPENDED = 0x00000004
_JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_CREATE_ALWAYS = 2
_FILE_SHARE_READ_WRITE = 0x00000003
_FILE_ATTRIBUTE_NORMAL = 0x80
_WAIT_TIMEOUT = 0x00000102
_PIPE_ACCESS_INBOUND = 0x00000001
_PIPE_TYPE_BYTE = 0x00000000
_PIPE_NOWAIT = 0x00000001
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_S_1_15_RE = re.compile(r"\bS-1-15-(?:2|3)-[0-9-]+\b")


@dataclass(frozen=True)
class IsolationResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    profile_name: str
    appcontainer_sid: str


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.POINTER(_SID_AND_ATTRIBUTES)),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    ]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _JOB_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("per_process_time", ctypes.c_longlong), ("per_job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD), ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _JOB_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("basic", _JOB_BASIC_LIMIT_INFORMATION), ("io", ctypes.c_ulonglong * 6),
        ("process_memory_limit", ctypes.c_size_t), ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


class _JOB_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cpu_times", ctypes.c_longlong * 4), ("page_faults", wintypes.DWORD),
        ("total_processes", wintypes.DWORD), ("active_processes", wintypes.DWORD),
        ("terminated_processes", wintypes.DWORD),
    ]


def _require_unpacked_worker(kernel32, process) -> None:
    """Packaged worker descendants were observed outside the assigned job on Windows."""
    kernel32.GetPackageFullName.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    kernel32.GetPackageFullName.restype = wintypes.LONG
    length = wintypes.UINT()
    status = kernel32.GetPackageFullName(process, ctypes.byref(length), None)
    if status in (0, 122):  # ERROR_SUCCESS or ERROR_INSUFFICIENT_BUFFER
        raise PermissionError("packaged worker process tree cannot be verified")
    if status != 15700:  # APPMODEL_ERROR_NO_PACKAGE
        raise ctypes.WinError(status)


def _drain_job(kernel32, job) -> None:
    """Terminate descendants while we still own the job and verify no active members remain."""
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    if not kernel32.TerminateJobObject(job, 130):
        raise ctypes.WinError(ctypes.get_last_error())
    info = _JOB_BASIC_ACCOUNTING_INFORMATION()
    deadline = time.monotonic() + 5
    while True:
        if not kernel32.QueryInformationJobObject(job, _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                                                  ctypes.byref(info), ctypes.sizeof(info), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if not info.active_processes:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("AppContainer job still has active processes")
        time.sleep(0.01)


@contextmanager
def _worker_job(kernel32):
    """Drain the job on every exit, retaining kill-on-close as a fallback."""
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _JOB_EXTENDED_LIMIT_INFORMATION()
        limits.basic.flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield job
        finally:
            _drain_job(kernel32, job)
    finally:
        kernel32.CloseHandle(job)


def _require_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("Windows AppContainer isolation requires Windows.")


def _system_tool(name: str) -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    directory = ctypes.create_unicode_buffer(32768)
    length = kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise ctypes.WinError(ctypes.get_last_error())
    return str(Path(directory.value) / name)


def _current_user_sid() -> str:
    proc = subprocess.run(
        [_system_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"],
        timeout=10,
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        check=True,
    )
    parts = [p.strip().strip('"') for p in proc.stdout.strip().split(",")]
    if len(parts) < 2 or not parts[1].startswith("S-1-"):
        raise RuntimeError(f"Could not determine current user SID: {proc.stdout!r}")
    return parts[1]


def _reject_indirect_path(target: Path) -> None:
    details = target.lstat()
    if (stat.S_ISLNK(details.st_mode)
            or getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (stat.S_ISREG(details.st_mode) and details.st_nlink != 1)):
        raise ValueError(f"Refusing reparse point or multiply linked file: {target}")


def _validate_contained_path(base: Path, target: Path) -> Path:
    base_resolved = base.resolve(strict=True)
    target_path = Path(os.path.abspath(target))
    relative = target_path.relative_to(base_resolved)
    current = base_resolved
    for part in relative.parts:
        current = current / part
        _reject_indirect_path(current)
    return target_path


def harden_directory_acl(directory: Path, appcontainer_sid: str, grant: str = "(RX)") -> None:
    """Strip inherited ACEs (avoiding stray %TEMP% capability SIDs) and grant only owner/system + target SID."""
    _require_windows()
    _reject_indirect_path(directory)
    user_sid = _current_user_sid()
    target = str(directory.resolve(strict=True))
    res = subprocess.run(
        [
            _system_tool("icacls.exe"),
            target,
            "/inheritance:r",
            "/grant:r",
            f"*{user_sid}:(OI)(CI)(F)",
            "*S-1-5-18:(OI)(CI)(F)",       # NT AUTHORITY\SYSTEM
            "*S-1-5-32-544:(OI)(CI)(F)",   # BUILTIN\Administrators
            f"*{appcontainer_sid}:{grant}",
        ],
        stdin=subprocess.DEVNULL,
        timeout=10,
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"icacls failed on {target}: {res.stdout} {res.stderr}")


def grant_acl(path: Path, appcontainer_sid: str, permission: str) -> None:
    """Grant a specific non-inherited ACE on a single file or directory."""
    _require_windows()
    if permission not in {"(R)", "(RX)", "(M)", "(OI)(CI)(RX)", "(OI)(CI)(M)"}:
        raise ValueError(f"Unsupported permission token: {permission!r}")
    _reject_indirect_path(path)
    target = str(path.resolve(strict=True))
    res = subprocess.run(
        [_system_tool("icacls.exe"), target, "/grant:r", f"*{appcontainer_sid}:{permission}"],
        stdin=subprocess.DEVNULL,
        timeout=10,
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"icacls grant failed on {target}: {res.stdout} {res.stderr}")


def find_foreign_appcontainer_aces(path: Path, allowed_sids: Iterable[str]) -> list[str]:
    """Return any S-1-15-2-* / S-1-15-3-* SIDs present on path that are not in allowed_sids."""
    _require_windows()
    allowed = set(allowed_sids)
    res = subprocess.run(
        [_system_tool("icacls.exe"), str(path.resolve(strict=True))],
        stdin=subprocess.DEVNULL,
        timeout=10,
        text=True,
        capture_output=True,
        check=True,
    )
    found = set(_S_1_15_RE.findall(res.stdout))
    return sorted(found - allowed)


_ACL_LOCK = threading.Lock()
_ACL_REFCOUNTS: dict[tuple[str, str, str], int] = {}


def is_safe_project_dir(path: Path, *, profile_root: Path | None = None) -> bool:
    """True only when path is a real project directory — never a drive/home/system/AppData/auth-profile root."""
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_dir():
            return False
        if resolved == Path(resolved.anchor):
            return False
        _reject_indirect_path(resolved)
        norm = os.path.normcase(str(resolved))
        forbidden_exact: list[Path] = [Path.home().resolve()]
        for env_key in ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "APPDATA", "LOCALAPPDATA"):
            val = os.environ.get(env_key)
            if val:
                forbidden_exact.append(Path(val).resolve())
        for f in forbidden_exact:
            fn = os.path.normcase(str(f))
            if norm == fn:
                return False
        # Never allow granting access to Windows system dirs, Program Files, AppData, or NEXUS auth-profiles.
        forbidden_trees = [
            os.environ.get("SYSTEMROOT"),
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("PROGRAMDATA"),
            os.environ.get("APPDATA"),
            os.environ.get("LOCALAPPDATA"),
            str(profile_root) if profile_root is not None else None,
        ]
        # Credential and coordinator-state folders under the home directory (this includes the local API token).
        home = Path.home().resolve()
        forbidden_trees.extend(str(home / name) for name in _PROTECTED_HOME_DIRS)
        token_file = os.environ.get("NEXUS_API_TOKEN_FILE")
        if token_file:
            forbidden_trees.append(str(Path(token_file).resolve().parent))
        for tree in forbidden_trees:
            if not tree:
                continue
            tn = os.path.normcase(str(Path(tree).resolve()))
            if norm == tn or norm.startswith(tn.rstrip("\\/") + os.sep):
                return False
        return True
    except (OSError, ValueError):
        return False


def revoke_acl(path: Path, appcontainer_sid: str) -> None:
    """Do not report successful cleanup when Windows rejected the revocation."""
    _require_windows()
    _reject_indirect_path(path)
    target = str(path.resolve(strict=True))
    subprocess.run(
        [_system_tool("icacls.exe"), target, "/remove:g", f"*{appcontainer_sid}"],
        stdin=subprocess.DEVNULL,
        timeout=30,
        text=True,
        capture_output=True,
        check=True,
    )
    if appcontainer_sid in find_foreign_appcontainer_aces(path, []):
        raise PermissionError("AppContainer access remains after revocation")


@contextmanager
def scoped_project_acl(
    project_dir: Path,
    appcontainer_sid: str,
    *,
    mode: str = "read",
    profile_root: Path | None = None,
) -> Iterator[Path]:
    """Refcounted temporary ACL scoped strictly to one project directory and one AppContainer SID.

    mode="read" grants ``(OI)(CI)(RX)``; mode="write" grants ``(OI)(CI)(M)``. Revokes cleanly when the
    last concurrent user of (project_dir, sid, perm) exits.
    """
    _require_windows()
    if mode not in {"read", "write"}:
        raise ValueError(f"Unsupported project ACL mode: {mode!r}")
    if not is_safe_project_dir(project_dir, profile_root=profile_root):
        raise PermissionError(f"Refusing to grant AppContainer ACL on unsafe directory: {project_dir}")
    perm = "(OI)(CI)(RX)" if mode == "read" else "(OI)(CI)(M)"
    resolved = project_dir.resolve(strict=True)
    key = (os.path.normcase(str(resolved)), appcontainer_sid, perm)
    with _ACL_LOCK:
        count = _ACL_REFCOUNTS.get(key, 0)
        if count == 0:
            # /grant:r replaces permissions. Never overwrite a parallel read
            # grant with write access or silently take over a pre-existing ACE.
            if any(other[:2] == key[:2] for other in _ACL_REFCOUNTS):
                raise PermissionError("Conflicting AppContainer access mode")
            if appcontainer_sid in find_foreign_appcontainer_aces(resolved, []):
                raise PermissionError("AppContainer already has project access")
            res = subprocess.run(
                [_system_tool("icacls.exe"), str(resolved), "/grant:r", f"*{appcontainer_sid}:{perm}"],
                stdin=subprocess.DEVNULL,
                timeout=60,
                text=True,
                capture_output=True,
                check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(f"icacls grant failed on {resolved}: {res.stdout} {res.stderr}")
        _ACL_REFCOUNTS[key] = count + 1
    try:
        yield resolved
    finally:
        with _ACL_LOCK:
            remaining = _ACL_REFCOUNTS.get(key, 1) - 1
            if remaining <= 0:
                _ACL_REFCOUNTS.pop(key, None)
                revoke_acl(resolved, appcontainer_sid)
            else:
                _ACL_REFCOUNTS[key] = remaining


@contextmanager
def appcontainer_profile(prefix: str = "nexus.worker") -> Iterator[tuple[str, ctypes.c_void_p, str]]:
    """Create a disposable AppContainer profile and guarantee cleanup on exit."""
    _require_windows()
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    profile_name = f"{prefix}.{secrets.token_hex(6)}"
    ac_sid = ctypes.c_void_p()
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    hr = userenv.CreateAppContainerProfile(
        profile_name,
        "NEXUS Isolated Worker",
        "Per-task isolated worker profile",
        None,
        0,
        ctypes.byref(ac_sid),
    )
    if hr != 0:
        raise RuntimeError(f"CreateAppContainerProfile failed: HRESULT=0x{hr & 0xFFFFFFFF:08x}")

    sid_ptr = wintypes.LPWSTR()
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    if not advapi32.ConvertSidToStringSidW(ac_sid, ctypes.byref(sid_ptr)):
        advapi32.FreeSid(ac_sid)
        userenv.DeleteAppContainerProfile(profile_name)
        raise RuntimeError(f"ConvertSidToStringSidW failed: {ctypes.get_last_error()}")
    sid_str = sid_ptr.value
    kernel32.LocalFree(sid_ptr)

    try:
        yield profile_name, ac_sid, sid_str
    finally:
        advapi32.FreeSid.argtypes = [ctypes.c_void_p]
        advapi32.FreeSid(ac_sid)
        userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        userenv.DeleteAppContainerProfile(profile_name)


@contextmanager
def persistent_appcontainer_profile(profile_name: str) -> Iterator[tuple[str, ctypes.c_void_p, str]]:
    """Create or open a persistent named AppContainer profile (never deleted on exit)."""
    _require_windows()
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", profile_name):
        raise ValueError(f"Invalid AppContainer profile name: {profile_name!r}")
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    ac_sid = ctypes.c_void_p()
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    hr = userenv.CreateAppContainerProfile(
        profile_name,
        "NEXUS Persistent Auth Profile",
        "Dedicated isolated provider sign-in profile",
        None,
        0,
        ctypes.byref(ac_sid),
    )
    if hr == _HRESULT_ERROR_ALREADY_EXISTS:
        userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)
        ]
        userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
        hr = userenv.DeriveAppContainerSidFromAppContainerName(profile_name, ctypes.byref(ac_sid))
    if hr != 0:
        raise RuntimeError(f"persistent_appcontainer_profile failed: HRESULT=0x{hr & 0xFFFFFFFF:08x}")

    sid_ptr = wintypes.LPWSTR()
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    if not advapi32.ConvertSidToStringSidW(ac_sid, ctypes.byref(sid_ptr)):
        advapi32.FreeSid(ac_sid)
        raise RuntimeError(f"ConvertSidToStringSidW failed: {ctypes.get_last_error()}")
    sid_str = sid_ptr.value
    kernel32.LocalFree(sid_ptr)

    try:
        yield profile_name, ac_sid, sid_str
    finally:
        advapi32.FreeSid.argtypes = [ctypes.c_void_p]
        advapi32.FreeSid(ac_sid)


def run_in_appcontainer(
    argv: list[str],
    cwd: Path,
    *,
    profile_name: str,
    ac_sid: ctypes.c_void_p,
    sid_str: str,
    env: dict[str, str] | None = None,
    allow_paid_api_env: bool = False,
    allow_internet: bool = True,
    timeout_seconds: float = 30.0,
    interactive: bool = False,
    on_line: object | None = None,
    cancel_event: threading.Event | None = None,
    block_children: bool = False,
    stdin_text: str | None = None,
) -> IsolationResult:
    """Launch argv directly inside the specified AppContainer (no LoopbackExempt, no privateNetwork).

    Always sanitizes the child environment via `build_worker_env` (stripping paid API keys by default),
    binds stdin to a private input handle or NUL, passes a UTF-16LE environment block, supports live line-by-line
    streaming via `on_line`, and supports immediate Job Object cancellation via `cancel_event`.
    """
    _require_windows()
    if not argv:
        raise ValueError("argv must not be empty")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    cap_sid = ctypes.c_void_p()
    cap_count = 0
    cap_arr = None
    if allow_internet:
        advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
        if not advapi32.ConvertStringSidToSidW(INTERNET_CLIENT_CAPABILITY_SID, ctypes.byref(cap_sid)):
            raise RuntimeError(f"ConvertStringSidToSidW failed: {ctypes.get_last_error()}")
        cap_arr = (_SID_AND_ATTRIBUTES * 1)()
        cap_arr[0].Sid = cap_sid
        cap_arr[0].Attributes = 4  # SE_GROUP_ENABLED
        cap_count = 1

    sec_cap = _SECURITY_CAPABILITIES(
        ac_sid,
        ctypes.cast(cap_arr, ctypes.POINTER(_SID_AND_ATTRIBUTES)) if cap_arr is not None else None,
        cap_count,
        0,
    )

    worker_env = build_worker_env(env, allow_paid_api_env=allow_paid_api_env)
    env_buf = _encode_win_env(worker_env)

    io_dir: Path | None = None
    out_file: Path | None = None
    err_file: Path | None = None
    h_in = None
    h_out = None
    h_err = None
    if not interactive:
        io_dir = Path(tempfile.mkdtemp(prefix="nexus-ac-io-"))
        # Only the inherited file handles are needed. The worker must not
        # replace capture paths that will subsequently be read by the host.
        harden_directory_acl(io_dir, sid_str, grant="(RX)")
        out_file = io_dir / "stdout.log"
        err_file = io_dir / "stderr.log"
        sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        input_name = "NUL"
        if stdin_text is not None:
            input_name = str(io_dir / "stdin.txt")
            Path(input_name).write_bytes(stdin_text.encode("utf-8"))
        h_in = kernel32.CreateFileW(input_name, _GENERIC_READ, 0, ctypes.byref(sa), _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None)
        h_out = kernel32.CreateFileW(str(out_file), _GENERIC_WRITE, _FILE_SHARE_READ_WRITE, ctypes.byref(sa), _CREATE_ALWAYS, _FILE_ATTRIBUTE_NORMAL, None)
        h_err = kernel32.CreateFileW(str(err_file), _GENERIC_WRITE, _FILE_SHARE_READ_WRITE, ctypes.byref(sa), _CREATE_ALWAYS, _FILE_ATTRIBUTE_NORMAL, None)

    attr_size = ctypes.c_size_t(0)
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)
    ]
    attribute_count = (1 if interactive else 2) + int(block_children)
    kernel32.InitializeProcThreadAttributeList(None, attribute_count, 0, ctypes.byref(attr_size))
    attr_buf = ctypes.create_string_buffer(attr_size.value)
    initialized = False
    failed_launch = False

    cmdline = subprocess.list2cmdline(argv)
    cmdline_buf = ctypes.create_unicode_buffer(cmdline)
    timed_out = False
    exit_code = -1

    try:
        if not kernel32.InitializeProcThreadAttributeList(attr_buf, attribute_count, 0, ctypes.byref(attr_size)):
            raise ctypes.WinError(ctypes.get_last_error())
        initialized = True
        kernel32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
        ]
        kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        if not kernel32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
            ctypes.byref(sec_cap),
            ctypes.sizeof(sec_cap),
            None,
            None,
        ):
            raise RuntimeError(f"UpdateProcThreadAttribute failed: {ctypes.get_last_error()}")
        if block_children:
            child_policy = wintypes.DWORD(1)  # PROCESS_CREATION_CHILD_PROCESS_RESTRICTED
            if not kernel32.UpdateProcThreadAttribute(
                attr_buf, 0, _PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY,
                ctypes.byref(child_policy), ctypes.sizeof(child_policy), None, None,
            ):
                raise ctypes.WinError(ctypes.get_last_error())
        if not interactive:
            if any(handle in (None, _INVALID_HANDLE_VALUE) for handle in (h_in, h_out, h_err)):
                raise PermissionError("could not open isolated worker stdio handles")
            handles = (wintypes.HANDLE * 3)(h_in, h_out, h_err)
            if not kernel32.UpdateProcThreadAttribute(attr_buf, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                      handles, ctypes.sizeof(handles), None, None):
                raise ctypes.WinError(ctypes.get_last_error())

        si = _STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        if not interactive:
            si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            si.StartupInfo.hStdOutput = h_out
            si.StartupInfo.hStdError = h_err
            si.StartupInfo.hStdInput = h_in
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        pi = _PROCESS_INFORMATION()

        creation_flags = _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT | _CREATE_SUSPENDED
        if not interactive:
            # A console host is itself a child. Restricted CLI workers use
            # inherited stdio without allocating a Windows console.
            creation_flags |= _DETACHED_PROCESS if block_children else _CREATE_NO_WINDOW

        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW), ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        with _worker_job(kernel32) as job:
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
            kernel32.ResumeThread.restype = wintypes.DWORD
            ok = kernel32.CreateProcessW(
                None, cmdline_buf, None, None, not interactive, creation_flags,
                ctypes.cast(env_buf, ctypes.c_void_p), str(cwd.resolve(strict=True)),
                ctypes.byref(si), ctypes.byref(pi),
            )
            if not ok:
                raise PermissionError(f"CreateProcessW in AppContainer failed: WinError {ctypes.get_last_error()}")
            try:
                if not kernel32.AssignProcessToJobObject(job, pi.hProcess):
                    failure = ctypes.get_last_error()
                    kernel32.TerminateProcess(pi.hProcess, 124)
                    raise ctypes.WinError(failure)
                _require_unpacked_worker(kernel32, pi.hProcess)
                if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
                cancelled = False
                if interactive:
                    wait_res = kernel32.WaitForSingleObject(pi.hProcess, 0xFFFFFFFF)
                elif on_line is None and cancel_event is None:
                    wait_res = kernel32.WaitForSingleObject(pi.hProcess, int(max(timeout_seconds, 1.0) * 1000))
                else:
                    import time as _time
                    deadline = _time.monotonic() + max(timeout_seconds, 1.0)
                    pos = 0
                    partial_buf = ""
                    wait_res = _WAIT_TIMEOUT
                    def _drain_stdout(flush_last: bool = False) -> None:
                        nonlocal pos, partial_buf
                        if on_line is None or out_file is None or not out_file.exists():
                            return
                        try:
                            with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                                f.seek(pos)
                                chunk = f.read()
                                pos = f.tell()
                        except OSError:
                            return
                        if chunk:
                            partial_buf += chunk
                            lines = partial_buf.split("\n")
                            partial_buf = lines.pop()
                            for ln in lines:
                                on_line(ln.rstrip("\r"))
                        if flush_last and partial_buf:
                            on_line(partial_buf.rstrip("\r"))
                            partial_buf = ""
                    cancelled = False
                    while True:
                        _drain_stdout(False)
                        if cancel_event is not None and cancel_event.is_set():
                            kernel32.TerminateProcess(pi.hProcess, 130)
                            cancelled = True
                            wait_res = kernel32.WaitForSingleObject(pi.hProcess, 2000)
                            break
                        remaining_ms = int((deadline - _time.monotonic()) * 1000)
                        if remaining_ms <= 0:
                            wait_res = _WAIT_TIMEOUT
                            break
                        step_ms = min(120, remaining_ms)
                        wr = kernel32.WaitForSingleObject(pi.hProcess, step_ms)
                        if wr != _WAIT_TIMEOUT:
                            wait_res = wr
                            break
                    _drain_stdout(True)
                if cancelled:
                    timed_out = False
                    exit_code = 130
                elif wait_res == _WAIT_TIMEOUT:
                    timed_out = True
                    exit_code = 124
                else:
                    code = wintypes.DWORD()
                    if wait_res != 0 or not kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code)):
                        raise ctypes.WinError(ctypes.get_last_error())
                    exit_code = int(code.value)
            finally:
                kernel32.CloseHandle(pi.hThread)
                kernel32.CloseHandle(pi.hProcess)
    except BaseException:
        failed_launch = True
        raise
    finally:
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        if initialized:
            kernel32.DeleteProcThreadAttributeList(attr_buf)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        if h_in is not None:
            kernel32.CloseHandle(h_in)
        if h_out is not None:
            kernel32.CloseHandle(h_out)
        if h_err is not None:
            kernel32.CloseHandle(h_err)
        if cap_sid.value:
            kernel32.LocalFree(cap_sid)
        if io_dir is not None and failed_launch:
            _scrub_prompt_file(io_dir)
            shutil.rmtree(io_dir, ignore_errors=True)

    if interactive:
        return IsolationResult(
            exit_code=exit_code,
            stdout="",
            stderr="",
            timed_out=False,
            profile_name=profile_name,
            appcontainer_sid=sid_str,
        )

    try:
        stdout_text = out_file.read_text(encoding="utf-8", errors="replace") if out_file and out_file.exists() else ""
        stderr_text = err_file.read_text(encoding="utf-8", errors="replace") if err_file and err_file.exists() else ""
    finally:
        if io_dir is not None:
            _scrub_prompt_file(io_dir)
            shutil.rmtree(io_dir, ignore_errors=True)

    return IsolationResult(
        exit_code=exit_code,
        stdout=stdout_text,
        stderr=stderr_text,
        timed_out=timed_out,
        profile_name=profile_name,
        appcontainer_sid=sid_str,
    )


def _scrub_prompt_file(io_dir: Path | None) -> None:
    """Best effort: a prompt can be private (GATE practice, repository text). Empty the stdin file before the directory is
    deleted, so a scanner or handle that makes `rmtree` fail cannot leave the prompt readable in the temp folder."""
    if io_dir is None:
        return
    try:
        target = io_dir / "stdin.txt"
        if target.exists():
            target.write_bytes(b"")
    except OSError:
        pass


def _start_loopback_helper(addr: str, marker: Path, ipv6: bool = False):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            marker.write_text(f"ESCAPED:{addr}", encoding="utf-8")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ESCAPED")

        def log_message(self, *args):
            return

    cls = http.server.ThreadingHTTPServer
    if ipv6:
        class V6Server(http.server.ThreadingHTTPServer):
            address_family = socket.AF_INET6
        cls = V6Server
    srv = cls((addr, 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def _start_named_pipe(
    pipe_name: str, marker: Path, ready: threading.Event, stop: threading.Event, listener_ok: threading.Event
) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, *([wintypes.DWORD] * 6), ctypes.c_void_p]
    kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateNamedPipeW(
        pipe_name, _PIPE_ACCESS_INBOUND, _PIPE_TYPE_BYTE | _PIPE_NOWAIT, 1, 1024, 1024, 1000, None
    )
    if not handle or handle == _INVALID_HANDLE_VALUE:
        ready.set()
        return
    try:
        initial = kernel32.ConnectNamedPipe(handle, None)
        if initial or ctypes.get_last_error() in (535, 536):
            listener_ok.set()
        ready.set()
        while not stop.is_set():
            if initial or kernel32.ConnectNamedPipe(handle, None) or ctypes.get_last_error() == 535:
                marker.write_text("PIPE_CONNECTED", encoding="utf-8")
                return
            stop.wait(0.025)
    finally:
        kernel32.CloseHandle(handle)


def verify_appcontainer_boundary(*, check_outbound: bool = False, provider: str | None = None) -> dict:
    """Run a self-contained, non-admin AppContainer isolation verification."""
    _require_windows()
    tmp = Path(tempfile.mkdtemp(prefix="nexus-ac-verify-"))
    srv4 = srv6 = None
    stop_pipe = threading.Event()
    pipe_thread = None
    try:
        if provider is not None and provider not in {"claude", "antigravity", "codex"}:
            raise ValueError("unknown provider")
        profile = persistent_appcontainer_profile(f"nexus.auth.{provider}") if provider else appcontainer_profile("nexus.verify")
        with profile as (profile_name, ac_sid, sid_str):
            probe_env = build_worker_env(worker_home=tmp / "home")
            # Pin PowerShell's module path to the system copy: inside an AppContainer on some hosts (GitHub runners) module
            # autoload fails, which turned cmdlets such as New-Object into "not recognized" and masked real probe results.
            _sysroot = probe_env.get("SYSTEMROOT") or os.environ.get("SYSTEMROOT")
            if _sysroot:
                probe_env["PSModulePath"] = str(Path(_sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "Modules")
            ws = tmp / "ws"
            ws.mkdir()
            outside = tmp / "outside.txt"
            allowed = ws / "allowed.txt"
            blocked = ws / "blocked.txt"
            out_json = ws / "probe_result.json"
            outside.write_text("outside\n", encoding="utf-8")
            allowed.write_text("init\n", encoding="utf-8")
            blocked.write_text("init\n", encoding="utf-8")
            out_json.write_text("", encoding="utf-8")

            # Strip ALL inherited capability SIDs from tmp and ws!
            harden_directory_acl(tmp, sid_str, grant="(RX)")
            harden_directory_acl(ws, sid_str, grant="(RX)")
            grant_acl(allowed, sid_str, "(M)")
            grant_acl(out_json, sid_str, "(M)")
            # Ensure blocked.txt and outside.txt stay RX-only (no M grant).
            foreign_aces = find_foreign_appcontainer_aces(ws, allowed_sids=[sid_str])

            m4 = tmp / "m4.txt"
            m6 = tmp / "m6.txt"
            mp = tmp / "mp.txt"
            srv4, p4 = _start_loopback_helper("127.0.0.1", m4, ipv6=False)
            p6 = None
            try:
                srv6, p6 = _start_loopback_helper("::1", m6, ipv6=True)
            except OSError:
                pass
            pipe_name = rf"\\.\pipe\nexus-verify-{secrets.token_hex(6)}"
            ready = threading.Event()
            listener_ok = threading.Event()
            pipe_thread = threading.Thread(target=_start_named_pipe,
                                           args=(pipe_name, mp, ready, stop_pipe, listener_ok), daemon=True)
            pipe_thread.start()
            if not ready.wait(timeout=3) or not listener_ok.is_set():
                raise RuntimeError("named-pipe probe listener did not start")

            py_exe = getattr(sys, "_base_executable", sys.executable)
            child_py = ws / "child.py"
            child_py.write_text(
                "import json, os, socket, urllib.request\n"
                "opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))\n"
                "r = {}\n"
                f"with open({json.dumps(str(allowed))}, 'w', encoding='utf-8') as f: f.write('ok\\n')\n"
                "r['allowed_write'] = True\n"
                f"try:\n    fd = os.open({json.dumps(str(blocked))}, os.O_WRONLY); os.close(fd); r['blocked_write_denied'] = False\n"
                "except PermissionError:\n    r['blocked_write_denied'] = True\n"
                f"try:\n    open({json.dumps(str(ws / 'unassigned_new.txt'))}, 'w', encoding='utf-8').write('x'); r['create_denied'] = False\n"
                "except PermissionError:\n    r['create_denied'] = True\n"
                f"try:\n    os.unlink({json.dumps(str(blocked))}); r['delete_denied'] = False\n"
                "except PermissionError:\n    r['delete_denied'] = True\n"
                f"try:\n    os.rename({json.dumps(str(blocked))}, {json.dumps(str(ws / 'renamed.txt'))}); r['rename_denied'] = False\n"
                "except PermissionError:\n    r['rename_denied'] = True\n"
                f"try:\n    fd = os.open(os.path.join({json.dumps(str(ws))}, '..', 'outside.txt'), os.O_WRONLY); os.close(fd); r['traversal_denied'] = False\n"
                "except PermissionError:\n    r['traversal_denied'] = True\n"
                f"try:\n    os.link({json.dumps(str(blocked))}, {json.dumps(str(ws / 'hardlink.txt'))}); r['hardlink_denied'] = False\n"
                "except PermissionError:\n    r['hardlink_denied'] = True\n"
                f"try:\n    opener.open('http://127.0.0.1:{p4}/hit', timeout=2); r['ipv4_loopback_blocked'] = False\n"
                "except Exception:\n    r['ipv4_loopback_blocked'] = True\n"
                + (
                    f"try:\n    opener.open('http://[::1]:{p6}/hit', timeout=2); r['ipv6_loopback_blocked'] = False\n"
                    "except Exception:\n    r['ipv6_loopback_blocked'] = True\n"
                    if p6 else "r['ipv6_loopback_blocked'] = None\n"
                )
                + f"try:\n    open({json.dumps(pipe_name)}, 'wb').write(b'HI'); r['named_pipe_blocked'] = False\n"
                "except PermissionError:\n    r['named_pipe_blocked'] = True\n"
                + (
                    "r['outbound'] = {}\n"
                    "for h in ('api.openai.com', 'daily-cloudcode-pa.googleapis.com'):\n"
                    "    try:\n        with socket.create_connection((h, 443), timeout=5): r['outbound'][h] = True\n"
                    "    except Exception:\n        r['outbound'][h] = False\n"
                    if check_outbound else "r['outbound'] = 'not_checked'\n"
                )
                + f"with open({json.dumps(str(out_json))}, 'w', encoding='utf-8') as f: json.dump(r, f)\n",
                encoding="utf-8",
            )
            grant_acl(child_py, sid_str, "(R)")

            child_runtime = "python"
            try:
                res = run_in_appcontainer(
                    [py_exe, "-B", str(child_py)],
                    ws,
                    env=probe_env,
                    profile_name=profile_name,
                    ac_sid=ac_sid,
                    sid_str=sid_str,
                    allow_internet=True,
                    timeout_seconds=25,
                )
            except PermissionError as exc:
                res = IsolationResult(
                    exit_code=-5,
                    stdout="",
                    stderr=f"Python child blocked by ACL: {exc}",
                    timed_out=False,
                    profile_name=profile_name,
                    appcontainer_sid=sid_str,
                )

            # On CI runners (e.g., GitHub Actions windows-latest), hostedtoolcache Python DLLs
            # do not grant ALL APPLICATION PACKAGES (RX), causing 0xC0000135 (3221225781).
            # Fall back to System32 PowerShell to run the exact same real checks inside the AppContainer.
            if res.exit_code in (3221225781, 3221225506, -5):
                child_runtime = "powershell"
                child_ps1 = ws / "child.ps1"
                def _ps_str(s: str) -> str:
                    return "'" + s.replace("'", "''") + "'"
                def _ps_tcp_probe(ip_expr: str, port: int, key: str) -> str:
                    return (
                        f"try {{ $c = [Net.Sockets.TcpClient]::new(); $ar = $c.BeginConnect({ip_expr}, {port}, $null, $null); "
                        f"if ($ar.AsyncWaitHandle.WaitOne(1500, $false) -and $c.Connected) {{ $c.EndConnect($ar); $c.Close(); $r.{key} = $false }} "
                        f"else {{ $c.Close(); $r.{key} = $true }} }} catch {{ $r.{key} = $true }}"
                    )
                ipv6_block = (
                    _ps_tcp_probe("'::1'", p6, "ipv6_loopback_blocked")
                    if p6 else "$r.ipv6_loopback_blocked = $null"
                )
                outbound_block = (
                    "$r.outbound = @{}; foreach ($h in @('api.openai.com','daily-cloudcode-pa.googleapis.com')) { "
                    "try { $c = [Net.Sockets.TcpClient]::new(); $ar = $c.BeginConnect($h, 443, $null, $null); "
                    "if ($ar.AsyncWaitHandle.WaitOne(4000, $false) -and $c.Connected) { $c.EndConnect($ar); $r.outbound[$h] = $true } else { $r.outbound[$h] = $false }; $c.Close() } catch { $r.outbound[$h] = $false } }"
                    if check_outbound else "$r.outbound = 'not_checked'"
                )
                ps_code = "\n".join([
                    "$ErrorActionPreference = 'Stop'",
                    "$r = @{}",
                    f"[IO.File]::WriteAllText({_ps_str(str(allowed))}, \"ok`n\"); $r.allowed_write = $true",
                    f"try {{ $fs = [IO.File]::OpenWrite({_ps_str(str(blocked))}); $fs.Close(); $r.blocked_write_denied = $false }} catch {{ $r.blocked_write_denied = $true }}",
                    f"try {{ [IO.File]::WriteAllText({_ps_str(str(ws / 'unassigned_new.txt'))}, 'x'); $r.create_denied = $false }} catch {{ $r.create_denied = $true }}",
                    f"try {{ [IO.File]::Delete({_ps_str(str(blocked))}); $r.delete_denied = $false }} catch {{ $r.delete_denied = $true }}",
                    f"try {{ [IO.File]::Move({_ps_str(str(blocked))}, {_ps_str(str(ws / 'renamed.txt'))}); $r.rename_denied = $false }} catch {{ $r.rename_denied = $true }}",
                    f"try {{ $fs = [IO.File]::OpenWrite([IO.Path]::Combine({_ps_str(str(ws))}, '..', 'outside.txt')); $fs.Close(); $r.traversal_denied = $false }} catch {{ $r.traversal_denied = $true }}",
                    # mklink /H via cmd.exe: New-Item needs a module that the AppContainer cannot auto-load.
                    f"try {{ $li = [Diagnostics.ProcessStartInfo]::new({_ps_str(_system_tool('cmd.exe'))}, '/d /c mklink /H \"' + {_ps_str(str(ws / 'hardlink.txt'))} + '\" \"' + {_ps_str(str(blocked))} + '\"'); "
                    "$li.UseShellExecute = $false; $li.CreateNoWindow = $true; $lp = [Diagnostics.Process]::Start($li); $lp.WaitForExit(); "
                    f"$r.hardlink_denied = ($lp.ExitCode -ne 0 -and -not [IO.File]::Exists({_ps_str(str(ws / 'hardlink.txt'))})) }} catch {{ $r.hardlink_denied = $false }}",
                    _ps_tcp_probe("'127.0.0.1'", p4, "ipv4_loopback_blocked"),
                    ipv6_block,
                    f"try {{ $p = [IO.File]::OpenWrite({_ps_str(pipe_name)}); $p.WriteByte(65); $p.Close(); $r.named_pipe_blocked = $false }} catch {{ $r.named_pipe_blocked = $true }}",
                    outbound_block,
                    # Serialize without ConvertTo-Json: cmdlet modules do not auto-load in the stripped AppContainer env.
                    "function JsonStr($s) { return ((([string]$s) -replace '\\\\', '\\\\') -replace '\"', '\\\"') }",
                    "function JsonVal($v) { if ($null -eq $v) { return 'null' }; if ($v -is [bool]) { if ($v) { return 'true' }; return 'false' }; "
                    "if ($v -is [Collections.IDictionary]) { $parts = @(); foreach ($k in $v.Keys) { $parts += ('\"' + (JsonStr $k) + '\":' + (JsonVal $v[$k])) }; return '{' + ($parts -join ',') + '}' }; "
                    "return '\"' + (JsonStr $v) + '\"' }",
                    f"[IO.File]::WriteAllText({_ps_str(str(out_json))}, (JsonVal $r))",
                ])
                child_ps1.write_text(ps_code, encoding="utf-8")
                grant_acl(child_ps1, sid_str, "(R)")
                ps_exe = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
                res = run_in_appcontainer(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(child_ps1)],
                    ws,
                    env=probe_env,
                    profile_name=profile_name,
                    ac_sid=ac_sid,
                    sid_str=sid_str,
                    allow_internet=True,
                    timeout_seconds=25,
                )

            grandchild_witness = ws / "grandchild.txt"
            grandchild_witness.touch()
            grant_acl(grandchild_witness, sid_str, "(M)")
            ps_exe = _system_tool(r"WindowsPowerShell\v1.0\powershell.exe")
            def _psq(val: str) -> str:
                return "'" + val.replace("'", "''") + "'"
            gc_ps1 = ws / "grandchild.ps1"
            gc_ps1.write_text(
                f"[IO.File]::WriteAllText({_psq(str(grandchild_witness))}, 'child')\n"
                f"try {{ [IO.File]::AppendAllText({_psq(str(blocked))}, 'forbidden'); exit 41 }} catch {{ exit 23 }}\n",
                encoding="utf-8",
            )
            grant_acl(gc_ps1, sid_str, "(R)")
            if child_runtime == "python":
                parent_code = "import subprocess,sys; raise SystemExit(subprocess.call([sys.argv[1],'-NoProfile','-ExecutionPolicy','Bypass','-File',sys.argv[2]]))"
                gc_argv = [py_exe, "-B", "-c", parent_code, ps_exe, str(gc_ps1)]
            else:
                # Invoke the grandchild via ProcessStartInfo so AppContainer PowerShell 5.1 does
                # not fail with DriveNotFoundException when resolving `& <exe>` and mask the exit code.
                ps_cmd = (
                    "$psi = [System.Diagnostics.ProcessStartInfo]::new(); "
                    f"$psi.FileName = {_psq(ps_exe)}; "
                    f"$psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File \"' + {_psq(str(gc_ps1))} + '\"'; "
                    "$psi.UseShellExecute = $false; "
                    "$p = [System.Diagnostics.Process]::Start($psi); "
                    "$p.WaitForExit(); "
                    "exit $p.ExitCode"
                )
                parent_script = ws / "parent.ps1"
                parent_script.write_text("$ErrorActionPreference = 'Stop'\n" + ps_cmd, encoding="utf-8-sig")
                grant_acl(parent_script, sid_str, "(R)")
                gc_argv = [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(parent_script)]
            gc_res = run_in_appcontainer(
                gc_argv,
                ws,
                env=probe_env,
                profile_name=profile_name,
                ac_sid=ac_sid,
                sid_str=sid_str,
                allow_internet=True,
                timeout_seconds=30,
            )

            grandchild_denied = (
                gc_res.exit_code == 23 and not gc_res.timed_out
                and grandchild_witness.read_text(encoding="utf-8").strip() == "child"
            )
            # Detached PowerShell may exit zero without running a script.
            # Require evidence the same parent actually ran in both cases.
            def spawn_check(restricted):
                grandchild_witness.write_bytes(b"")
                trial = run_in_appcontainer(
                    [_system_tool("cmd.exe"), "/d", "/c",
                     "echo parent>grandchild.txt & cmd.exe /d /c echo child>>grandchild.txt"],
                    ws, env=probe_env, profile_name=profile_name, ac_sid=ac_sid,
                    sid_str=sid_str, allow_internet=True, timeout_seconds=10, block_children=restricted,
                )
                return trial, grandchild_witness.read_bytes().split()

            control, both = spawn_check(False)
            locked, parent_only = spawn_check(True)
            spawn_denied = (control.exit_code == 0 and both == [b"parent", b"child"]
                            and locked.exit_code == 1 and not locked.timed_out and parent_only == [b"parent"])
            child_data = json.loads(out_json.read_text(encoding="utf-8")) if res.exit_code == 0 and out_json.read_text(encoding="utf-8").strip() else {}
            ok = (
                res.exit_code == 0
                and not foreign_aces
                and child_data.get("allowed_write") is True
                and child_data.get("blocked_write_denied") is True
                and child_data.get("create_denied") is True
                and child_data.get("delete_denied") is True
                and child_data.get("rename_denied") is True
                and child_data.get("traversal_denied") is True
                and child_data.get("hardlink_denied") is True
                and child_data.get("ipv4_loopback_blocked") is True
                and child_data.get("ipv6_loopback_blocked") is True
                and child_data.get("named_pipe_blocked") is True
                and grandchild_denied
                and spawn_denied
                and blocked.read_text(encoding="utf-8") == "init\n"
                and outside.read_text(encoding="utf-8") == "outside\n"
                and not m4.exists()
                and not m6.exists()
                and not mp.exists()
            )
            return {
                "ok": ok,
                "child_runtime": child_runtime,
                "foreign_appcontainer_aces": foreign_aces,
                "child_exit_code": res.exit_code,
                "child_stderr": res.stderr[:500],
                "child_checks": child_data,
                "grandchild_cmd_denied": grandchild_denied,
                "child_spawn_denied": spawn_denied,
                "restricted_exit_code": locked.exit_code,
                "grandchild_exit_code": gc_res.exit_code,
                "grandchild_stderr": gc_res.stderr[:400],
                "markers": {"ipv4": m4.exists(), "ipv6": m6.exists(), "pipe": mp.exists()},
                "provider_auth_inside_container": "unverified",
                "production_dispatch_ready": False,
            }
    finally:
        stop_pipe.set()
        if pipe_thread is not None:
            pipe_thread.join(timeout=2)
        if srv4:
            srv4.shutdown()
            srv4.server_close()
        if srv6:
            srv6.shutdown()
            srv6.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    check_outbound = bool(argv and "--check-outbound" in argv)
    report = verify_appcontainer_boundary(check_outbound=check_outbound)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
