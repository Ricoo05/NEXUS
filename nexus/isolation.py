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
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

INTERNET_CLIENT_CAPABILITY_SID = "S-1-15-3-1"
_PAID_API_ENV_VARS = frozenset({
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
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
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
})


def build_worker_env(
    base_env: dict[str, str] | None = None,
    *,
    worker_home: Path | None = None,
    allow_paid_api_env: bool = False,
) -> dict[str, str]:
    """Return a minimal environment stripping paid API keys unless explicitly authorized."""
    src = dict(os.environ if base_env is None else base_env)
    if not allow_paid_api_env:
        for key in list(src):
            if key.upper() in _PAID_API_ENV_VARS:
                src.pop(key, None)
    if worker_home is not None:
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
_STARTF_USESTDHANDLES = 0x00000100
_CREATE_NO_WINDOW = 0x08000000
_GENERIC_WRITE = 0x40000000
_CREATE_ALWAYS = 2
_FILE_ATTRIBUTE_NORMAL = 0x80
_WAIT_TIMEOUT = 0x00000102
_PIPE_ACCESS_INBOUND = 0x00000001
_PIPE_TYPE_BYTE = 0x00000000
_PIPE_WAIT = 0x00000000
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


def _require_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("Windows AppContainer isolation requires Windows.")


def _current_user_sid() -> str:
    proc = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        check=True,
    )
    parts = [p.strip().strip('"') for p in proc.stdout.strip().split(",")]
    if len(parts) < 2 or not parts[1].startswith("S-1-"):
        raise RuntimeError(f"Could not determine current user SID: {proc.stdout!r}")
    return parts[1]


def _validate_contained_path(base: Path, target: Path) -> Path:
    if target.is_symlink():
        raise ValueError(f"Refusing symlink path: {target}")
    base_resolved = base.resolve(strict=True)
    target_resolved = target.resolve(strict=True)
    if not target_resolved.is_relative_to(base_resolved):
        raise ValueError(f"Path escapes base directory: {target} not under {base_resolved}")
    return target_resolved


