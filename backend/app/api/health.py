"""Health endpoints with real dependency probes (no fabricated readiness)."""

from __future__ import annotations

import time

from fastapi import APIRouter, Response, status

from app.core.config import settings
from app.core.db import ping_mongo, ping_postgres

router = APIRouter(prefix="/api/health", tags=["system"])


@router.get("/live")
async def liveness() -> dict[str, object]:
    return {
        "status": "ok",
        "check": "liveness",
        "service": "repairflow-backend",
        "version": settings.app_version,
        "demo_mode": settings.demo_mode,
        "ai_mode": settings.ai_mode,
        "calling_mode": settings.calling_mode,
        "time": time.time(),
    }


async def _probe(fn) -> tuple[str, float | None, str | None]:
    started = time.perf_counter()
    try:
        await fn()
        return "ok", round((time.perf_counter() - started) * 1000, 1), None
    except Exception as exc:  # noqa: BLE001
        return "error", None, type(exc).__name__


@router.get("/ready")
async def readiness(response: Response) -> dict[str, object]:
    pg_state, pg_ms, pg_err = await _probe(ping_postgres)
    mongo_state, mongo_ms, mongo_err = await _probe(ping_mongo)
    redis_state: str = "not_configured"
    redis_ms: float | None = None
    redis_err: str | None = None
    if settings.redis_url:
        from redis.asyncio import Redis

        started = time.perf_counter()
        client = Redis.from_url(settings.redis_url, socket_connect_timeout=1.5, socket_timeout=1.5)
        try:
            await client.ping()
            redis_state = "ok"
            redis_ms = round((time.perf_counter() - started) * 1000, 1)
        except Exception as exc:  # noqa: BLE001
            redis_state = "error"
            redis_err = type(exc).__name__
        finally:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

    deps: dict[str, dict[str, object]] = {
        "postgresql": {"status": pg_state, "latency_ms": pg_ms},
        "mongodb": {"status": mongo_state, "latency_ms": mongo_ms},
        "redis": {"status": redis_state, "latency_ms": redis_ms},
    }
    if pg_err:
        deps["postgresql"]["error"] = pg_err
    if mongo_err:
        deps["mongodb"]["error"] = mongo_err
    if redis_err:
        deps["redis"]["error"] = redis_err

    ready = pg_state == "ok" and mongo_state == "ok"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if ready else "not_ready",
        "check": "readiness",
        "dependencies": deps,
        "ai_mode": settings.ai_mode,
    }
