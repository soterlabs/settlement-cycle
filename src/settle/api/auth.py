"""Access control for settle-api.

Every route except ``/healthz`` needs the token in ``SETTLE_API_TOKEN``:

* ``Authorization: Bearer <token>`` for servers and scripts, or
* HTTP Basic with the token as the password (any user name): ``curl -u x:<token>``,
  or the browser prompt for ``/docs``.

``/docs``, ``/redoc`` and ``/openapi.json`` are gated like everything else.

With no token configured the API fails closed: gated routes answer 503. Set
``SETTLE_API_OPEN=1`` to serve without a token on a local checkout; never set it
on a deployment.

A client that sends wrong credentials 10 times in 10 minutes gets 429 until the
window clears. Successful responses are rewritten from ``Cache-Control: public``
to ``private`` so no shared cache keeps an authenticated response.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

__all__ = ["OPEN_ENV", "TOKEN_ENV", "Throttle", "authorized", "client_ip", "install"]

TOKEN_ENV = "SETTLE_API_TOKEN"
OPEN_ENV = "SETTLE_API_OPEN"
PUBLIC_PATHS = frozenset({"/healthz"})


def _same(a: str, b: str) -> bool:
    # Hash first so the comparison is constant-time whatever the lengths.
    return hmac.compare_digest(hashlib.sha256(a.encode()).digest(),
                               hashlib.sha256(b.encode()).digest())


def presented(headers: Mapping[str, str]) -> str | None:
    """The secret a request presents (Bearer token or Basic password), if any."""
    raw = headers.get("authorization", "")
    scheme, _, value = raw.partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer" and value:
        return value
    if scheme.lower() == "basic" and value:
        try:
            decoded = base64.b64decode(value, validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return ""
        return decoded.partition(":")[2]
    return None


def authorized(headers: Mapping[str, str], token: str | None) -> bool:
    given = presented(headers)
    return bool(token) and given is not None and _same(given, token or "")


class Throttle:
    """Failed attempts per client in a sliding window; blocked at ``limit``."""

    def __init__(self, limit: int = 10, window_s: float = 600.0) -> None:
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        recent = [t for t in self._hits.get(key, []) if now - t < self.window_s]
        if recent:
            self._hits[key] = recent
        else:
            self._hits.pop(key, None)
        return recent

    def blocked(self, key: str, now: float | None = None) -> bool:
        with self._lock:
            return len(self._recent(key, time.monotonic() if now is None else now)) >= self.limit

    def fail(self, key: str, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._hits[key] = [*self._recent(key, t), t]


def client_ip(request: Request) -> str:
    """The caller as Railway's edge reports it, for keying the throttle.

    The edge APPENDS the caller to X-Forwarded-For and sets X-Real-IP, so
    anything a client sends sits to the left: use the rightmost non-empty
    X-Forwarded-For entry, then X-Real-IP, then the socket peer.
    """
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if parts:
        return parts[-1]
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    return request.client.host if request.client else "unknown"


def _deny(status: int, detail: str, *, challenge: bool = False) -> Response:
    headers = {"Cache-Control": "no-store"}
    if challenge:
        headers["WWW-Authenticate"] = 'Basic realm="settle-api", charset="UTF-8"'
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def install(app: FastAPI, *, environ: Mapping[str, str] | None = None) -> None:
    """Gate every route of ``app`` except :data:`PUBLIC_PATHS`.

    Configuration is read once, when the app is built. ``app.state.settle_auth``
    records it so ``/healthz`` can tell an authorized caller from an anonymous one.
    """
    env = os.environ if environ is None else environ
    token = (env.get(TOKEN_ENV) or "").strip() or None
    open_ = env.get(OPEN_ENV, "").strip().lower() in {"1", "true", "yes"}
    throttle = Throttle()
    app.state.settle_auth = {"token": token, "open": open_}

    @app.middleware("http")
    async def require_token(request: Request,
                            call_next: Callable[[Request], Awaitable[Any]]) -> Any:
        if request.url.path in PUBLIC_PATHS or open_:
            return await call_next(request)
        if token is None:
            return _deny(503, f"Access is not configured: set {TOKEN_ENV}")
        client = client_ip(request)
        if throttle.blocked(client):
            return _deny(429, "Too many failed attempts. Try again in a few minutes.")
        if not authorized(request.headers, token):
            if presented(request.headers) is not None:
                throttle.fail(client)
            return _deny(401, "Authentication required", challenge=True)
        response = await call_next(request)
        cache = response.headers.get("cache-control", "")
        if cache.startswith("public"):
            response.headers["cache-control"] = "private" + cache[len("public"):]
        return response


def caller_authorized(request: Request) -> bool:
    """Whether ``request`` may see more than a liveness answer on a public path."""
    cfg = getattr(request.app.state, "settle_auth", {"token": None, "open": True})
    return bool(cfg["open"]) or authorized(request.headers, cfg["token"])
