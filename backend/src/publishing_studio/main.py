"""FastAPI application factory (``uvicorn publishing_studio.main:app``)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .auth.router import router as auth_router
from .config import get_settings
from .context import AppContext, build_context
from .dashboard.router import router as dashboard_router
from .errors import install_error_handlers
from .media.router import router as media_router
from .projects.router import router as projects_router
from .schedules.router import router as schedules_router
from .security import configure_logging, constant_eq
from .youtube.router import router as channels_router

PREFIX = "/api/publishing/v1"
MAX_JSON_BYTES = 1024 * 1024


def create_app(ctx: AppContext | None = None) -> FastAPI:
    configure_logging()
    if ctx is None:
        ctx = build_context(get_settings())
    app = FastAPI(
        title="Video Publishing Studio API",
        version=__version__,
        openapi_url=f"{PREFIX}/openapi.json",
        docs_url=f"{PREFIX}/docs" if ctx.settings.is_demo else None,
        redoc_url=None,
    )
    app.state.ctx = ctx
    install_error_handlers(app)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:16]
        path = request.url.path
        is_blob = path.startswith(f"{PREFIX}/media/blob/")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not is_blob:
            length = request.headers.get("content-length")
            if length and length.isdigit() and int(length) > MAX_JSON_BYTES:
                return JSONResponse({"code": "payload_too_large", "message": "Request body is too large.",
                                     "field_errors": {}, "request_id": request.state.request_id}, status_code=413)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Request-ID", request.state.request_id)
        if path.startswith(PREFIX) and not is_blob:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    api = APIRouter(prefix=PREFIX)
    for r in (auth_router, projects_router, media_router, channels_router, schedules_router, dashboard_router):
        api.include_router(r)
    app.include_router(api)

    @app.api_route(f"{PREFIX}/internal/worker-tick", methods=["GET", "POST"], include_in_schema=False)
    def worker_tick(request: Request):
        """Serverless hosting only: run the worker for one bounded tick. Off unless P4_WORKER_TICK_SECRET is set;
        GET is accepted because platform cron services (e.g. Vercel Cron) send GET with a Bearer secret."""
        secret = ctx.settings.worker_tick_secret
        if not secret:
            return JSONResponse({"code": "not_found", "message": "Not found.", "field_errors": {},
                                 "request_id": request.state.request_id}, status_code=404)
        if not constant_eq(request.headers.get("authorization", ""), f"Bearer {secret}"):
            return JSONResponse({"code": "unauthenticated", "message": "Missing or wrong tick secret.",
                                 "field_errors": {}, "request_id": request.state.request_id}, status_code=401)
        from .worker.tick import run_tick

        try:
            return {"status": "ok", **run_tick(ctx)}
        finally:
            # Close pooled connections: the function instance may be frozen until the next request, and idle
            # connections can keep a scale-to-zero database (Neon) awake and using its compute allowance.
            ctx.engine.dispose()

    @app.get(f"{PREFIX}/meta")
    def meta():
        s = ctx.settings
        return {
            "mode": s.mode, "version": __version__, "simulated": s.is_demo,
            "storage": ("database-demo" if s.storage_backend == "database" else "local-demo")
            if s.is_demo else "cloudflare-r2",
            "worker": {"schedule": "periodic" if s.worker_period_minutes else "continuous",
                       "period_minutes": s.worker_period_minutes},
            "default_timezone": s.default_timezone,
            "limits": {"video_bytes": s.max_video_bytes, "image_bytes": s.max_image_bytes,
                       "thumbnail_bytes": s.max_thumbnail_bytes, "images_per_project": s.max_images_per_project,
                       "account_bytes": s.max_account_bytes},
            "public_stage_lead_minutes": s.public_stage_lead_minutes,
            "late_grace_minutes": s.late_grace_minutes,
            "demo_faults": _faults() if s.is_demo and s.demo_fault_injection else {},
            "real_uploads_enabled": s.allow_real_uploads,
            "categories": _categories(),
            "angles": _angles(),
        }

    return app


def _categories() -> dict[str, str]:
    from .schedules.service import CATEGORIES

    return CATEGORIES


def _angles() -> list[str]:
    from .media.service import ANGLES

    return list(ANGLES)


def _faults() -> dict[str, str]:
    from .youtube.simulated import FAULTS

    return FAULTS


def __getattr__(name: str):  # lazy ``app`` so importing the module in tests does not need env config
    if name == "app":
        return create_app()
    raise AttributeError(name)