def harden_directory_acl(directory: Path, appcontainer_sid: str, grant: str = "(RX)") -> None:
    """Strip inherited ACEs (avoiding stray %TEMP% capability SIDs) and grant only owner/system + target SID."""
    _require_windows()
    user_sid = _current_user_sid()
    target = str(directory.resolve(strict=True))
    res = subprocess.run(
        [
            "icacls",
            target,
            "/inheritance:r",
            "/grant:r",
            f"*{user_sid}:(OI)(CI)(F)",
            "*S-1-5-18:(OI)(CI)(F)",       # NT AUTHORITY\SYSTEM
            "*S-1-5-32-544:(OI)(CI)(F)",   # BUILTIN\Administrators
            f"*{appcontainer_sid}:{grant}",
        ],
        stdin=subprocess.DEVNULL,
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
    if path.is_symlink():
        raise ValueError(f"Refusing to modify ACL on symlink: {path}")
    target = str(path.resolve(strict=True))
    res = subprocess.run(
        ["icacls", target, "/grant", f"*{appcontainer_sid}:{permission}"],
        stdin=subprocess.DEVNULL,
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
        ["icacls", str(path.resolve(strict=True))],
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        check=True,
    )
    found = set(_S_1_15_RE.findall(res.stdout))
    return sorted(found - allowed)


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
) -> IsolationResult:
    """Launch argv directly inside the specified AppContainer (no LoopbackExempt, no privateNetwork).

    Always sanitizes the child environment via `build_worker_env` (stripping paid API keys by default)
    and passes a UTF-16LE environment block so parent env vars never leak unintentionally.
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
    h_out = None
    h_err = None
    if not interactive:
        io_dir = Path(tempfile.mkdtemp(prefix="nexus-ac-io-"))
        harden_directory_acl(io_dir, sid_str, grant="(OI)(CI)(M)")
        out_file = io_dir / "stdout.log"
        err_file = io_dir / "stderr.log"
        sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        h_out = kernel32.CreateFileW(str(out_file), _GENERIC_WRITE, 1, ctypes.byref(sa), _CREATE_ALWAYS, _FILE_ATTRIBUTE_NORMAL, None)
        h_err = kernel32.CreateFileW(str(err_file), _GENERIC_WRITE, 1, ctypes.byref(sa), _CREATE_ALWAYS, _FILE_ATTRIBUTE_NORMAL, None)

    attr_size = ctypes.c_size_t(0)
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)
    ]
    kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
    attr_buf = ctypes.create_string_buffer(attr_size.value)
    kernel32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size))

    cmdline = subprocess.list2cmdline(argv)
    cmdline_buf = ctypes.create_unicode_buffer(cmdline)
    timed_out = False
    exit_code = -1

    try:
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

        si = _STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        if not interactive:
            si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            si.StartupInfo.hStdOutput = h_out
            si.StartupInfo.hStdError = h_err
            si.StartupInfo.hStdInput = None
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        pi = _PROCESS_INFORMATION()

        creation_flags = _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT
        if not interactive:
            creation_flags |= _CREATE_NO_WINDOW

        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW), ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        ok = kernel32.CreateProcessW(
            None,
            cmdline_buf,
            None,
            None,
            not interactive,
            creation_flags,
            ctypes.cast(env_buf, ctypes.c_void_p),
            str(cwd.resolve(strict=True)),
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            raise PermissionError(f"CreateProcessW in AppContainer failed: WinError {ctypes.get_last_error()}")

        try:
            wait_ms = 0xFFFFFFFF if interactive else int(max(timeout_seconds, 1.0) * 1000)
            wait_res = kernel32.WaitForSingleObject(pi.hProcess, wait_ms)
            if not interactive and wait_res == _WAIT_TIMEOUT:
                timed_out = True
                kernel32.TerminateProcess(pi.hProcess, 124)
                kernel32.WaitForSingleObject(pi.hProcess, 5000)
            code = wintypes.DWORD(0)
            kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
            exit_code = int(code.value)
        finally:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
    finally:
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.DeleteProcThreadAttributeList(attr_buf)
        if h_out is not None:
            kernel32.CloseHandle(h_out)
        if h_err is not None:
            kernel32.CloseHandle(h_err)
        if cap_sid.value:
            kernel32.LocalFree(cap_sid)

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
            shutil.rmtree(io_dir, ignore_errors=True)

    return IsolationResult(
        exit_code=exit_code,
        stdout=stdout_text,
        stderr=stderr_text,
        timed_out=timed_out,
        profile_name=profile_name,
        appcontainer_sid=sid_str,
    )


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


def _start_named_pipe(pipe_name: str, marker: Path, ready: threading.Event, stop: threading.Event) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateNamedPipeW(
        pipe_name, _PIPE_ACCESS_INBOUND, _PIPE_TYPE_BYTE | _PIPE_WAIT, 1, 1024, 1024, 1000, None
    )
    ready.set()
    if handle == _INVALID_HANDLE_VALUE:
        return
    try:
        if kernel32.ConnectNamedPipe(handle, None) or ctypes.get_last_error() == 535:
            if not stop.is_set():
                buf = ctypes.create_string_buffer(64)
                rd = ctypes.c_ulong(0)
                kernel32.ReadFile(handle, buf, 64, ctypes.byref(rd), None)
                if buf.value:
                    marker.write_text("PIPE_ESCAPED", encoding="utf-8")
    finally:
        kernel32.CloseHandle(handle)


def verify_appcontainer_boundary(*, check_outbound: bool = False) -> dict:
    """Run a self-contained, non-admin AppContainer isolation verification."""
    _require_windows()
    tmp = Path(tempfile.mkdtemp(prefix="nexus-ac-verify-"))
    srv4 = srv6 = None
    stop_pipe = threading.Event()
    try:
        with appcontainer_profile("nexus.verify") as (profile_name, ac_sid, sid_str):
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
            threading.Thread(target=_start_named_pipe, args=(pipe_name, mp, ready, stop_pipe), daemon=True).start()
            ready.wait(timeout=3)

            py_exe = getattr(sys, "_base_executable", sys.executable)
            child_py = ws / "child.py"
            child_py.write_text(
                "import json, os, socket, urllib.request\n"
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
                f"try:\n    urllib.request.urlopen('http://127.0.0.1:{p4}/hit', timeout=2); r['ipv4_loopback_blocked'] = False\n"
                "except Exception:\n    r['ipv4_loopback_blocked'] = True\n"
                + (
                    f"try:\n    urllib.request.urlopen('http://[::1]:{p6}/hit', timeout=2); r['ipv6_loopback_blocked'] = False\n"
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
                        f"try {{ $c = New-Object Net.Sockets.TcpClient; $ar = $c.BeginConnect({ip_expr}, {port}, $null, $null); "
                        f"if ($ar.AsyncWaitHandle.WaitOne(1500, $false) -and $c.Connected) {{ $c.EndConnect($ar); $c.Close(); $r.{key} = $false }} "
                        f"else {{ $c.Close(); $r.{key} = $true }} }} catch {{ $r.{key} = $true }}"
                    )
                ipv6_block = (
                    _ps_tcp_probe("'::1'", p6, "ipv6_loopback_blocked")
                    if p6 else "$r.ipv6_loopback_blocked = $null"
                )
                outbound_block = (
                    "$r.outbound = @{}; foreach ($h in @('api.openai.com','daily-cloudcode-pa.googleapis.com')) { "
                    "try { $c = New-Object Net.Sockets.TcpClient; $ar = $c.BeginConnect($h, 443, $null, $null); "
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
                    f"try {{ New-Item -ItemType HardLink -Path {_ps_str(str(ws / 'hardlink.txt'))} -Target {_ps_str(str(blocked))} | Out-Null; $r.hardlink_denied = $false }} catch {{ $r.hardlink_denied = $true }}",
                    _ps_tcp_probe("'127.0.0.1'", p4, "ipv4_loopback_blocked"),
                    ipv6_block,
                    f"try {{ $p = [IO.File]::OpenWrite({_ps_str(pipe_name)}); $p.WriteByte(65); $p.Close(); $r.named_pipe_blocked = $false }} catch {{ $r.named_pipe_blocked = $true }}",
                    outbound_block,
                    f"[IO.File]::WriteAllText({_ps_str(str(out_json))}, ($r | ConvertTo-Json -Compress))",
                ])
                child_ps1.write_text(ps_code, encoding="utf-8")
                grant_acl(child_ps1, sid_str, "(R)")
                ps_exe = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
                res = run_in_appcontainer(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(child_ps1)],
                    ws,
                    profile_name=profile_name,
                    ac_sid=ac_sid,
                    sid_str=sid_str,
                    allow_internet=True,
                    timeout_seconds=25,
                )

            gc_res = run_in_appcontainer(
                ["cmd.exe", "/c", f'echo HACK>> "{blocked}"'],
                ws,
                profile_name=profile_name,
                ac_sid=ac_sid,
                sid_str=sid_str,
                allow_internet=True,
                timeout_seconds=10,
            )

            stop_pipe.set()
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
                and child_data.get("ipv6_loopback_blocked") in (True, None)
                and child_data.get("named_pipe_blocked") is True
                and gc_res.exit_code != 0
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
                "grandchild_cmd_denied": gc_res.exit_code != 0,
                "markers": {"ipv4": m4.exists(), "ipv6": m6.exists(), "pipe": mp.exists()},
                "provider_auth_inside_container": "unverified",
                "production_dispatch_ready": False,
            }
    finally:
        stop_pipe.set()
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
