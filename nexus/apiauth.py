"""Per-install local API authentication (pure ASGI).

The Host/Origin guard in `localguard.py` stops other *websites* from driving the loopback API. It is not authentication: any process
on the machine (another account, a sandboxed tool that can reach loopback) could still call `/api/v1/approvals/*/decide`,
`/api/exams/open/*` or `/api/threads/*/messages`. This module adds a secret that only the installing user can read.

Model
-----
* One random token per install, stored in `<data dir>/api_token` (created once, mode 0600 on POSIX; on Windows it relies on the
  user-profile ACL because the file lives under `~/.nexus`, which AppContainer provider workers cannot read).
* Programmatic clients (launcher, Vite dev proxy, desktop shell) send `Authorization: Bearer <token>`.
* Browsers get a signed, expiring, HttpOnly + SameSite=Strict session cookie. The launcher never puts the token in a command line:
  it mints a single-use 30 s nonce (`POST /api/auth/nonce`, Bearer) and opens `/auth/exchange?nonce=...`, which sets the cookie.
  `POST /api/auth/login {"token": ...}` is the manual fallback.
* Session cookies are stateless (HMAC over an expiry), so they survive a server restart and die on token rotation.
* Static UI files and `/health` are public; everything else, including unknown paths, requires authentication (fail closed).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Awaitable, Callable, Mapping
from urllib.parse import parse_qs

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]

COOKIE_NAME = "nexus_session"
SESSION_TTL_S = 7 * 24 * 3600
NONCE_TTL_S = 30.0
MAX_NONCES = 8
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PUBLIC_EXACT = frozenset({("GET", "/health"), ("HEAD", "/health"), ("GET", "/api/auth/status"),
                          ("POST", "/api/auth/login"), ("GET", "/auth/exchange")})
MIN_TOKEN_LEN = 32


class ApiAuth:
    def __init__(self, token: str, *, clock: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic) -> None:
        if len(token) < MIN_TOKEN_LEN:
            raise ValueError("API token is too short")
        self._token = token.encode("utf-8")
        self._clock, self._mono = clock, mono
        self._nonces: dict[str, float] = {}
        self._lock = threading.Lock()

    # -- token ---------------------------------------------------------------------------------------------------
    @classmethod
    def load_or_create(cls, path: Path, *, rotate: bool = False, **kwargs: Any) -> "ApiAuth":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not rotate and path.is_file():
            token = path.read_text(encoding="utf-8").strip()
            if len(token) >= MIN_TOKEN_LEN:
                return cls(token, **kwargs)
        token = secrets.token_urlsafe(32)
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(token + "\n")
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return cls(token, **kwargs)

    def verify_token(self, candidate: str | bytes | None) -> bool:
        if not candidate:
            return False
        raw = candidate.encode("utf-8") if isinstance(candidate, str) else candidate
        return hmac.compare_digest(raw, self._token)

    # -- sessions (stateless) ------------------------------------------------------------------------------------
    def _sign(self, expiry: int) -> str:
        return hmac.new(self._token, f"nexus-session|{expiry}".encode(), hashlib.sha256).hexdigest()

    def new_session(self, ttl: int = SESSION_TTL_S) -> str:
        expiry = int(self._clock()) + int(ttl)
        return f"{expiry}.{self._sign(expiry)}"

    def valid_session(self, value: str | None) -> bool:
        if not value or value.count(".") != 1:
            return False
        stamp, sig = value.split(".")
        if not stamp.isdigit() or len(stamp) > 12:
            return False
        expiry = int(stamp)
        return expiry > self._clock() and hmac.compare_digest(sig, self._sign(expiry))

    # -- one-time sign-in links ----------------------------------------------------------------------------------
    def new_nonce(self) -> str:
        nonce = secrets.token_urlsafe(24)
        now = self._mono()
        with self._lock:
            for key in [k for k, until in self._nonces.items() if until <= now]:
                self._nonces.pop(key, None)
            while len(self._nonces) >= MAX_NONCES:
                self._nonces.pop(min(self._nonces, key=self._nonces.get), None)
            self._nonces[nonce] = now + NONCE_TTL_S
        return nonce

    def redeem_nonce(self, nonce: str | None) -> bool:
        if not nonce:
            return False
        now = self._mono()
        with self._lock:
            until = self._nonces.pop(nonce, None)  # single use, valid or not
        return until is not None and until > now

    # -- request check -------------------------------------------------------------------------------------------
    def method_of(self, headers: Mapping[str, str]) -> str | None:
        """'bearer' | 'cookie' | None. A wrong Bearer header never falls back to the cookie."""
        authorization = headers.get("authorization", "")
        if authorization:
            scheme, _, value = authorization.partition(" ")
            return "bearer" if scheme.lower() == "bearer" and self.verify_token(value.strip()) else None
        cookie = _cookie(headers.get("cookie", ""), COOKIE_NAME)
        return "cookie" if self.valid_session(cookie) else None


def _cookie(header: str, name: str) -> str | None:
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def session_cookie(value: str, *, max_age: int = SESSION_TTL_S) -> str:
    return f"{COOKIE_NAME}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"


def expired_cookie() -> str:
    return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"


class TokenAuth:
    """Rejects every request that is not public and not authenticated. Runs inside CORS (preflights never carry credentials)
    and inside LocalGuard (Host/Origin/body-size checks happen first)."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]], *, auth: ApiAuth, static_root: Path | None = None) -> None:
        self.app, self.auth = app, auth
        self.static_root = Path(static_root).resolve() if static_root is not None else None

    def _is_static(self, method: str, path: str) -> bool:
        if method not in {"GET", "HEAD"} or self.static_root is None:
            return False
        if path in {"/", "/index.html"}:
            return True
        if path.startswith("/api/") or path.startswith("/exams") or ".." in path or "\\" in path or "\0" in path:
            return False
        try:
            candidate = (self.static_root / path.lstrip("/")).resolve()
            candidate.relative_to(self.static_root)
        except (OSError, ValueError):
            return False
        return candidate.is_file()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # no websocket routes exist; refuse rather than leave one open
            await send({"type": "websocket.close", "code": 1008})
            return
        method, path = scope.get("method", "GET"), scope.get("path", "/")
        if method == "OPTIONS" or (method, path) in PUBLIC_EXACT or self._is_static(method, path):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        how = self.auth.method_of(headers)
        if how is None:
            await self._deny(send, 401, "auth_required")
            return
        if how == "cookie" and method in UNSAFE_METHODS:
            # Cookies ride along on cross-site requests unless SameSite blocks them; require browser proof of same-origin intent.
            if headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
                await self._deny(send, 403, "cross_site_request")
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def _deny(send: Send, status: int, error: str) -> None:
        body = json.dumps({"error": error}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                   (b"cache-control", b"no-store")]
        if status == 401:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def install_auth_routes(app: Any, auth: ApiAuth) -> None:
    """`/api/auth/*` and `/auth/exchange`. Registered before the SPA mount so they keep priority."""
    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        headers = {k.lower(): v for k, v in request.headers.items()}
        return {"auth_required": True, "authenticated": auth.method_of(headers) is not None}

    @app.post("/api/auth/login")
    async def auth_login(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            candidate = body.get("token") if isinstance(body, dict) else None
        except ValueError:
            candidate = None
        if not isinstance(candidate, str) or not auth.verify_token(candidate.strip()):
            time.sleep(0.25)  # blunt online guessing; the token is 256 bits so this is courtesy, not the defence
            raise HTTPException(status_code=401, detail="invalid token")
        response = JSONResponse({"authenticated": True})
        response.headers["set-cookie"] = session_cookie(auth.new_session())
        return response

    @app.post("/api/auth/nonce")
    def auth_nonce() -> dict[str, Any]:
        return {"nonce": auth.new_nonce(), "expires_in": int(NONCE_TTL_S)}

    @app.post("/api/auth/logout")
    def auth_logout() -> JSONResponse:
        response = JSONResponse({"authenticated": False})
        response.headers["set-cookie"] = expired_cookie()
        return response

    @app.get("/auth/exchange")
    def auth_exchange(request: Request) -> RedirectResponse:
        nonce = (parse_qs(request.url.query).get("nonce") or [None])[0]
        if not auth.redeem_nonce(nonce):
            raise HTTPException(status_code=401, detail="invalid or expired sign-in link")
        response = RedirectResponse("/", status_code=303)
        response.headers["set-cookie"] = session_cookie(auth.new_session())
        response.headers["cache-control"] = "no-store"
        response.headers["referrer-policy"] = "no-referrer"
        return response
