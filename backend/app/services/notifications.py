"""Outbox delivery worker: idempotent in-app notifications + Telegram delivery.

Delivery is at-least-once. Duplicate events are suppressed by event_id and
user_id. A notification failure never changes a committed appointment.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeutil import now_utc
from app.models import (
    CallAttempt,
    Customer,
    Notification,
    NotificationOutbox,
    Role,
    Technician,
    TelegramAccountLink,
    User,
)

MAX_OUTBOX_ATTEMPTS = 5


async def _resolve_users(session: AsyncSession, payload: dict[str, Any]) -> list[dict[str, Any]]:
    recipients: list[dict[str, Any]] = []
    for item in payload.get("recipients") or []:
        if item.get("user_id"):
            recipients.append(
                {
                    "user_id": uuid.UUID(str(item["user_id"])),
                    "title": item.get("title", "Notification"),
                    "body": item.get("body", ""),
                    "data": item.get("data"),
                }
            )
    if payload.get("recipient_customer_id"):
        cust = await session.get(Customer, uuid.UUID(str(payload["recipient_customer_id"])))
        if cust is not None:
            recipients.append(
                {
                    "user_id": cust.user_id,
                    "title": payload.get("title", "Notification"),
                    "body": payload.get("body", ""),
                    "data": payload.get("data"),
                }
            )
    if payload.get("recipient_technician_id"):
        tech = await session.get(Technician, uuid.UUID(str(payload["recipient_technician_id"])))
        if tech is not None:
            recipients.append(
                {
                    "user_id": tech.user_id,
                    "title": payload.get("title", "Notification"),
                    "body": payload.get("body", ""),
                    "data": payload.get("data"),
                }
            )
    if payload.get("recipient_role"):
        rows = (
            (
                await session.execute(
                    select(User)
                    .join(Role, Role.id == User.role_id)
                    .where(Role.name == str(payload["recipient_role"]), User.is_active.is_(True))
                )
            )
            .scalars()
            .all()
        )
        for user in rows:
            recipients.append(
                {
                    "user_id": user.id,
                    "title": payload.get("title", "Notification"),
                    "body": payload.get("body", ""),
                    "data": payload.get("data"),
                }
            )
    return recipients


async def _deliver_telegram(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    tg = payload.get("telegram")
    if not tg:
        return {}
    technician_id = uuid.UUID(str(tg["technician_id"]))
    link = (
        await session.execute(
            select(TelegramAccountLink).where(
                TelegramAccountLink.technician_id == technician_id,
                TelegramAccountLink.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if link is None or link.telegram_chat_id is None:
        return {"telegram": "not_linked"}
    if not settings.telegram_bot_token:
        # No bot credentials: keep the adapter testable and label honestly.
        return {"telegram": "simulated_no_bot_token"}
    from app.integrations.telegram import assignment_keyboard, send_message

    keyboard = assignment_keyboard(tg["appointment_id"]) if tg.get("appointment_id") else None
    ok, detail = await send_message(link.telegram_chat_id, tg.get("text", ""), keyboard)
    return {"telegram": "sent" if ok else "failed", "detail": detail}


async def deliver_event(session: AsyncSession, row: NotificationOutbox) -> dict[str, Any]:
    payload = dict(row.payload or {})
    if row.event_type == "CONFIRMATION_CALL_REQUESTED":
        attempt_id = (payload.get("data") or {}).get("call_attempt_id")
        if attempt_id:
            attempt = await session.get(CallAttempt, uuid.UUID(attempt_id))
            if not attempt or attempt.status != "initiated":
                return {"notifications_created": 0, "recipients": 0, "delivery": {"skipped": "inactive"}}
    recipients = await _resolve_users(session, payload)
    created = 0
    for r in recipients:
        exists = (
            await session.execute(
                select(Notification.id).where(
                    Notification.event_id == row.event_id,
                    Notification.user_id == r["user_id"],
                )
            )
        ).first()
        if exists is not None:
            continue
        session.add(
            Notification(
                user_id=r["user_id"],
                event_id=row.event_id,
                event_type=row.event_type,
                title=r["title"][:160],
                body=r["body"],
                data=r["data"],
            )
        )
        created += 1
    delivery = await _deliver_telegram(session, payload)
    return {"notifications_created": created, "recipients": len(recipients), "delivery": delivery}


async def process_outbox_once(session_factory, limit: int = 20) -> dict[str, int]:
    """Process due outbox events with bounded retries and exponential backoff."""
    processed = 0
    failed = 0
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(NotificationOutbox)
                    .where(
                        NotificationOutbox.status == "pending",
                        NotificationOutbox.next_attempt_at <= now_utc(),
                    )
                    .order_by(NotificationOutbox.next_attempt_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        ids = [row.id for row in rows]
        await session.rollback()  # release locks; each event is its own transaction

    for event_pk in ids:
        async with session_factory() as session:
            row = (
                await session.execute(
                    select(NotificationOutbox)
                    .where(
                        NotificationOutbox.id == event_pk,
                        NotificationOutbox.status == "pending",
                        NotificationOutbox.next_attempt_at <= now_utc(),
                    )
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if row is None:
                continue
            row.status = "processing"
            row.attempts += 1
            await session.flush()
            try:
                result = await deliver_event(session, row)
                if result["delivery"].get("telegram") == "failed":
                    row.payload = {**(row.payload or {}), "delivery_result": result}
                    _retry(row, result["delivery"]["detail"])
                    await session.commit()
                    failed += 1
                    continue
                row.status = "delivered"
                row.processed_at = now_utc()
                row.last_error = None
                row.payload = {**(row.payload or {}), "delivery_result": result}
                await session.commit()
                processed += 1
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                await session.rollback()
                await _record_failure(session_factory, event_pk, exc)
                failed += 1
    return {"processed": processed, "failed": failed}


async def _record_failure(session_factory, event_pk, exc: Exception) -> None:
    async with session_factory() as session:
        row = (
            await session.execute(select(NotificationOutbox).where(NotificationOutbox.id == event_pk).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.status != "pending":
            return
        row.attempts += 1
        _retry(row, type(exc).__name__)
        await session.commit()


def _retry(row: NotificationOutbox, error: str) -> None:
    row.last_error = error
    if row.attempts >= MAX_OUTBOX_ATTEMPTS:
        row.status = "failed"
        row.processed_at = now_utc()
    else:
        row.status = "pending"
        backoff = min(60, 2**row.attempts)
        row.next_attempt_at = now_utc() + timedelta(seconds=backoff)


async def recover_stuck_events(session_factory) -> int:
    """Worker restart recovery: return stale processing events to pending."""
    async with session_factory() as session:
        rows = (
            (await session.execute(select(NotificationOutbox).where(NotificationOutbox.status == "processing")))
            .scalars()
            .all()
        )
        for row in rows:
            row.status = "pending"
            row.next_attempt_at = now_utc()
        if rows:
            await session.commit()
        return len(rows)
