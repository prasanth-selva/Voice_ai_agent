"""Transactional outbox event helpers.

Events are written in the same PostgreSQL transaction as the business change.
A worker delivers them afterwards. Delivery is at-least-once; consumers are
idempotent by event_id.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import now_utc
from app.models import NotificationOutbox

APPOINTMENT_CONFIRMED = "APPOINTMENT_CONFIRMED"
APPOINTMENT_CANCELLED = "APPOINTMENT_CANCELLED"
APPOINTMENT_RESCHEDULED = "APPOINTMENT_RESCHEDULED"
TECHNICIAN_ASSIGNED = "TECHNICIAN_ASSIGNED"
TECHNICIAN_ASSIGNMENT_CHANGED = "TECHNICIAN_ASSIGNMENT_CHANGED"
WAITLIST_OFFER_CREATED = "WAITLIST_OFFER_CREATED"
WAITLIST_CUSTOMER_ASSIGNED = "WAITLIST_CUSTOMER_ASSIGNED"
HUMAN_HANDOFF_REQUIRED = "HUMAN_HANDOFF_REQUIRED"
CONFIRMATION_CALL_REQUESTED = "CONFIRMATION_CALL_REQUESTED"
REPAIR_STATUS_UPDATED = "REPAIR_STATUS_UPDATED"

EVENT_TYPES = (
    APPOINTMENT_CONFIRMED,
    APPOINTMENT_CANCELLED,
    APPOINTMENT_RESCHEDULED,
    TECHNICIAN_ASSIGNED,
    TECHNICIAN_ASSIGNMENT_CHANGED,
    WAITLIST_OFFER_CREATED,
    WAITLIST_CUSTOMER_ASSIGNED,
    HUMAN_HANDOFF_REQUIRED,
    CONFIRMATION_CALL_REQUESTED,
    REPAIR_STATUS_UPDATED,
)


def enqueue_event(
    session: AsyncSession,
    event_type: str,
    payload: dict[str, Any],
    *,
    event_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> NotificationOutbox:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown event type: {event_type}")
    row = NotificationOutbox(
        event_id=event_id or uuid.uuid4(),
        event_type=event_type,
        payload=payload,
        status="pending",
        attempts=0,
        next_attempt_at=now or now_utc(),
    )
    session.add(row)
    return row
