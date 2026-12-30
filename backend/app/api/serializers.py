"""API serializers for operational entities."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.extraction import APPLIANCE_LABELS
from app.core.timeutil import local_date_of, now_utc, slot_label_for
from app.models import (
    Appointment,
    CallAttempt,
    Customer,
    RepairRequest,
    Technician,
)
from app.services.jobs import timeline_for, tracking_state


async def appointment_dict(
    session: AsyncSession,
    appt: Appointment,
    *,
    attempts_by_id: dict | None = None,
    include_customer: bool = False,
    include_technician_contact: bool = False,
) -> dict[str, Any]:
    rr = await session.get(RepairRequest, appt.repair_request_id)
    tech = await session.get(Technician, appt.technician_id) if appt.technician_id else None
    customer = await session.get(Customer, appt.customer_id) if include_customer else None
    data: dict[str, Any] = {
        "id": str(appt.id),
        "reference": appt.reference,
        "status": appt.status,
        "job_status": appt.job_status,
        "availability_status": appt.availability_status,
        "tracking": tracking_state(appt),
        "timeline": timeline_for(appt),
        "slot_start": appt.slot_start.isoformat(),
        "slot_end": appt.slot_end.isoformat(),
        "date": local_date_of(appt.slot_start).isoformat(),
        "slot_label": slot_label_for(appt.slot_start),
        "appliance": rr.appliance_category if rr else "other",
        "appliance_label": APPLIANCE_LABELS.get(rr.appliance_category, "Appliance") if rr else "Appliance",
        "brand": rr.brand if rr else None,
        "problem": rr.problem_description if rr else "",
        "address": rr.address if rr else "",
        "landmark": rr.landmark if rr else None,
        "urgency": rr.urgency if rr else "normal",
        "language": rr.language if rr else "en",
        "channel": rr.channel if rr else "chat",
        "notes": appt.notes,
        "cancel_reason": appt.cancel_reason,
        "repair_request_id": str(appt.repair_request_id),
        "repair_request_reference": rr.reference if rr else None,
        "technician": ({"id": str(tech.id), "name": tech.display_name} if tech else None),
        "created_at": appt.created_at.isoformat() if appt.created_at else None,
        "updated_at": appt.updated_at.isoformat() if appt.updated_at else None,
        "confirmed_at": appt.confirmed_at.isoformat() if appt.confirmed_at else None,
        "acknowledged_at": appt.acknowledged_at.isoformat() if appt.acknowledged_at else None,
        "completed_at": appt.completed_at.isoformat() if appt.completed_at else None,
    }
    if include_technician_contact and tech is not None:
        data["technician"]["phone"] = tech.phone
    if customer is not None:
        data["customer"] = {
            "id": str(customer.id),
            "name": customer.user.full_name if customer.user else "",
            "phone": customer.user.phone if customer.user else None,
            "email": customer.user.email if customer.user else None,
            "preferred_language": customer.preferred_language,
        }
    attempts = (
        attempts_by_id.get(appt.id, [])[:3]
        if attempts_by_id is not None
        else (
            await session.execute(
                select(CallAttempt)
                .where(CallAttempt.appointment_id == appt.id)
                .order_by(CallAttempt.created_at.desc())
                .limit(3)
            )
        )
        .scalars()
        .all()
    )
    data["call_attempts"] = [
        {
            "id": str(a.id),
            "conversation_id": a.conversation_id,
            "mode": a.mode,
            "provider": a.provider,
            "status": a.status,
            "attempt_number": a.attempt_number,
            "outcome": a.outcome,
            "created_at": a.created_at.isoformat(),
        }
        for a in attempts
    ]
    active = next(
        (
            a
            for a in attempts
            if a.status in ("initiated", "in_progress")
            and (not a.next_attempt_at or a.next_attempt_at <= now_utc())
            and appt.status not in ("cancelled", "completed", "unable_to_complete")
        ),
        None,
    )
    data["active_call"] = (
        {
            "id": str(active.id),
            "conversation_id": active.conversation_id,
            "mode": active.mode,
            "status": active.status,
            "attempt_number": active.attempt_number,
        }
        if active
        else None
    )
    return data


async def repair_request_dict(session: AsyncSession, rr: RepairRequest) -> dict[str, Any]:
    appt = (
        await session.execute(select(Appointment).where(Appointment.repair_request_id == rr.id))
    ).scalar_one_or_none()
    out = {
        "id": str(rr.id),
        "reference": rr.reference,
        "appliance_category": rr.appliance_category,
        "appliance_label": APPLIANCE_LABELS.get(rr.appliance_category, "Appliance"),
        "brand": rr.brand,
        "problem_description": rr.problem_description,
        "address": rr.address,
        "landmark": rr.landmark,
        "preferred_date": rr.preferred_date.isoformat(),
        "preferred_slot": rr.preferred_slot,
        "urgency": rr.urgency,
        "language": rr.language,
        "channel": rr.channel,
        "status": rr.status,
        "created_at": rr.created_at.isoformat() if rr.created_at else None,
        "appointment_id": str(appt.id) if appt else None,
        "appointment_reference": appt.reference if appt else None,
        "appointment_status": appt.status if appt else None,
    }
    return out


async def appointment_page(session, visits, *, customers=False, contact=False):
    """Batch related records and retain strong references for the session identity map."""
    from sqlalchemy.orm import noload

    if not visits:
        return []
    tech_ids = {a.technician_id for a in visits if a.technician_id}
    related = list(await session.scalars(select(Technician).where(Technician.id.in_(tech_ids))))
    if customers:
        related.extend(await session.scalars(select(Customer).where(Customer.id.in_({a.customer_id for a in visits}))))
    attempts = await session.scalars(
        select(CallAttempt)
        .options(noload(CallAttempt.responses))
        .where(CallAttempt.appointment_id.in_([a.id for a in visits]))
        .order_by(CallAttempt.created_at.desc())
    )
    grouped: dict = {}
    for attempt in attempts:
        grouped.setdefault(attempt.appointment_id, []).append(attempt)
    return [
        await appointment_dict(
            session, a, include_customer=customers, include_technician_contact=contact, attempts_by_id=grouped
        )
        for a in visits
    ]
