"""Repair request and confirmation-call creation services."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import new_reference
from app.core.timeutil import (
    SLOT_LABELS,
    local_date_of,
    now_utc,
    slot_bounds,
    slot_label_for,
    today_local,
)
from app.integrations.telephony import provider_for_mode
from app.models import (
    Appointment,
    CallAttempt,
    Customer,
    CustomerContactPreference,
    RepairRequest,
)
from app.services import audit, outbox, scheduling


async def get_or_create_preferences(session: AsyncSession, customer_id) -> CustomerContactPreference:
    prefs = (
        await session.execute(
            select(CustomerContactPreference).where(
                CustomerContactPreference.customer_id == customer_id
            )
        )
    ).scalar_one_or_none()
    if prefs is None:
        prefs = CustomerContactPreference(customer_id=customer_id)
        session.add(prefs)
        await session.flush()
    return prefs


async def suppress_pending_calls(session: AsyncSession, customer_id) -> None:
    pending = await session.scalars(select(CallAttempt).where(
        CallAttempt.customer_id == customer_id, CallAttempt.status.in_(("initiated", "ringing"))
    ).with_for_update())
    for attempt in pending:
        attempt.status = "suppressed"
        attempt.outcome = "opted_out"
        attempt.next_attempt_at = None


async def appointment_snapshot(session: AsyncSession, appt: Appointment) -> dict[str, Any]:
    rr = await session.get(RepairRequest, appt.repair_request_id)
    prefs = (
        await session.execute(
            select(CustomerContactPreference).where(
                CustomerContactPreference.customer_id == appt.customer_id
            )
        )
    ).scalar_one_or_none()
    return {
        "slot_label": slot_label_for(appt.slot_start),
        "date": local_date_of(appt.slot_start).isoformat(),
        "reference": appt.reference,
        "appliance": rr.appliance_category if rr else "other",
        "appliance_label": (rr.appliance_category if rr else "other").replace("_", " ").title(),
        "problem": rr.problem_description if rr else "",
        "address": rr.address if rr else "",
        "landmark": rr.landmark if rr else None,
        "do_not_call": bool(prefs.do_not_call) if prefs else False,
        "consent_confirmation_contact": bool(prefs.consent_confirmation_contact) if prefs else True,
    }


async def create_repair_request(
    session: AsyncSession,
    *,
    customer: Customer,
    appliance_category: str,
    problem_description: str,
    address: str,
    landmark: str | None,
    preferred_date: date,
    preferred_slot: str,
    brand: str | None = None,
    urgency: str = "normal",
    language: str = "en",
    channel: str = "form",
    actor_user_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    if appliance_category not in (
        "washing_machine", "refrigerator", "air_conditioner", "television",
        "microwave", "water_purifier", "other",
    ):
        return {"ok": False, "code": "invalid_appliance", "message": "Unsupported appliance category."}
    if preferred_slot not in SLOT_LABELS:
        return {"ok": False, "code": "invalid_slot", "message": "Unsupported time slot."}
    if preferred_date < today_local():
        return {"ok": False, "code": "invalid_date", "message": "Preferred date is in the past."}
    start, end = slot_bounds(preferred_date, preferred_slot)
    if preferred_date == today_local() and start <= now_utc():
        return {"ok": False, "code": "slot_past", "message": "That slot has already started."}

    candidates = await scheduling.eligible_technicians(
        session,
        appliance=appliance_category,
        day=preferred_date,
        slot_label=preferred_slot,
        address=address,
    )
    if not candidates:
        alternatives = await scheduling.alternative_slots(
            session,
            day=preferred_date,
            appliance=appliance_category,
            address=address,
        )
        return {
            "ok": False,
            "code": "slot_unavailable",
            "message": "The requested slot is already full. Choose an available alternative.",
            "alternatives": alternatives,
        }

    prefs = await get_or_create_preferences(session, customer.id)
    rr = RepairRequest(
        reference=new_reference("RR"),
        customer_id=customer.id,
        appliance_category=appliance_category,
        brand=brand,
        problem_description=problem_description.strip(),
        address=address.strip(),
        landmark=landmark.strip() if landmark else None,
        preferred_date=preferred_date,
        preferred_slot=preferred_slot,
        urgency=urgency if urgency in ("normal", "urgent") else "normal",
        language=language if language in ("en", "hi", "mixed") else "en",
        channel=channel,
        status="pending_confirmation",
    )
    session.add(rr)
    await session.flush()

    appt = Appointment(
        reference=new_reference("RF"),
        repair_request_id=rr.id,
        customer_id=customer.id,
        slot_start=start,
        slot_end=end,
        status="pending_confirmation",
        availability_status="pending",
    )
    session.add(appt)
    await session.flush()

    attempt = await create_confirmation_call(
        session, appt, actor="system", actor_user_id=actor_user_id, correlation_id=correlation_id
    )
    audit.record_audit(
        session,
        action="repair_request_created",
        entity_type="appointment",
        entity_id=str(appt.id),
        actor_user_id=actor_user_id,
        actor_role="customer",
        correlation_id=correlation_id,
        meta={"reference": appt.reference, "slot": preferred_slot, "date": preferred_date.isoformat()},
    )
    return {
        "ok": True,
        "appointment": appt,
        "repair_request": rr,
        "call_attempt": attempt,
        "consent_confirmation_contact": prefs.consent_confirmation_contact,
        "do_not_call": prefs.do_not_call,
    }


async def create_confirmation_call(
    session: AsyncSession,
    appt: Appointment,
    *,
    mode: str | None = None,
    actor: str = "system",
    actor_user_id: str | None = None,
    correlation_id: str | None = None,
) -> CallAttempt:
    """Create a call attempt and enqueue the confirmation request event.

    A do-not-call preference blocks automated calls: the attempt is recorded as
    suppressed and no call is made. Appointment state is not changed.
    """
    prefs = await get_or_create_preferences(session, appt.customer_id)
    chosen_mode = mode if mode in ("text_simulation", "in_app_voice", "telephone") else settings.calling_mode
    provider = provider_for_mode(chosen_mode)
    existing = (
        await session.execute(
            select(func.count())
            .select_from(CallAttempt)
            .where(CallAttempt.appointment_id == appt.id)
        )
    ).scalar_one()

    if prefs.do_not_call or not prefs.consent_confirmation_contact:
        attempt = CallAttempt(
            appointment_id=appt.id,
            customer_id=appt.customer_id,
            conversation_id=f"call-{uuid.uuid4().hex[:20]}",
            mode=chosen_mode,
            provider="suppressed",
            status="suppressed",
            attempt_number=existing + 1,
            outcome="opted_out" if prefs.do_not_call else "consent_declined",
        )
        session.add(attempt)
        await session.flush()
        audit.record_audit(
            session,
            action="confirmation_call_suppressed",
            entity_type="call_attempt",
            entity_id=str(attempt.id),
            actor_user_id=actor_user_id,
            actor_role=actor,
            correlation_id=correlation_id,
            meta={"reason": "do_not_call" if prefs.do_not_call else "consent_declined"},
        )
        return attempt

    attempt = CallAttempt(
        appointment_id=appt.id,
        customer_id=appt.customer_id,
        conversation_id=f"call-{uuid.uuid4().hex[:20]}",
        mode=chosen_mode,
        provider=provider,
        status="initiated",
        attempt_number=existing + 1,
    )
    session.add(attempt)
    await session.flush()
    outbox.enqueue_event(
        session,
        outbox.CONFIRMATION_CALL_REQUESTED,
        {
            "recipient_customer_id": str(appt.customer_id),
            "title": f"Confirmation call for {appt.reference}",
            "body": (
                "A RepairFlow AI confirmation call is ready. Open Bookings to answer it: "
                "press 1 to confirm, 2 to cancel, 3 to reschedule."
            ),
            "data": {
                "appointment_id": str(appt.id),
                "reference": appt.reference,
                "call_attempt_id": str(attempt.id),
                "conversation_id": attempt.conversation_id,
                "mode": chosen_mode,
            },
        },
    )
    audit.record_audit(
        session,
        action="confirmation_call_requested",
        entity_type="call_attempt",
        entity_id=str(attempt.id),
        actor_user_id=actor_user_id,
        actor_role=actor,
        correlation_id=correlation_id,
        meta={"appointment": appt.reference, "mode": chosen_mode, "provider": provider},
    )
    return attempt
