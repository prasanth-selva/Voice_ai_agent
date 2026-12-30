"""Deterministic, explainable scheduling engine.

Rules:
- technician must have the appliance skill
- technician must be available (is_available, working hours, weekly availability)
- no overlapping active appointment for the technician (checked here AND enforced
  by the PostgreSQL exclusion constraint `ex_appointments_technician_overlap`)
- daily workload must stay below max_daily_jobs
- ranking: skill match, workload balance, service-area compatibility
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from app.core.timeutil import (
    SLOT_LABELS,
    business_tz,
    day_bounds_utc,
    local_date_of,
    now_utc,
    slot_bounds,
    slot_label_for,
    today_local,
)
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    RepairRequest,
    ScheduleAssignment,
    Technician,
    TechnicianAvailability,
)
from app.services import outbox

ACTIVE_STATUSES = ("pending_confirmation", "confirmed", "rescheduling_required", "human_assistance_required")
BUSY_STATUSES = (*ACTIVE_STATUSES, "completed")


async def _technician_row(session: AsyncSession, technician_id) -> Technician | None:
    res = await session.execute(select(Technician).where(Technician.id == technician_id))
    return res.scalar_one_or_none()


def _local_times(start: datetime, end: datetime) -> tuple[Any, Any]:
    tz = business_tz()
    return start.astimezone(tz).time(), end.astimezone(tz).time()


async def eligible_technicians(
    session: AsyncSession,
    *,
    appliance: str,
    day: date,
    slot_label: str,
    address: str = "",
    exclude_appointment_id=None,
) -> list[dict[str, Any]]:
    start, end = slot_bounds(day, slot_label)
    weekday = day.weekday()
    local_start_time, local_end_time = _local_times(start, end)
    day_start, day_end = day_bounds_utc(day)

    rows = await session.execute(select(Technician).where(Technician.is_available.is_(True)))
    technicians = rows.scalars().unique().all()
    eligible: list[dict[str, Any]] = []
    address_l = (address or "").lower()

    windows = {
        a.technician_id: a
        for a in await session.scalars(
            select(TechnicianAvailability).where(TechnicianAvailability.day_of_week == weekday)
        )
    }
    day_jobs = select(
        Appointment.technician_id, Appointment.slot_start, Appointment.slot_end, Appointment.status
    ).where(Appointment.slot_start < day_end, Appointment.slot_end > day_start, Appointment.status.in_(BUSY_STATUSES))
    if exclude_appointment_id:
        day_jobs = day_jobs.where(Appointment.id != exclude_appointment_id)
    loads: dict = {}
    occupied = set()
    for tid, left, right, status in await session.execute(day_jobs):
        loads[tid] = loads.get(tid, 0) + 1
        if status in ACTIVE_STATUSES and left < end and right > start:
            occupied.add(tid)

    for tech in technicians:
        skills = {s.category for s in tech.skills}
        if appliance != "other" and appliance not in skills:
            continue
        if not (tech.work_start <= local_start_time and local_end_time <= tech.work_end):
            continue
        av_row = windows.get(tech.id)
        if av_row is None or not (av_row.start_time <= local_start_time and local_end_time <= av_row.end_time):
            continue
        if tech.id in occupied:
            continue
        load = loads.get(tech.id, 0)
        if load >= tech.max_daily_jobs:
            continue

        area_parts = [p.strip().lower() for p in (tech.service_area or "").split(",") if p.strip()]
        area_match = any(part in address_l for part in area_parts)
        score = 50.0 + (tech.max_daily_jobs - load) * 8.0 + (15.0 if area_match else 0.0)
        reason = (
            f"skill={appliance}; load={load}/{tech.max_daily_jobs}; "
            f"area={'match' if area_match else 'any'}; score={score:.1f}"
        )
        eligible.append(
            {
                "technician_id": str(tech.id),
                "name": tech.display_name,
                "user_id": str(tech.user_id),
                "service_area": tech.service_area,
                "load": int(load),
                "max_daily_jobs": tech.max_daily_jobs,
                "area_match": area_match,
                "score": score,
                "reason": reason,
            }
        )

    eligible.sort(key=lambda c: (-c["score"], c["load"], c["name"]))
    return eligible


async def alternative_slots(
    session: AsyncSession,
    *,
    day: date,
    appliance: str,
    address: str = "",
    exclude_appointment_id=None,
    limit: int = 3,
) -> list[str]:
    out: list[str] = []
    for label in SLOT_LABELS:
        start, _ = slot_bounds(day, label)
        if day == today_local() and start <= now_utc():
            continue
        candidates = await eligible_technicians(
            session,
            appliance=appliance,
            day=day,
            slot_label=label,
            address=address,
            exclude_appointment_id=exclude_appointment_id,
        )
        if candidates:
            out.append(label)
        if len(out) >= limit:
            break
    return out


def _history(
    appt: Appointment, from_status: str | None, to_status: str, actor: str, reason: str
) -> AppointmentStatusHistory:
    return AppointmentStatusHistory(
        appointment_id=appt.id,
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        reason=reason[:240],
    )


async def _lock_appointment(session: AsyncSession, appointment_id) -> Appointment | None:
    res = await session.execute(
        select(Appointment)
        .execution_options(populate_existing=True)
        .options(noload(Appointment.repair_request))
        .where(Appointment.id == appointment_id)
        .with_for_update()
    )
    return res.scalar_one_or_none()


async def _repair_request(session: AsyncSession, appointment: Appointment) -> RepairRequest:
    rr = await session.get(RepairRequest, appointment.repair_request_id)
    assert rr is not None
    return rr


async def confirm_appointment(
    session: AsyncSession,
    appointment_id,
    *,
    actor: str = "calling_agent",
    reason: str = "customer_confirmed",
    slot_start: datetime | None = None,
    slot_end: datetime | None = None,
    availability_status: str = "confirmed",
    exclude_technician_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Confirm an appointment and assign a technician inside one transaction.

    The caller commits. Returns a result dictionary with `status`:
    confirmed | already_confirmed | already_cancelled | no_technician | slot_conflict
    """
    appt = await _lock_appointment(session, appointment_id)
    if appt is None:
        return {"status": "not_found"}
    if appt.status == "confirmed":
        return {"status": "already_confirmed", "appointment_id": str(appt.id), "reference": appt.reference}
    if appt.status == "cancelled":
        return {"status": "already_cancelled", "appointment_id": str(appt.id), "reference": appt.reference}
    if appt.status == "unable_to_complete" or appt.job_status in ("on_the_way", "arrived", "in_progress"):
        return {"status": "visit_locked"}
    if appt.status == "completed":
        return {"status": "already_completed", "appointment_id": str(appt.id), "reference": appt.reference}

    rr = await _repair_request(session, appt)
    if slot_start is not None and slot_end is not None:
        appt.slot_start, appt.slot_end = slot_start, slot_end
    day = local_date_of(appt.slot_start)
    slot_label = slot_label_for(appt.slot_start)

    excluded = exclude_technician_ids or set()
    selected: dict[str, Any] | None = None
    if appt.technician_id is not None and appt.technician_id not in excluded:
        tech = await _technician_row(session, appt.technician_id)
        if tech is None or not tech.is_available:
            appt.technician_id = None
        else:
            conflict = (
                await session.execute(
                    select(func.count())
                    .select_from(Appointment)
                    .where(
                        Appointment.technician_id == tech.id,
                        Appointment.id != appt.id,
                        Appointment.status.in_(ACTIVE_STATUSES),
                        Appointment.slot_start < appt.slot_end,
                        Appointment.slot_end > appt.slot_start,
                    )
                )
            ).scalar_one()
            if conflict == 0:
                selected = {
                    "technician_id": str(tech.id),
                    "user_id": str(tech.user_id),
                    "name": tech.display_name,
                    "score": 100.0,
                    "reason": "kept pre-reserved technician",
                }
            else:
                appt.technician_id = None

    if selected is None:
        candidates = await eligible_technicians(
            session,
            appliance=rr.appliance_category,
            day=day,
            slot_label=slot_label,
            address=rr.address,
            exclude_appointment_id=appt.id,
        )
        candidates = [c for c in candidates if uuid.UUID(c["technician_id"]) not in excluded]
        if not candidates:
            return {
                "status": "no_technician",
                "appointment_id": str(appt.id),
                "reference": appt.reference,
                "alternatives": await alternative_slots(
                    session,
                    day=day,
                    appliance=rr.appliance_category,
                    address=rr.address,
                    exclude_appointment_id=appt.id,
                ),
            }
        selected = candidates[0]

    old_status = appt.status
    if exclude_technician_ids is not None:
        # The caller passes a mutable set so it knows which technician failed a race.
        exclude_technician_ids.add(uuid.UUID(selected["technician_id"]))
    appt.technician_id = uuid.UUID(selected["technician_id"])
    appt.status = "confirmed"
    appt.job_status = "assigned"
    appt.availability_status = availability_status
    appt.confirmed_at = now_utc()
    rr.status = "confirmed"
    session.add(_history(appt, old_status, "confirmed", actor, reason))
    session.add(
        ScheduleAssignment(
            appointment_id=appt.id,
            technician_id=uuid.UUID(selected["technician_id"]),
            slot_start=appt.slot_start,
            slot_end=appt.slot_end,
            score=float(selected["score"]),
            reason=selected["reason"],
        )
    )
    try:
        await session.flush()
    except IntegrityError:
        # The exclusion constraint caught a concurrent overlap. Roll back this
        # unit of work; caller will rollback the transaction.
        raise

    events = _confirmation_events(appt, rr, selected)
    for event_type, payload in events:
        outbox.enqueue_event(session, event_type, payload)

    return {
        "status": "confirmed",
        "appointment_id": str(appt.id),
        "reference": appt.reference,
        "technician_id": selected["technician_id"],
        "technician_name": selected["name"],
        "slot_start": appt.slot_start.isoformat(),
        "slot_end": appt.slot_end.isoformat(),
        "slot_label": slot_label_for(appt.slot_start),
        "reason": selected["reason"],
    }


