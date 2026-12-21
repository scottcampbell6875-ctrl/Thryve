"""Application wiring: services, routes, error replies and the web app."""
from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import DISCLAIMER
from .errors import CODES, DomainError
from .guard import Guard
from .narrator import Narrator
from .routes import account, athlete, daily, demo, growth, integrations
from .services import ROOT, build_services
from .store import UnknownAthlete, VersionConflict

HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
mimetypes.add_type("text/javascript", ".js")  # some Windows registries map .js to text/plain, which browsers refuse
mimetypes.add_type("image/webp", ".webp")


def create_app(database: str | None = None, narrator: Narrator | None = None) -> FastAPI:
    services = build_services(database, narrator)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        services.scheduler.start()
        services.events.start()
        yield
        services.events.stop()
        services.scheduler.stop()

    app = FastAPI(title="Thryve Adaptive Athlete Intelligence Engine", version="0.5.0", description=DISCLAIMER, lifespan=lifespan)
    app.state.services = services
    app.add_middleware(Guard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def secure_headers(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith(("/docs", "/redoc")):  # the API reference loads its own assets
            response.headers.update(HEADERS)
        if request.url.scheme == "https":  # only over HTTPS, or a local http:// demo would be locked out
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        else:  # pages, styles and scripts: always check for a newer copy, so a redesign shows without a hard refresh
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # One shape for every refusal: {"detail", "code"}. Services raise app.errors; routes may raise HTTPException.
    def reply(status: int, detail, headers: dict | None = None, **extra) -> JSONResponse:
        return JSONResponse({"detail": detail, "code": CODES.get(status, "error"), **extra}, status, headers=headers)

    app.add_exception_handler(DomainError, lambda _, exc: reply(exc.status, str(exc)))
    app.add_exception_handler(HTTPException, lambda _, exc: reply(exc.status_code, exc.detail, exc.headers))
    app.add_exception_handler(RequestValidationError, lambda _, exc: reply(422, jsonable_encoder(exc.errors())))
    app.add_exception_handler(UnknownAthlete, lambda *_: reply(404, "Athlete not found"))
    app.add_exception_handler(VersionConflict, lambda _, exc: reply(412, str(exc), {"ETag": f'"{exc.current}"'}, current_revision=exc.current))

    @app.get("/api/health", tags=["health"])
    def health(response: Response) -> dict[str, str | bool]:
        """Ready to serve: the database answers and the rules are loaded. Returns 503 "degraded" when the scheduler
        has stalled, since plans would then go stale.
        """
        s = app.state.services
        s.store.ever_used()
        late = s.scheduler.late
        if late:
            response.status_code = 503
            logging.getLogger("thryve.scheduler").error("the scheduler is not running its passes")
        return {"status": "degraded" if late else "ok", "version": app.version, "rules": s.engine.policy.version,
                "scheduler": s.scheduler.running, "scheduler_late": late, "demo": s.demo_mode}

    for module in (account, athlete, daily, growth, integrations):
        app.include_router(module.router)
    if services.demo_mode:
        app.include_router(demo.router)
    else:
        logging.getLogger("thryve").warning("Demo mode is off. Nobody can sign in until an identity provider is connected.")
    app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
    return app
