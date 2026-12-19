"""Loopback request guard (pure ASGI): Host allowlist, cross-site Origin rejection and a request-body cap.

NEXUS listens on 127.0.0.1 only, but a browser tab on any website can still reach a loopback server (DNS rebinding, cross-site
form posts). CORS alone does not stop a request from being *processed*, it only hides the response. This guard rejects such
requests before the application sees them.
"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urlsplit

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# `testserver` is Starlette's TestClient default Host. A browser cannot send it for a public site, so it does not weaken the check.
TEST_HOSTS = frozenset({"testserver"})
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
DEFAULT_MAX_BODY = 1 << 20  # 1 MiB; a prompt is capped at 64k characters, everything else is tiny
DESKTOP_ORIGINS = frozenset({"http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"})

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


def host_allowed(host_header: str, extra: Iterable[str] = ()) -> bool:
    host = (host_header or "").strip().lower()
    if not host:
        return False
    if host.startswith("["):                      # [::1]:8765
        end = host.find("]")
        name = host[1:end] if end > 0 else ""
    elif host.count(":") == 1:                    # 127.0.0.1:8765
        name = host.rsplit(":", 1)[0]
    else:
        name = host
    return name in LOOPBACK_HOSTS or name in TEST_HOSTS or name in set(extra)


def origin_allowed(origin: str) -> bool:
    origin = (origin or "").strip()
    if origin in DESKTOP_ORIGINS:
        return True
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and (parts.hostname or "") in LOOPBACK_HOSTS


class BodyTooLarge(Exception):
    pass


class LocalGuard:
    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]], *, max_body: int = DEFAULT_MAX_BODY,
                 extra_hosts: Iterable[str] = ()) -> None:
        self.app, self.max_body, self.extra_hosts = app, int(max_body), tuple(h.lower() for h in extra_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if not host_allowed(headers.get(b"host", b"").decode("latin-1"), self.extra_hosts):
            await self._reject(scope, send, 400, "invalid_host")
            return
        if scope["type"] == "http":
            origin = headers.get(b"origin")
            if scope.get("method", "GET") in UNSAFE_METHODS and origin is not None and not origin_allowed(origin.decode("latin-1")):
                await self._reject(scope, send, 403, "origin_not_allowed")
                return
            declared = headers.get(b"content-length")
            if declared is not None:
                try:
                    too_big = int(declared) > self.max_body
                except ValueError:
                    too_big = True
                if too_big:
                    await self._reject(scope, send, 413, "request_too_large")
                    return
            await self._guarded_call(scope, receive, send)
            return
        await self.app(scope, receive, send)

    async def _guarded_call(self, scope: Scope, receive: Receive, send: Send) -> None:
        seen = 0
        started = False
        rejected = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal seen, rejected
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_body:  # chunked bodies have no Content-Length, so count what actually arrives
                    # FastAPI turns any exception raised while it reads the body into a generic 400, so answer 413 right here and
                    # discard whatever the application tries to send afterwards.
                    if not started and not rejected:
                        rejected = True
                        await self._reject(scope, send, 413, "request_too_large")
                    raise BodyTooLarge
            return message

        async def tracking_send(message: dict[str, Any]) -> None:
            nonlocal started
            if rejected:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except BodyTooLarge:
            pass

    @staticmethod
    async def _reject(scope: Scope, send: Send, status: int, error: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"error": error}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
