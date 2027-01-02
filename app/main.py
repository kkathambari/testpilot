"""FastAPI application entry point for TestPilot AI."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import __version__
from app.api.agent_routes import agent_router
from app.api.api_lab_routes import api_lab_router
from app.api.browser_routes import browser_router
from app.api.inspections_routes import inspections_router
from app.api.reporting_routes import reporting_router
from app.api.routes import router as api_v1_router
from app.config import Settings, get_settings
from app.db.session import get_session_factory, init_db
from app.domain.enums import AppError
from app.domain.logging_utils import (
    clear_correlation_context,
    install_structured_logging,
    set_correlation_context,
)
from app.evidence.storage import cleanup_orphan_temp_files
from app.jobs.queue import recover_interrupted_jobs
from app.runners.auth_state_store import auth_state_store
from app.runners.session_manager import session_manager
from app.services.browser_service import recover_interrupted_sessions

logger = logging.getLogger("testpilot.api")


def create_app(settings_override: Settings | None = None) -> FastAPI:
    cfg = settings_override or get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        install_structured_logging()
        cfg.ensure_directories()
        cfg.get_or_create_token()
        init_db(cfg)
        cleanup_orphan_temp_files(cfg.resolved_data_dir)
        session_factory = get_session_factory()
        with session_factory() as session:
            try:
                recover_interrupted_jobs(session, lease_seconds=cfg.job_lease_seconds)
                recover_interrupted_sessions(session)
            except Exception:
                # Fresh database before alembic upgrade head is tolerated at startup.
                session.rollback()
        try:
            yield
        finally:
            session_manager.stop_all()
            auth_state_store.clear_all()

    application = FastAPI(
        title="TestPilot AI API",
        version=__version__,
        description="Local-first, single-user AI software testing agent (Foundation + Phase 1).",
        lifespan=lifespan,
    )

    if settings_override is not None:
        application.dependency_overrides[get_settings] = lambda: settings_override

    @application.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        set_correlation_context(request_id=req_id)
        t0 = time.monotonic()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            logger.info(
                "%s %s -> %d",
                request.method,
                request.url.path,
                response.status_code,
                extra={"request_id": req_id, "duration_ms": elapsed_ms},
            )
            return response
        finally:
            clear_correlation_context()

    @application.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": getattr(request.state, "request_id", ""),
                    "field_errors": exc.field_errors,
                }
            },
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields: dict[str, str] = {}
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", []) if part != "body")
            fields[loc or "body"] = str(err.get("msg", "Invalid value"))
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed.",
                    "request_id": getattr(request.state, "request_id", ""),
                    "field_errors": fields,
                }
            },
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled API error (request_id=%s): %s",
            getattr(request.state, "request_id", ""),
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected internal error occurred. Check local logs for details.",
                    "request_id": getattr(request.state, "request_id", ""),
                    "field_errors": None,
                }
            },
        )

    @application.get("/healthz")
    def liveness() -> dict[str, str]:
        return {"status": "ok"}

    application.include_router(api_v1_router)
    application.include_router(browser_router)
    application.include_router(inspections_router)
    application.include_router(api_lab_router)
    application.include_router(reporting_router)
    application.include_router(agent_router)
    return application


app = create_app()