def _confirmation_events(
    appt: Appointment, rr: RepairRequest, selected: dict[str, Any]
) -> list[tuple[str, dict[str, Any]]]:
    slot_label = slot_label_for(appt.slot_start)
    day = local_date_of(appt.slot_start).isoformat()
    customer_payload = {
        "recipient_customer_id": str(appt.customer_id),
        "title": f"Appointment confirmed — {appt.reference}",
        "body": f"Your {rr.appliance_category.replace('_', ' ')} visit is confirmed for {day}, {slot_label}.",
        "data": {
            "appointment_id": str(appt.id),
            "reference": appt.reference,
            "slot": slot_label,
            "date": day,
        },
        "appointment_id": str(appt.id),
        "reference": appt.reference,
    }

    tech_payload = {
        "recipient_technician_id": str(selected["technician_id"]),
        "title": f"New confirmed repair assignment — {appt.reference}",
        "body": (
            f"Booking: {appt.reference}\n"
            f"Appliance: {rr.appliance_category.replace('_', ' ')}\n"
            f"Problem: {rr.problem_description}\n"
            f"Time: {day}, {slot_label}\n"
            f"Customer availability: confirmed"
        ),
        "data": {
            "appointment_id": str(appt.id),
            "reference": appt.reference,
            "slot": slot_label,
            "date": day,
            "appliance": rr.appliance_category,
            "problem": rr.problem_description,
            "availability": "confirmed",
        },
        "telegram": {
            "technician_id": str(selected["technician_id"]),
            "text": (
                "New confirmed repair assignment\n\n"
                f"Booking: {appt.reference}\n"
                f"Appliance: {rr.appliance_category.replace('_', ' ')}\n"
                f"Problem: {rr.problem_description}\n"
                f"Time: {day}, {slot_label}\n\n"
                "Customer availability: Confirmed"
            ),
            "appointment_id": str(appt.id),
        },
    }
    return [
        (outbox.APPOINTMENT_CONFIRMED, customer_payload),
        (outbox.TECHNICIAN_ASSIGNED, tech_payload),
    ]


