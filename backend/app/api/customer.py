"""Customer endpoints: repair requests, appointments, tracking, feedback, preferences, waiting-list offers."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    execute_idempotent,
    get_correlation_id,
    get_current_customer,
    get_current_user,
    pagination,
)
from app.api.serializers import appointment_dict, appointment_page, repair_request_dict
from app.core.db import get_db
from app.core.errors import bad_request, conflict, not_found
from app.core.timeutil import SLOT_LABELS, local_date_of, now_utc, slot_label_for, today_local, tomorrow_local
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    CallAttempt,
    Customer,
    Feedback,
    RepairRequest,
    User,
    WaitingList,
    WaitingListOffer,
)
from app.schemas.requests import (
    CancelRequest,
    FeedbackRequest,
    PreferencesUpdate,
    RepairRequestCreate,
    RescheduleRequest,
)
from app.services import audit, bookings, scheduling, waitlist

router = APIRouter(prefix="/api", tags=["customer"])


async def _own_appointment(session: AsyncSession, appointment_id: str, customer: Customer) -> Appointment:
    try:
        appt = await session.get(Appointment, uuid.UUID(appointment_id), populate_existing=True)
    except ValueError as exc:
        raise not_found("Appointment not found") from exc
    if appt is None or appt.customer_id != customer.id:
        raise not_found("Appointment not found")
    return appt


@router.get("/customer/home")
async def customer_home(
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    appts = (
        await session.execute(
            select(Appointment)
            .where(Appointment.customer_id == customer.id)
            .order_by(Appointment.slot_start.desc())
        )
    ).scalars().all()
    now = now_utc()
    upcoming = [
        a
        for a in appts
        if a.slot_start >= now
        and a.status not in ("cancelled", "completed", "unable_to_complete")
    ]
    active_requests = [
        a
        for a in appts
        if a.status
        in ("pending_confirmation", "confirmed", "rescheduling_required", "human_assistance_required")
    ]
    history = [a for a in appts if a.status in ("completed", "cancelled", "unable_to_complete")]
    prefs = await bookings.get_or_create_preferences(session, customer.id)
    await session.commit()
    active_call = (
        await session.execute(
            select(CallAttempt)
            .join(Appointment, Appointment.id == CallAttempt.appointment_id)
            .where(
                Appointment.customer_id == customer.id,
                CallAttempt.status.in_(("initiated", "in_progress")),
                (CallAttempt.next_attempt_at.is_(None) | (CallAttempt.next_attempt_at <= now_utc())),
                Appointment.status.in_(("pending_confirmation", "rescheduling_required")),
            )
            .order_by(CallAttempt.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return {
        "customer": {
            "id": str(customer.id),
            "name": user.full_name,
            "preferred_language": customer.preferred_language,
            "do_not_call": prefs.do_not_call,
        },
        "counts": {
            "active_requests": len(active_requests),
            "upcoming_appointments": len(upcoming),
            "history": len(history),
        },
        "active_requests": [await appointment_dict(session, a) for a in active_requests[:5]],
        "upcoming_appointments": [await appointment_dict(session, a) for a in upcoming[::-1][:5]],
        "recent_history": [await appointment_dict(session, a) for a in history[:5]],
        "pending_call_invitation": (
            {
                "call_attempt_id": str(active_call.id),
                "appointment_id": str(active_call.appointment_id),
                "conversation_id": active_call.conversation_id,
                "mode": active_call.mode,
                "attempt_number": active_call.attempt_number,
            }
            if active_call
            else None
        ),
        "appliance_categories": list(
            [
                "washing_machine", "refrigerator", "air_conditioner",
                "television", "microwave", "water_purifier", "other",
            ]
        ),
    }


@router.post("/repair-requests", status_code=201)
async def create_repair_request(
    payload: RepairRequestCreate,
    request: Request,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> Any:
    async def action() -> tuple[int, Any]:
        result = await bookings.create_repair_request(
            session,
            customer=customer,
            appliance_category=payload.appliance_category,
            problem_description=payload.problem_description,
            address=payload.address,
            landmark=payload.landmark,
            preferred_date=payload.preferred_date,
            preferred_slot=payload.preferred_slot,
            brand=payload.brand,
            urgency=payload.urgency,
            language=payload.language,
            channel="form",
            actor_user_id=str(user.id),
            correlation_id=correlation_id,
        )
        if not result["ok"]:
            await session.rollback()
            status = 409 if result["code"] == "slot_unavailable" else 400
            return status, {
                "error": {"code": result["code"], "message": result["message"]},
                "alternatives": result.get("alternatives", []),
            }
        await session.commit()
        appt = result["appointment"]
        return 201, {
            "appointment": await appointment_dict(session, appt),
            "repair_request": await repair_request_dict(session, result["repair_request"]),
            "call_attempt": {
                "id": str(result["call_attempt"].id),
                "conversation_id": result["call_attempt"].conversation_id,
                "mode": result["call_attempt"].mode,
                "status": result["call_attempt"].status,
            },
        }

    return await execute_idempotent(
        session, request, user_id=str(user.id), endpoint="POST /api/repair-requests", action=action
    )


@router.get("/repair-requests")
async def list_repair_requests(
    page: dict[str, int] = Depends(pagination),
    status_filter: str | None = Query(default=None, alias="status"),
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(RepairRequest).where(RepairRequest.customer_id == customer.id)
    if status_filter:
        stmt = stmt.where(RepairRequest.status == status_filter)
    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    rows = (
        await session.execute(
            stmt.order_by(RepairRequest.created_at.desc())
            .offset(page["offset"])
            .limit(page["page_size"])
        )
    ).scalars().all()
    return {
        "items": [await repair_request_dict(session, rr) for rr in rows],
        "total": total,
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.get("/repair-requests/{request_id}")
async def get_repair_request(
    request_id: str,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        rr = await session.get(RepairRequest, uuid.UUID(request_id))
    except ValueError as exc:
        raise not_found("Repair request not found") from exc
    if rr is None or rr.customer_id != customer.id:
        raise not_found("Repair request not found")
    return await repair_request_dict(session, rr)


@router.get("/appointments")
async def list_appointments(
    page: dict[str, int] = Depends(pagination),
    scope: str = Query(default="all", pattern="^(all|upcoming|past|active)$"),
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Appointment).where(Appointment.customer_id == customer.id)
    now = now_utc()
    if scope == "upcoming":
        stmt = stmt.where(Appointment.slot_start >= now)
    elif scope == "past":
        stmt = stmt.where(Appointment.slot_start < now)
    elif scope == "active":
        stmt = stmt.where(
            Appointment.status.in_(
                ("pending_confirmation", "confirmed", "rescheduling_required", "human_assistance_required")
            )
        )
    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    rows = (
        await session.execute(
            stmt.order_by(Appointment.slot_start.desc())
            .offset(page["offset"])
            .limit(page["page_size"])
        )
    ).scalars().all()
    return {
        "items": await appointment_page(session, rows),
        "total": total,
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.get("/appointments/{appointment_id}")
async def get_appointment(
    appointment_id: str,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    appt = await _own_appointment(session, appointment_id, customer)
    data = await appointment_dict(session, appt)
    history = (
        await session.execute(
            select(AppointmentStatusHistory)
            .where(AppointmentStatusHistory.appointment_id == appt.id)
            .order_by(AppointmentStatusHistory.created_at)
        )
    ).scalars().all()
    data["status_history"] = [
        {
            "from": h.from_status,
            "to": h.to_status,
            "actor": h.actor,
            "reason": h.reason,
            "at": h.created_at.isoformat(),
        }
        for h in history
    ]
    fb = (
        await session.execute(
            select(Feedback).where(
                Feedback.appointment_id == appt.id, Feedback.customer_id == customer.id
            )
        )
    ).scalar_one_or_none()
    data["feedback"] = (
        {"rating": fb.rating, "comment": fb.comment, "created_at": fb.created_at.isoformat()}
        if fb
        else None
    )
    offers = (
        await session.execute(
            select(WaitingListOffer).where(
                WaitingListOffer.cancelled_appointment_id == appt.id
            ).order_by(WaitingListOffer.created_at.desc())
        )
    ).scalars().all()
    data["waitlist_offers"] = [
        {
            "id": str(o.id),
            "status": o.status,
            "expires_at": o.expires_at.isoformat(),
            "slot_label": slot_label_for(o.slot_start),
            "date": local_date_of(o.slot_start).isoformat(),
        }
        for o in offers
    ]
    return data


@router.post("/appointments/{appointment_id}/confirm")
async def confirm_appointment(
    appointment_id: str,
    request: Request,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> Any:
    async def action() -> tuple[int, Any]:
        customer_id = customer.id
        actor = f"customer:{user.full_name}"
        user_id = str(user.id)
        appt = await _own_appointment(session, appointment_id, customer)
        tried: set[uuid.UUID] = set()
        result: dict[str, Any] = {"status": "slot_conflict"}
        for _ in range(4):
            try:
                result = await scheduling.confirm_appointment(
                    session,
                    appt.id,
                    actor=actor,
                    reason="customer confirmed in app",
                    availability_status="confirmed",
                    exclude_technician_ids=tried,
                )
                if result["status"] not in ("confirmed", "already_confirmed"):
                    break
                audit.record_audit(
                    session,
                    action="appointment_confirmed",
                    entity_type="appointment",
                    entity_id=str(appt.id),
                    actor_user_id=user_id,
                    actor_role="customer",
                    correlation_id=correlation_id,
                    meta={"reference": appt.reference, "technician": result.get("technician_id")},
                )
                await session.commit()
                break
            except IntegrityError:
                # A concurrent confirmation took this technician. Retry with
                # the next eligible technician; the DB constraint stays the guard.
                await session.rollback()
                appt = await session.get(Appointment, uuid.UUID(appointment_id), populate_existing=True)
                if appt is None or appt.customer_id != customer_id:
                    raise not_found("Appointment not found") from None
        else:
            result = {"status": "slot_conflict"}
        if result["status"] in ("confirmed", "already_confirmed"):
            appt = await session.get(Appointment, appt.id, populate_existing=True)
            return 200, {
                "message": (
                    f"Appointment {result['reference']} confirmed with technician "
                    f"{result.get('technician_name')}."
                ),
                "appointment": await appointment_dict(session, appt),
                "result": result,
            }
        await session.rollback()
        return 409, {
            "error": {"code": result["status"], "message": "Could not confirm this appointment."},
            "result": result,
        }

    return await execute_idempotent(
        session,
        request,
        user_id=str(user.id),
        endpoint=f"POST /api/appointments/{appointment_id}/confirm",
        action=action,
    )


@router.post("/appointments/{appointment_id}/cancel")
async def cancel_appointment(
    appointment_id: str,
    payload: CancelRequest,
    request: Request,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> Any:
    async def action() -> tuple[int, Any]:
        appt = await _own_appointment(session, appointment_id, customer)
        result = await scheduling.cancel_appointment(
            session,
            appt.id,
            actor=f"customer:{user.full_name}",
            reason=payload.reason or "customer cancelled in app",
        )
        if result["status"] not in ("cancelled", "already_cancelled"):
            await session.rollback()
            return 409, {"error": {"code": result["status"], "message": "Could not cancel this appointment."}}
        offer = None
        if result["status"] == "cancelled":
            offer = await waitlist.create_offer_for_cancelled(session, cancelled_appointment_id=appt.id)
            audit.record_audit(
                session,
                action="appointment_cancelled",
                entity_type="appointment",
                entity_id=str(appt.id),
                actor_user_id=str(user.id),
                actor_role="customer",
                correlation_id=correlation_id,
                meta={"reference": appt.reference, "offer_created": bool(offer)},
            )
        await session.commit()
        refreshed = await session.get(Appointment, appt.id, populate_existing=True)
        return 200, {
            "message": f"Appointment {result['reference']} is cancelled and the slot is released.",
            "appointment": await appointment_dict(session, refreshed),
            "waitlist_offer_created": bool(offer),
        }

    return await execute_idempotent(
        session,
        request,
        user_id=str(user.id),
        endpoint=f"POST /api/appointments/{appointment_id}/cancel",
        action=action,
    )


@router.post("/appointments/{appointment_id}/reschedule")
async def reschedule_appointment(
    appointment_id: str,
    payload: RescheduleRequest,
    request: Request,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> Any:
    async def action() -> tuple[int, Any]:
        appt = await _own_appointment(session, appointment_id, customer)
        try:
            result = await scheduling.reschedule_appointment(
                session,
                appt.id,
                new_day=payload.new_date,
                new_slot=payload.new_slot,
                actor=f"customer:{user.full_name}",
                reason=payload.reason or "customer rescheduled in app",
            )
        except ValueError as exc:
            await session.rollback()
            return 400, {"error": {"code": "invalid_slot", "message": str(exc)}}
        if result["status"] == "rescheduled":
            audit.record_audit(
                session,
                action="appointment_rescheduled",
                entity_type="appointment",
                entity_id=str(appt.id),
                actor_user_id=str(user.id),
                actor_role="customer",
                correlation_id=correlation_id,
                meta={
                    "reference": appt.reference,
                    "new_date": payload.new_date.isoformat(),
                    "new_slot": payload.new_slot,
                },
            )
            await session.commit()
            refreshed = await session.get(Appointment, appt.id, populate_existing=True)
            return 200, {
                "message": f"Appointment {result['reference']} moved to {result['date']} {result['slot_label']}.",
                "appointment": await appointment_dict(session, refreshed),
                "result": result,
            }
        await session.rollback()
        return 409, {
            "error": {"code": result["status"], "message": "That slot is not available."},
            "alternatives": result.get("alternatives", []),
        }

    return await execute_idempotent(
        session,
        request,
        user_id=str(user.id),
        endpoint=f"POST /api/appointments/{appointment_id}/reschedule",
        action=action,
    )


@router.get("/appointments/{appointment_id}/tracking")
async def appointment_tracking(
    appointment_id: str,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    appt = await _own_appointment(session, appointment_id, customer)
    data = await appointment_dict(session, appt)
    return {
        "appointment_id": data["id"],
        "reference": data["reference"],
        "status": data["status"],
        "job_status": data["job_status"],
        "tracking": data["tracking"],
        "timeline": data["timeline"],
        "technician": data["technician"],
        "updated_at": data["updated_at"],
    }


@router.post("/appointments/{appointment_id}/feedback", status_code=201)
async def submit_feedback(
    appointment_id: str,
    payload: FeedbackRequest,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    appt = await _own_appointment(session, appointment_id, customer)
    if appt.status != "completed":
        raise conflict("not_completed", "Feedback is available after the repair is completed.")
    existing = (
        await session.execute(
            select(Feedback).where(
                Feedback.appointment_id == appt.id, Feedback.customer_id == customer.id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise conflict("feedback_exists", "Feedback for this repair already exists.")
    fb = Feedback(
        appointment_id=appt.id,
        customer_id=customer.id,
        rating=payload.rating,
        comment=payload.comment,
    )
    session.add(fb)
    await session.commit()
    return {"ok": True, "rating": fb.rating, "comment": fb.comment}


@router.get("/customer/preferences")
async def get_preferences(
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prefs = await bookings.get_or_create_preferences(session, customer.id)
    await session.commit()
    return {
        "do_not_call": prefs.do_not_call,
        "consent_confirmation_contact": prefs.consent_confirmation_contact,
        "preferred_language": prefs.preferred_language,
    }


@router.put("/customer/preferences")
async def update_preferences(
    payload: PreferencesUpdate,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prefs = await bookings.get_or_create_preferences(session, customer.id)
    if payload.do_not_call is not None:
        prefs.do_not_call = payload.do_not_call
        if payload.do_not_call:
            prefs.consent_confirmation_contact = False
    if payload.consent_confirmation_contact is not None:
        if payload.consent_confirmation_contact and prefs.do_not_call:
            raise bad_request(
                "opt_out_active",
                "Turn off 'do not call' before enabling confirmation contact consent.",
            )
        prefs.consent_confirmation_contact = payload.consent_confirmation_contact
    if prefs.do_not_call or not prefs.consent_confirmation_contact:
        await bookings.suppress_pending_calls(session, customer.id)
    if payload.preferred_language is not None:
        prefs.preferred_language = payload.preferred_language
        customer.preferred_language = payload.preferred_language
    await session.commit()
    return {
        "do_not_call": prefs.do_not_call,
        "consent_confirmation_contact": prefs.consent_confirmation_contact,
        "preferred_language": prefs.preferred_language,
    }


@router.get("/customer/slots")
async def available_slots(
    date_value: str = Query(alias="date"),
    appliance: str = Query(default="other"),
    address: str = Query(default=""),
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        day = date.fromisoformat(date_value)
    except ValueError as exc:
        raise bad_request("invalid_date", "date must be YYYY-MM-DD") from exc
    if day < today_local():
        raise bad_request("invalid_date", "date is in the past")
    slots = []
    for label in SLOT_LABELS:
        from app.core.timeutil import slot_bounds

        start, _ = slot_bounds(day, label)
        if day == today_local() and start <= now_utc():
            continue
        candidates = await scheduling.eligible_technicians(
            session, appliance=appliance, day=day, slot_label=label, address=address
        )
        slots.append({"slot": label, "available": bool(candidates)})
    return {"date": day.isoformat(), "tomorrow": tomorrow_local().isoformat(), "slots": slots}


# ── waiting-list offers (customer side) ─────────────────────────────────────


@router.get("/waitlist/offers")
async def my_waitlist_offers(
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(WaitingListOffer, WaitingList)
            .join(WaitingList, WaitingList.id == WaitingListOffer.waiting_list_id)
            .where(WaitingList.customer_id == customer.id)
            .order_by(WaitingListOffer.created_at.desc())
            .limit(20)
        )
    ).all()
    offers = []
    for offer, wl in rows:
        expired = offer.status == "offered" and offer.expires_at <= now_utc()
        offers.append(
            {
                "id": str(offer.id),
                "status": "expired" if expired else offer.status,
                "date": local_date_of(offer.slot_start).isoformat(),
                "slot_label": slot_label_for(offer.slot_start),
                "expires_at": offer.expires_at.isoformat(),
                "reason": offer.reason,
                "appliance": wl.appliance_category,
                "problem": wl.problem_description,
                "address": wl.address,
                "landmark": wl.landmark,
                "new_appointment_id": str(offer.new_appointment_id) if offer.new_appointment_id else None,
            }
        )
    return {"offers": offers}


async def _own_offer(session: AsyncSession, offer_id: str, customer: Customer) -> WaitingListOffer:
    try:
        offer = await session.get(WaitingListOffer, uuid.UUID(offer_id))
    except ValueError as exc:
        raise not_found("Offer not found") from exc
    if offer is None:
        raise not_found("Offer not found")
    wl = await session.get(WaitingList, offer.waiting_list_id)
    if wl is None or wl.customer_id != customer.id:
        raise not_found("Offer not found")
    return offer


@router.post("/waitlist/offers/{offer_id}/accept")
async def accept_waitlist_offer(
    offer_id: str,
    request: Request,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    async def action() -> tuple[int, Any]:
        offer = await _own_offer(session, offer_id, customer)
        try:
            result = await waitlist.accept_offer(session, offer.id, customer.id)
        except IntegrityError as exc:
            await session.rollback()
            if getattr(exc.orig, "sqlstate", None) != "23P01":
                raise
            return 409, {"error": {"code": "slot_unavailable", "message": "The offered slot is no longer available."}}
        if result["status"] == "accepted":
            audit.record_audit(
                session,
                action="waitlist_offer_accepted",
                entity_type="waiting_list_offer",
                entity_id=str(offer.id),
                actor_user_id=str(user.id),
                actor_role="customer",
                meta={"appointment": result["reference"]},
            )
            await session.commit()
            appt = await session.get(Appointment, uuid.UUID(result["appointment_id"]))
            return 200, {"message": result, "appointment": await appointment_dict(session, appt)}
        await session.rollback()
        return 409, {"error": {"code": result["status"], "message": "Offer could not be accepted."}, "result": result}

    return await execute_idempotent(
        session,
        request,
        user_id=str(user.id),
        endpoint=f"POST /api/waitlist/offers/{offer_id}/accept",
        action=action,
    )


@router.post("/waitlist/offers/{offer_id}/decline")
async def decline_waitlist_offer(
    offer_id: str,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    offer = await _own_offer(session, offer_id, customer)
    result = await waitlist.decline_offer(session, offer.id, customer.id)
    if result["status"] != "declined":
        await session.rollback()
        raise conflict(result["status"], "Offer could not be declined.")
    await session.commit()
    return {"ok": True, "result": result}
