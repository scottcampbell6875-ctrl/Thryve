"""What every request passes before any route sees it, and what is logged about it afterwards.

Logs hold the route pattern, status and time. They never hold an athlete id, a name, a query or a
request body, because log files are copied and kept in places the erasure process does not reach.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
import traceback
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 256 * 1024
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

log = logging.getLogger("thryve")


class Refused(Exception):
    def __init__(self, status: int, detail: str, headers: dict[str, str] | None = None):
        self.status, self.detail, self.headers = status, detail, headers


# Per caller (a session, else an address): (requests per minute, burst). "address" caps one network
# address whatever tokens it sends, so a fresh token per request gets no fresh allowance. It is generous
# because a school can share one address.
LIMITS = {"any": (600, 120), "write": (120, 40), "sign_in": (20, 10), "address": (1800, 360)}
MOST_CALLERS = 10_000


class Limiter:
    """Token buckets: each caller's allowance refills steadily up to a burst. Kept in memory, so it is per process;
    behind several processes the same buckets belong in a shared store such as Redis."""

    def __init__(self, limits: dict[str, tuple[int, int]] = LIMITS, clock=time.monotonic):
        self.limits, self._clock = limits, clock
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def wait(self, kind: str, caller: str) -> float:
        """0 when the request may go ahead, else the seconds until it could."""
        if kind not in self.limits:  # a limiter set up without this kind does not limit it
            return 0.0
        rate, burst = self.limits[kind]
        per_second = rate / 60
        now = self._clock()
        with self._lock:
            tokens, last = self._buckets.get((kind, caller), (float(burst), now))
            tokens = min(float(burst), tokens + (now - last) * per_second)
            if tokens < 1:
                self._buckets[(kind, caller)] = (tokens, now)
                return (1 - tokens) / per_second
            self._buckets[(kind, caller)] = (tokens - 1, now)
            if len(self._buckets) > MOST_CALLERS:  # forget the longest-idle callers first
                for key in sorted(self._buckets, key=lambda k: self._buckets[k][1])[:MOST_CALLERS // 10]:
                    del self._buckets[key]
            return 0.0


def _caller(scope: Scope) -> str:
    """A session's own allowance when it has one, so people behind one address do not share it. Never the token itself."""
    headers = _headers(scope)
    scheme, _, bearer = headers.get("authorization", "").partition(" ")
    token = bearer if scheme.lower() == "bearer" else next(
        (c.split("=", 1)[1] for c in headers.get("cookie", "").split("; ") if c.startswith("thryve_session=")), "")
    if token:
        return "s:" + hashlib.sha256(token.encode()).hexdigest()[:16]
    client = scope.get("client") or ("unknown", 0)
    return "a:" + str(client[0])


class Guard:
    def __init__(self, app: ASGIApp, limiter: Limiter | None = None):
        self.app = app
        self.limiter = None if os.getenv("THRYVE_RATE_LIMIT", "on") == "off" else (limiter or Limiter())

    def _limit(self, scope: Scope) -> None:
        if self.limiter is None:
            return
        for kind, caller in _kinds(scope):
            if wait := self.limiter.wait(kind, caller):
                raise _rate_limited(wait)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api"):
            await self.app(scope, receive, send)
            return
        request_id, began, status, problem = secrets.token_hex(8), time.perf_counter(), 0, None

        async def reply(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", []), (b"x-request-id", request_id.encode())]}
            await send(message)

        try:
            self._limit(scope)
            _same_site(scope)
            await self.app(scope, await _checked(scope, receive), reply)
        except Refused as exc:
            await JSONResponse({"detail": exc.detail}, exc.status, headers=exc.headers)(scope, receive, reply)
        except Exception as exc:
            problem = exc
            if status:
                raise  # part of the answer has already gone out
            await JSONResponse({"detail": f"Something went wrong. Reference: {request_id}"}, 500)(scope, receive, reply)
        finally:
            _write(scope, request_id, status, time.perf_counter() - began, problem)


def _rate_limited(seconds: float) -> Refused:
    return Refused(429, "Too many requests. Wait a moment and try again.", {"Retry-After": str(max(1, round(seconds + 0.5)))})


def _headers(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}


def _same_site(scope: Scope) -> None:
    """Browsers name the page that sent a change. A page from any other site is refused."""
    headers = _headers(scope)
    origin = headers.get("origin")
    if scope["method"] not in SAFE_METHODS and origin is not None and urlsplit(origin).netloc != headers.get("host"):
        raise Refused(403, "This request came from another site.")


def _kinds(scope: Scope) -> list[tuple[str, str]]:
    caller, address = _caller(scope), "a:" + str((scope.get("client") or ("unknown", 0))[0])
    kinds = [("address", address), ("any", caller)]
    if scope["method"] not in SAFE_METHODS:
        kinds.append(("write", caller))
    if scope["path"] == "/api/session" and scope["method"] == "POST":
        kinds.append(("sign_in", address))  # signing in is limited per address, since there is no session yet
    return kinds


async def _checked(scope: Scope, receive: Receive) -> Receive:
    """Reads the body once, with a size limit, and refuses JSON that could not be stored or sent back."""
    if scope["method"] in SAFE_METHODS:
        return receive
    body, more = b"", True
    while more:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        body += message.get("body", b"")
        if len(body) > MAX_BODY:
            raise Refused(413, f"The request is larger than {MAX_BODY // 1024} KB.")
        more = message.get("more_body", False)
    if body:
        try:  # NaN, infinity and broken Unicode all parse, then fail later in a worse place
            json.dumps(json.loads(body), allow_nan=False, ensure_ascii=False).encode()
        except (ValueError, RecursionError):
            raise Refused(400, "The request is not valid JSON.") from None
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}
    return replay


def _write(scope: Scope, request_id: str, status: int, seconds: float, problem: Exception | None) -> None:
    entry = {"request": request_id, "method": scope["method"], "route": getattr(scope.get("route"), "path", "unmatched"),
             "status": status, "ms": round(seconds * 1000, 1)}
    if problem is not None:  # the type and place only, because a message can contain the data that caused it
        entry["error"] = type(problem).__name__
        entry["at"] = [f"{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno}" for f in traceback.extract_tb(problem.__traceback__)[-4:]]
    log.log(logging.ERROR if problem else logging.INFO, json.dumps(entry))
