"""Notification endpoints and authenticated server-sent event stream."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, pagination
from app.core.db import get_db, get_session_factory
from app.core.errors import not_found, unauthorized
from app.core.security import decode_token
from app.core.timeutil import now_utc
from app.models import Appointment, Customer, Notification, Technician, User

router = APIRouter(prefix="/api", tags=["notifications"])


def _notification_dict(n: Notification) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "event_type": n.event_type,
        "title": n.title,
        "body": n.body,
        "data": n.data,
        "read_at": n.read_at.isoformat() if n.read_at else None,
        "created_at": n.created_at.isoformat(),
    }


@router.get("/notifications")
async def list_notifications(
    page: dict[str, int] = Depends(pagination),
    unread_only: bool = Query(default=False),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    unread = (
        await session.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        )
    ).scalar_one()
    rows = (
        await session.execute(
            stmt.order_by(Notification.created_at.desc())
            .offset(page["offset"])
            .limit(page["page_size"])
        )
    ).scalars().all()
    return {
        "items": [_notification_dict(n) for n in rows],
        "total": total,
        "unread": unread,
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.get("/notifications/unread-count")
async def unread_count(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    unread = (
        await session.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        )
    ).scalar_one()
    return {"unread": unread}


@router.post("/notifications/{notification_id}/read")
async def mark_read(
    notification_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        n = await session.get(Notification, uuid.UUID(notification_id))
    except ValueError as exc:
        raise not_found("Notification not found") from exc
    if n is None or n.user_id != user.id:
        raise not_found("Notification not found")
    if n.read_at is None:
        n.read_at = now_utc()
        await session.commit()
    return {"ok": True, "id": str(n.id), "read_at": n.read_at.isoformat()}


@router.post("/notifications/read-all")
async def mark_all_read(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(Notification).where(
                Notification.user_id == user.id, Notification.read_at.is_(None)
            )
        )
    ).scalars().all()
    now = now_utc()
    for n in rows:
        n.read_at = now
    await session.commit()
    return {"ok": True, "updated": len(rows)}


@router.get("/events/stream")
async def events_stream(
    request: Request,
) -> StreamingResponse:
    """Authenticated SSE stream. Streams only the caller's own events.

    Uses PostgreSQL as the event source so it works across worker processes.
    Polling fallback: the frontend reconnects and also refetches via REST.
    """
    token = request.cookies.get("rf_access_token")
    if not token:
        raise unauthorized()
    try:
        user_id = uuid.UUID(str(decode_token(token).get("sub")))
    except Exception as exc:  # noqa: BLE001
        raise unauthorized("Invalid stream session") from exc
    async with get_session_factory()() as session:
        user = await session.get(User, user_id)
        if user is None or not user.is_active:
            raise unauthorized("Account is not active")
        role = user.role.name

    async def event_generator():
        last_notification_at = now_utc()
        last_appointment_update: dict[str, str] = {}
        last_heartbeat = asyncio.get_event_loop().time()
        idle_cycles = 0
        yield f"event: connected\ndata: {json.dumps({'user_id': str(user_id), 'role': role})}\n\n"
        while True:
            if await request.is_disconnected():
                break
            idle_cycles += 1
            if idle_cycles > 900:  # ~30 minutes max per connection; client reconnects
                break
            try:
                async with get_session_factory()() as session:
                    new_notifications = (
                        await session.execute(
                            select(Notification)
                            .where(
                                Notification.user_id == user_id,
                                Notification.created_at > last_notification_at,
                            )
                            .order_by(Notification.created_at)
                            .limit(20)
                        )
                    ).scalars().all()
                    for n in new_notifications:
                        yield f"event: notification\ndata: {json.dumps(_notification_dict(n))}\n\n"
                        last_notification_at = max(last_notification_at, n.created_at)

                    updates: list[dict[str, Any]] = []
                    if role == "customer":
                        customer = (
                            await session.execute(
                                select(Customer).where(Customer.user_id == user_id)
                            )
                        ).scalar_one_or_none()
                        if customer is not None:
                            appts = (
                                await session.execute(
                                    select(Appointment).where(
                                        Appointment.customer_id == customer.id,
                                        Appointment.status.notin_(("completed", "cancelled")),
                                    )
                                )
                            ).scalars().all()
                            for a in appts:
                                stamp = a.updated_at.isoformat() if a.updated_at else ""
                                if last_appointment_update.get(str(a.id)) != stamp:
                                    last_appointment_update[str(a.id)] = stamp
                                    updates.append(
                                        {
                                            "appointment_id": str(a.id),
                                            "reference": a.reference,
                                            "status": a.status,
                                            "job_status": a.job_status,
                                            "updated_at": stamp,
                                        }
                                    )
                    elif role == "technician":
                        tech = (
                            await session.execute(
                                select(Technician).where(Technician.user_id == user_id)
                            )
                        ).scalar_one_or_none()
                        if tech is not None:
                            appts = (
                                await session.execute(
                                    select(Appointment).where(
                                        Appointment.technician_id == tech.id,
                                        Appointment.status.notin_(("cancelled", "completed")),
                                    )
                                )
                            ).scalars().all()
                            for a in appts:
                                stamp = a.updated_at.isoformat() if a.updated_at else ""
                                if last_appointment_update.get(str(a.id)) != stamp:
                                    last_appointment_update[str(a.id)] = stamp
                                    updates.append(
                                        {
                                            "appointment_id": str(a.id),
                                            "reference": a.reference,
                                            "status": a.status,
                                            "job_status": a.job_status,
                                            "updated_at": stamp,
                                        }
                                    )
                    if updates:
                        yield f"event: appointments\ndata: {json.dumps({'items': updates})}\n\n"
            except Exception:  # noqa: BLE001
                yield "event: stream_error\ndata: {}\n\n"

            loop_time = asyncio.get_event_loop().time()
            if loop_time - last_heartbeat > 15:
                last_heartbeat = loop_time
                yield f": heartbeat {datetime.fromisoformat(now_utc().isoformat()).isoformat()}\n\n"
            await asyncio.sleep(2.0)
        yield "event: closed\ndata: {}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
