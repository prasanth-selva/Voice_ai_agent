"""RepairFlow AI FastAPI application."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agents import store
from app.agents.runner import configure_langsmith
from app.api import admin, auth, calls, chat, customer, health, notifications, technician, telegram
from app.core.config import settings
from app.core.db import close_databases, get_session_factory
from app.core.errors import ApiError
from app.core.timeutil import now_utc
from app.rag.knowledge import knowledge_index
from app.workers.outbox import run_loop

logger = logging.getLogger("repairflow.api")
MAX_REQUEST_BYTES = 1_000_000


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_langsmith()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop_event = asyncio.Event()
    tasks: list[asyncio.Task] = []

    # Knowledge base (fast, local, deterministic by default)
    try:
        knowledge_index.ensure_built()
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge base build failed: %s", exc)

    # Mongo indexes + optional automatic development seed
    try:
        await store.ensure_indexes()
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo indexes skipped (MongoDB unavailable?): %s", exc)

    if settings.demo_mode and settings.app_env == "development":
        try:
            factory = get_session_factory()
            async with factory() as session:
                count = (await session.execute(text("SELECT count(*) FROM users"))).scalar_one()
            if int(count) == 0:
                from app.seed import seed_all

                summary = await seed_all(factory)
                logger.info(
                    "auto-seeded demo data: %s visits tomorrow, %s technicians, %s waiting list",
                    summary["tomorrow_visits"],
                    summary["technicians"],
                    summary["waiting_list"],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("auto-seed skipped (database not ready?): %s", exc)

    if settings.worker_inline:
        tasks.append(asyncio.create_task(run_loop(stop_event), name="outbox-worker"))

    try:
        yield
    finally:
        stop_event.set()
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await close_databases()


app = FastAPI(
    title="RepairFlow AI API",
    version=settings.app_version,
    description=(
        "Appliance repair service management API: code-assistant booking, "
        "LangGraph calling/detail/decision agents, deterministic scheduling, "
        "waiting list, human escalation, reliable notifications and operations."
    ),
    docs_url="/api/docs" if settings.app_env != "production" else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.app_env != "production" else None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Idempotency-Key", "X-Correlation-ID"],
    expose_headers=["X-Correlation-ID"],
)


@app.middleware("http")
async def security_and_correlation(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID") or f"cor-{uuid.uuid4().hex[:16]}"
    request.state.correlation_id = correlation_id
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_REQUEST_BYTES:
        return JSONResponse(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            content={
                "error": {"code": "payload_too_large", "message": "Request body is too large."},
                "correlation_id": correlation_id,
            },
            headers={"X-Correlation-ID": correlation_id},
        )
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=()"
    response.headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - started) * 1000:.1f}"
    if request.url.path.startswith("/api/") and settings.app_env == "production":
        response.headers["Cache-Control"] = "no-store"
    return response


def _error_body(code: str, message: str, details=None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": detail.get("code", "error"),
                "message": detail.get("message", "Request failed"),
                "details": detail.get("details"),
            },
            "correlation_id": getattr(request.state, "correlation_id", None),
        },
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        body = {
            "error": {
                "code": exc.detail.get("code", "error"),
                "message": exc.detail.get("message", "Request failed"),
                "details": exc.detail.get("details"),
            }
        }
    else:
        body = _error_body("http_error", str(exc.detail))
    body["correlation_id"] = getattr(request.state, "correlation_id", None)
    return JSONResponse(status_code=exc.status_code, content=body, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    errors = [
        {"field": ".".join(str(x) for x in e.get("loc", [])[1:]), "message": e.get("msg")}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "validation_error",
                "message": "Request validation failed.",
                "details": errors,
            },
            "correlation_id": getattr(request.state, "correlation_id", None),
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    correlation_id = getattr(request.state, "correlation_id", None)
    logger.exception("unhandled error correlation_id=%s path=%s: %s", correlation_id, request.url.path, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "code": "internal_error",
                "message": "An unexpected error occurred. Use the correlation id for support.",
                "details": None,
            },
            "correlation_id": correlation_id,
        },
    )


@app.get("/api/health", tags=["system"], include_in_schema=False)
async def health_alias() -> dict:
    return {
        "status": "ok",
        "check": "liveness",
        "service": "repairflow-backend",
        "version": settings.app_version,
        "demo_mode": settings.demo_mode,
        "ai_mode": settings.ai_mode,
        "time": now_utc().isoformat(),
    }


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(customer.router)
app.include_router(chat.router)
app.include_router(calls.router)
app.include_router(technician.router)
app.include_router(notifications.router)
app.include_router(admin.router)
app.include_router(telegram.router)
