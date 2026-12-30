"""Background worker: outbox delivery + waiting-list offer expiry.

Can run as a long-lived asyncio loop (`python -m app.workers.run_outbox`), as a
Celery task (see celery_app.py), or inline with the API in development when
WORKER_INLINE=true.
"""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import Any

from app.core.config import settings
from app.core.db import get_session_factory
from app.services import notifications, waitlist

logger = logging.getLogger("repairflow.worker")


async def process_once() -> dict[str, Any]:
    factory = get_session_factory()
    outbox_result = await notifications.process_outbox_once(factory)
    expired = 0
    try:
        async with factory() as session:
            expired = await waitlist.expire_offers(session)
    except Exception as exc:  # noqa: BLE001
        logger.warning("offer expiry failed: %s", exc)
    return {"outbox": outbox_result, "offers_expired": expired}


async def run_loop(stop_event: asyncio.Event | None = None) -> None:
    stop_event = stop_event or asyncio.Event()
    factory = get_session_factory()
    try:
        recovered = await notifications.recover_stuck_events(factory)
        if recovered:
            logger.info("recovered %s stuck outbox events", recovered)
    except Exception as exc:  # noqa: BLE001
        logger.warning("outbox recovery failed: %s", exc)
    while not stop_event.is_set():
        try:
            await process_once()
        except Exception as exc:  # noqa: BLE001
            logger.exception("worker cycle failed: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.worker_poll_seconds)
        except TimeoutError:
            pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop_event = asyncio.Event()

    async def _run() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass
        await run_loop(stop_event)

    asyncio.run(_run())


if __name__ == "__main__":
    main()