def _release_notice(session, appt, action):
    text = f"{action} — {appt.reference}, {local_date_of(appt.slot_start)} {slot_label_for(appt.slot_start)}."
    text += " Remove this slot from your schedule."
    outbox.enqueue_event(
        session,
        outbox.APPOINTMENT_CANCELLED if action == "Cancelled" else outbox.TECHNICIAN_ASSIGNMENT_CHANGED,
        {
            "recipient_technician_id": str(appt.technician_id),
            "title": f"{action} — {appt.reference}",
            "body": text,
            "telegram": {"technician_id": str(appt.technician_id), "text": text},
        },
    )


async def cancel_appointment(
    session: AsyncSession,
    appointment_id,
    *,
    actor: str = "calling_agent",
    reason: str = "customer_cancelled",
) -> dict[str, Any]:
    appt = await _lock_appointment(session, appointment_id)
    if appt is None:
        return {"status": "not_found"}
    if appt.status == "cancelled":
        return {"status": "already_cancelled", "appointment_id": str(appt.id), "reference": appt.reference}
    if appt.status == "unable_to_complete" or appt.job_status in ("on_the_way", "arrived", "in_progress"):
        return {"status": "visit_locked"}
    if appt.status == "completed":
        return {"status": "already_completed", "appointment_id": str(appt.id), "reference": appt.reference}

    rr = await _repair_request(session, appt)
    old_status = appt.status
    freed = {
        "technician_id": str(appt.technician_id) if appt.technician_id else None,
        "slot_start": appt.slot_start,
        "slot_end": appt.slot_end,
        "slot_label": slot_label_for(appt.slot_start),
        "day": local_date_of(appt.slot_start),
        "appliance": rr.appliance_category,
        "address": rr.address,
    }
    if appt.technician_id:
        _release_notice(session, appt, "Cancelled")
    appt.status = "cancelled"
    appt.job_status = None
    appt.cancel_reason = reason[:200]
    rr.status = "cancelled"
    session.add(_history(appt, old_status, "cancelled", actor, reason))

    released_at = now_utc()
    assignments = (
        (
            await session.execute(
                select(ScheduleAssignment).where(
                    ScheduleAssignment.appointment_id == appt.id,
                    ScheduleAssignment.released_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for a in assignments:
        a.released_at = released_at

    await session.flush()
    outbox.enqueue_event(
        session,
        outbox.APPOINTMENT_CANCELLED,
        {
            "recipient_customer_id": str(appt.customer_id),
            "title": f"Appointment cancelled — {appt.reference}",
            "body": (
                f"Your appointment {appt.reference} for {freed['day'].isoformat()}, {freed['slot_label']} is cancelled."
            ),
            "data": {"appointment_id": str(appt.id), "reference": appt.reference},
            "appointment_id": str(appt.id),
            "reference": appt.reference,
        },
    )
    return {
        "status": "cancelled",
        "appointment_id": str(appt.id),
        "reference": appt.reference,
        "freed": freed,
    }


async def reschedule_appointment(
    session: AsyncSession,
    appointment_id,
    *,
    new_day: date,
    new_slot: str,
    actor: str = "calling_agent",
    reason: str = "customer_rescheduled",
) -> dict[str, Any]:
    if new_slot not in SLOT_LABELS:
        raise ValueError(f"unsupported slot: {new_slot}")
    if new_day < today_local():
        return {"status": "invalid_date", "message": "The requested date is in the past."}
    new_start, new_end = slot_bounds(new_day, new_slot)
    if new_day == today_local() and new_start <= now_utc():
        return {"status": "invalid_date", "message": "The requested slot has already started."}

    appt = await _lock_appointment(session, appointment_id)
    if appt is None:
        return {"status": "not_found"}
    if appt.status in (
        "cancelled",
        "completed",
        "unable_to_complete",
        "human_assistance_required",
    ) or appt.job_status in ("on_the_way", "arrived", "in_progress"):
        return {"status": "already_closed", "current_status": appt.status}
    if appt.status == "confirmed" and appt.slot_start == new_start and appt.slot_end == new_end:
        return {"status": "already_confirmed", "appointment_id": str(appt.id), "reference": appt.reference}

    rr = await _repair_request(session, appt)
    old_status = appt.status
    old_tech = appt.technician_id

    candidates = await eligible_technicians(
        session,
        appliance=rr.appliance_category,
        day=new_day,
        slot_label=new_slot,
        address=rr.address,
        exclude_appointment_id=appt.id,
    )
    if old_tech is not None:
        matching = [c for c in candidates if c["technician_id"] == str(old_tech)]
        selected = matching[0] if matching else (candidates[0] if candidates else None)
    else:
        selected = candidates[0] if candidates else None

    if selected is None:
        return {
            "status": "no_technician",
            "appointment_id": str(appt.id),
            "reference": appt.reference,
            "alternatives": await alternative_slots(
                session,
                day=new_day,
                appliance=rr.appliance_category,
                address=rr.address,
                exclude_appointment_id=appt.id,
            ),
        }

    technician_changed = str(old_tech) != selected["technician_id"] if old_tech else True
    released_at = now_utc()
    old_assignments = (
        (
            await session.execute(
                select(ScheduleAssignment).where(
                    ScheduleAssignment.appointment_id == appt.id,
                    ScheduleAssignment.released_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for a in old_assignments:
        a.released_at = released_at

    if old_tech and technician_changed:
        _release_notice(session, appt, "Reassigned")
    appt.acknowledged_at = None
    appt.slot_start, appt.slot_end = new_start, new_end
    appt.technician_id = uuid.UUID(selected["technician_id"])
    appt.status = "confirmed"
    appt.job_status = "assigned"
    appt.availability_status = "confirmed"
    appt.confirmed_at = appt.confirmed_at or now_utc()
    appt.acknowledged_at = None
    rr.status = "confirmed"
    rr.preferred_date = new_day
    rr.preferred_slot = new_slot
    session.add(_history(appt, old_status, "confirmed", actor, f"{reason} -> {new_day.isoformat()} {new_slot}"))
    session.add(
        ScheduleAssignment(
            appointment_id=appt.id,
            technician_id=uuid.UUID(selected["technician_id"]),
            slot_start=new_start,
            slot_end=new_end,
            score=float(selected["score"]),
            reason=f"reschedule: {selected['reason']}",
        )
    )
    await session.flush()

    outbox.enqueue_event(
        session,
        outbox.APPOINTMENT_RESCHEDULED,
        {
            "recipient_customer_id": str(appt.customer_id),
            "title": f"Appointment rescheduled — {appt.reference}",
            "body": f"Your appointment {appt.reference} is moved to {new_day.isoformat()}, {new_slot}.",
            "data": {
                "appointment_id": str(appt.id),
                "reference": appt.reference,
                "date": new_day.isoformat(),
                "slot": new_slot,
            },
            "appointment_id": str(appt.id),
            "reference": appt.reference,
        },
    )
    tech_events = _confirmation_events(appt, rr, selected)
    event_type = outbox.TECHNICIAN_ASSIGNMENT_CHANGED if not technician_changed else outbox.TECHNICIAN_ASSIGNED
    outbox.enqueue_event(session, event_type, tech_events[1][1])

    return {
        "status": "rescheduled",
        "appointment_id": str(appt.id),
        "reference": appt.reference,
        "technician_id": selected["technician_id"],
        "technician_name": selected["name"],
        "date": new_day.isoformat(),
        "slot_label": new_slot,
        "reason": selected["reason"],
    }
