"""Celery application for background outbox processing (Redis broker)."""

from __future__ import annotations

import asyncio
from typing import Any

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "repairflow",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.business_timezone,
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    worker_concurrency=2,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
)
celery_app.conf.beat_schedule = {
    "process-outbox-every-5-seconds": {
        "task": "repairflow.process_outbox",
        "schedule": 5.0,
    }
}


@celery_app.task(name="repairflow.process_outbox")
def process_outbox() -> dict[str, Any]:
    from app.core.db import close_databases
    from app.workers.outbox import process_once

    async def cycle():
        try:
            return await process_once()
        finally:
            await close_databases()

    return asyncio.run(cycle())
