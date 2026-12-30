"""Waiting-list allocation with expiring provisional offers.

Rules:
- when an appointment is cancelled, the freed slot is offered to an eligible
  waiting-list customer (same appliance category, preferred date/slot compatible)
- the customer must accept before the offer expiry; nothing is confirmed silently
- ranking: slot match, date match, urgency, then first-come order
- duplicate offers are prevented by unique partial indexes
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import new_reference
from app.core.timeutil import local_date_of, now_utc, slot_label_for
from app.models import (
    Appointment,
    Customer,
    RepairRequest,
    WaitingList,
    WaitingListOffer,
)
from app.services import outbox, scheduling


def _offer_message(slot_day, slot_label: str, expires_at) -> str:
    return (
        f"A slot opened for {slot_day.isoformat()}, {slot_label}. "
        f"Accept this offer before {expires_at.astimezone().strftime('%H:%M')} "
        "to confirm the visit."
    )


async def create_offer_for_cancelled(
    session: AsyncSession,
    *,
    cancelled_appointment_id,
    exclude_waiting_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any] | None:
    res = await session.execute(select(Appointment).where(Appointment.id == cancelled_appointment_id))
    cancelled = res.scalar_one_or_none()
    if cancelled is None or cancelled.status != "cancelled":
        return None
    rr = await session.get(RepairRequest, cancelled.repair_request_id)
    if rr is None:
        return None

    slot_day = local_date_of(cancelled.slot_start)
    slot_label = slot_label_for(cancelled.slot_start)

    # Do not create a second active offer for the same cancelled appointment.
    existing = (
        await session.execute(
            select(WaitingListOffer.id).where(
                WaitingListOffer.cancelled_appointment_id == cancelled.id,
                WaitingListOffer.status == "offered",
            )
        )
    ).first()
    if existing is not None:
        return None

    stmt = select(WaitingList).where(
        WaitingList.status == "active",
        WaitingList.id.not_in(
            select(WaitingListOffer.waiting_list_id).where(WaitingListOffer.cancelled_appointment_id == cancelled.id)
        ),
        WaitingList.appliance_category == rr.appliance_category,
        WaitingList.preferred_date <= slot_day,
        or_(WaitingList.preferred_slot == slot_label, WaitingList.preferred_slot.is_(None)),
    )
    if exclude_waiting_ids:
        stmt = stmt.where(WaitingList.id.not_in(exclude_waiting_ids))
    stmt = (
        stmt.order_by(
            (WaitingList.preferred_slot == slot_label).desc().nulls_last(),
            (WaitingList.preferred_date == slot_day).desc(),
            (WaitingList.urgency == "urgent").desc(),
            WaitingList.created_at,
            WaitingList.id,
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    chosen = (await session.execute(stmt)).scalar_one_or_none()
    if chosen is None:
        return None

    if cancelled.slot_start <= now_utc():
        return None
    tech_candidates = await scheduling.eligible_technicians(
        session,
        appliance=rr.appliance_category,
        day=slot_day,
        slot_label=slot_label,
        address=chosen.address,
    )
    if not tech_candidates:
        return None
    technician = next(
        (row for row in tech_candidates if row["technician_id"] == str(cancelled.technician_id)),
        tech_candidates[0],
    )
    technician_id = uuid.UUID(technician["technician_id"])

    expires_at = min(cancelled.slot_start, now_utc() + timedelta(minutes=settings.reservation_expiry_minutes))
    reason = (
        f"slot_match={chosen.preferred_slot == slot_label}; "
        f"date_match={chosen.preferred_date == slot_day}; "
        f"urgency={chosen.urgency}; rank=1"
    )
    offer = WaitingListOffer(
        waiting_list_id=chosen.id,
        cancelled_appointment_id=cancelled.id,
        technician_id=technician_id,
        slot_start=cancelled.slot_start,
        slot_end=cancelled.slot_end,
        status="offered",
        expires_at=expires_at,
        reason=reason,
    )
    session.add(offer)
    chosen.status = "offered"
    await session.flush()

    body = _offer_message(slot_day, slot_label, expires_at)
    outbox.enqueue_event(
        session,
        outbox.WAITLIST_OFFER_CREATED,
        {
            "recipient_customer_id": str(chosen.customer_id),
            "title": "A repair slot is available",
            "body": body,
            "data": {
                "offer_id": str(offer.id),
                "appointment_reference": cancelled.reference,
                "slot": slot_label,
                "date": slot_day.isoformat(),
                "expires_at": expires_at.isoformat(),
            },
            "offer_id": str(offer.id),
        },
    )
    return {
        "offer_id": str(offer.id),
        "waiting_list_id": str(chosen.id),
        "customer_id": str(chosen.customer_id),
        "slot_start": offer.slot_start.isoformat(),
        "slot_end": offer.slot_end.isoformat(),
        "slot_label": slot_label,
        "date": slot_day.isoformat(),
        "expires_at": expires_at.isoformat(),
        "reason": reason,
        "technician_id": str(technician_id),
    }


async def accept_offer(session: AsyncSession, offer_id, customer_id) -> dict[str, Any]:
    res = await session.execute(
        select(WaitingListOffer)
        .where(WaitingListOffer.id == offer_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    offer = res.scalar_one_or_none()
    if offer is None:
        return {"status": "not_found"}
    wl = await session.get(WaitingList, offer.waiting_list_id)
    if wl is None or wl.customer_id != customer_id:
        return {"status": "forbidden"}
    if offer.status != "offered":
        return {"status": "not_offered", "offer_status": offer.status}
    if offer.expires_at <= now_utc():
        await _close_offer(session, offer, "expired")
        return {"status": "expired"}

    slot_day = local_date_of(offer.slot_start)
    slot_label = slot_label_for(offer.slot_start)
    eligible = await scheduling.eligible_technicians(
        session,
        appliance=wl.appliance_category,
        day=slot_day,
        slot_label=slot_label,
        address=wl.address,
    )
    if not eligible:
        return {"status": "slot_unavailable"}
    preferred = next((row for row in eligible if row["technician_id"] == str(offer.technician_id)), eligible[0])
    appt_reference = new_reference("RF")
    rr = RepairRequest(
        reference=new_reference("RF"),
        customer_id=wl.customer_id,
        appliance_category=wl.appliance_category,
        problem_description=wl.problem_description,
        address=wl.address,
        landmark=wl.landmark,
        preferred_date=slot_day,
        preferred_slot=slot_label,
        urgency=wl.urgency,
        language=wl.language,
        channel="waiting_list",
        status="confirmed",
    )
    session.add(rr)
    await session.flush()

    appt = Appointment(
        reference=appt_reference,
        repair_request_id=rr.id,
        customer_id=wl.customer_id,
        technician_id=uuid.UUID(preferred["technician_id"]),
        slot_start=offer.slot_start,
        slot_end=offer.slot_end,
        status="pending_confirmation",
        availability_status="confirmed",
    )
    session.add(appt)
    await session.flush()

    confirm = await scheduling.confirm_appointment(
        session,
        appt.id,
        actor="waiting_list",
        reason=f"waiting-list offer {offer.id} accepted",
    )
    if confirm["status"] not in ("confirmed", "already_confirmed"):
        return {"status": "slot_unavailable", "detail": confirm}

    offer.status = "accepted"
    offer.responded_at = now_utc()
    offer.new_appointment_id = appt.id
    wl.status = "scheduled"

    outbox.enqueue_event(
        session,
        outbox.WAITLIST_CUSTOMER_ASSIGNED,
        {
            "recipient_customer_id": str(wl.customer_id),
            "title": f"Visit confirmed from waiting list — {appt.reference}",
            "body": (f"Your waiting-list offer is accepted. Visit confirmed for {slot_day.isoformat()}, {slot_label}."),
            "data": {
                "appointment_id": str(appt.id),
                "reference": appt.reference,
                "slot": slot_label,
                "date": slot_day.isoformat(),
                "offer_id": str(offer.id),
            },
        },
    )
    await session.flush()
    return {
        "status": "accepted",
        "offer_id": str(offer.id),
        "appointment_id": str(appt.id),
        "reference": appt.reference,
        "technician_id": confirm.get("technician_id"),
        "technician_name": confirm.get("technician_name"),
        "date": slot_day.isoformat(),
        "slot_label": slot_label,
    }


async def _close_offer(session: AsyncSession, offer: WaitingListOffer, new_status: str) -> None:
    offer.status = new_status
    offer.responded_at = now_utc()
    wl = await session.get(WaitingList, offer.waiting_list_id)
    if wl is not None and wl.status == "offered":
        wl.status = "active"


async def decline_offer(session: AsyncSession, offer_id, customer_id) -> dict[str, Any]:
    res = await session.execute(
        select(WaitingListOffer)
        .where(WaitingListOffer.id == offer_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    offer = res.scalar_one_or_none()
    if offer is None:
        return {"status": "not_found"}
    wl = await session.get(WaitingList, offer.waiting_list_id)
    if wl is None or wl.customer_id != customer_id:
        return {"status": "forbidden"}
    if offer.status != "offered":
        return {"status": "not_offered", "offer_status": offer.status}
    await _close_offer(session, offer, "declined")
    await session.flush()
    next_offer = await create_offer_for_cancelled(
        session,
        cancelled_appointment_id=offer.cancelled_appointment_id,
        exclude_waiting_ids=[wl.id],
    )
    return {"status": "declined", "next_offer": next_offer}


async def expire_offers(session: AsyncSession, limit: int = 20) -> int:
    rows = (
        (
            await session.execute(
                select(WaitingListOffer)
                .where(WaitingListOffer.status == "offered", WaitingListOffer.expires_at <= now_utc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    count = 0
    for offer in rows:
        wl = await session.get(WaitingList, offer.waiting_list_id)
        await _close_offer(session, offer, "expired")
        await session.flush()
        await create_offer_for_cancelled(
            session,
            cancelled_appointment_id=offer.cancelled_appointment_id,
            exclude_waiting_ids=[wl.id] if wl else None,
        )
        count += 1
    if count:
        await session.commit()
    return count


async def customer_for_user(session: AsyncSession, user_id) -> Customer | None:
    res = await session.execute(select(Customer).where(Customer.user_id == user_id))
    return res.scalar_one_or_none()
