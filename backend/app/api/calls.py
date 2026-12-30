"""Confirmation-call endpoints: text simulation, in-app voice, telephony webhooks."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import store
from app.agents.graph import build_appointment_snapshot, greeting_for
from app.agents.runner import TERMINAL_OUTCOMES, get_runner
from app.api.deps import get_correlation_id, get_current_customer, get_current_user
from app.api.serializers import appointment_dict
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import conflict, forbidden, not_found
from app.core.timeutil import now_utc
from app.integrations.telephony import (
    get_adapter,
    provider_for_mode,
    twiml_greeting,
    twiml_reply,
)
from app.models import Appointment, AuditEvent, CallAttempt, Customer, User
from app.schemas.requests import CallCreateRequest, CallRespondRequest
from app.services import audit, bookings

router = APIRouter(prefix="/api/calls", tags=["calls"])


async def _owned_attempt(session: AsyncSession, call_id: str, user: User) -> CallAttempt:
    try:
        attempt = await session.get(CallAttempt, uuid.UUID(call_id))
    except ValueError as exc:
        raise not_found("Call attempt not found") from exc
    if attempt is None:
        raise not_found("Call attempt not found")
    role = user.role.name
    if role == "admin":
        return attempt
    if role == "customer":
        customer = (
            await session.execute(select(Customer).where(Customer.user_id == user.id))
        ).scalar_one_or_none()
        if customer is None or customer.id != attempt.customer_id:
            raise not_found("Call attempt not found")
        return attempt
    if role == "technician":
        appt = await session.get(Appointment, attempt.appointment_id)
        from app.models import Technician

        tech = (
            await session.execute(select(Technician).where(Technician.user_id == user.id))
        ).scalar_one_or_none()
        if appt is None or tech is None or appt.technician_id != tech.id:
            raise not_found("Call attempt not found")
        return attempt
    raise forbidden()


async def _call_payload(session: AsyncSession, attempt: CallAttempt, include_transcript: bool = True) -> dict[str, Any]:
    appt = await session.get(Appointment, attempt.appointment_id)
    snapshot = await build_appointment_snapshot(session, attempt.appointment_id) if appt else {}
    persona_language = snapshot.get("preferred_language", "en")
    data: dict[str, Any] = {
        "id": str(attempt.id),
        "appointment_id": str(attempt.appointment_id),
        "conversation_id": attempt.conversation_id,
        "mode": attempt.mode,
        "provider": attempt.provider,
        "status": attempt.status,
        "attempt_number": attempt.attempt_number,
        "outcome": attempt.outcome,
        "next_attempt_at": attempt.next_attempt_at.isoformat() if attempt.next_attempt_at else None,
        "created_at": attempt.created_at.isoformat(),
        "ended_at": attempt.ended_at.isoformat() if attempt.ended_at else None,
        "greeting": greeting_for(snapshot, persona_language) if snapshot else "",
        "language": persona_language,
        "appointment": await appointment_dict(session, appt) if appt else None,
        "responses": [
            {
                "input_type": r.input_type,
                "raw_input": r.raw_input,
                "parsed_intent": r.parsed_intent,
                "created_at": r.created_at.isoformat(),
            }
            for r in attempt.responses
        ],
    }
    if include_transcript:
        doc = await store.get_conversation(attempt.conversation_id)
        data["transcript"] = (doc or {}).get("messages") or []
        data["runs"] = await store.get_runs(attempt.conversation_id, limit=5)
    return data


@router.post("/confirmations", status_code=201)
async def create_confirmation_call(
    payload: CallCreateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    try:
        appt = await session.get(Appointment, uuid.UUID(payload.appointment_id))
    except ValueError as exc:
        raise not_found("Appointment not found") from exc
    demo_operator = user.role.name == "admin" and settings.demo_mode
    customer = await session.get(Customer, appt.customer_id) if appt else None
    if appt is None or customer is None or (not demo_operator and customer.user_id != user.id):
        raise not_found("Appointment not found")
    if appt.status in ("cancelled", "completed", "unable_to_complete"):
        raise conflict("appointment_closed", "This appointment is closed. A confirmation call is not available.")
    mode = "text_simulation" if demo_operator else (payload.mode or settings.calling_mode)
    if mode == "telephone" and (settings.demo_mode or settings.calling_mode != "telephone"):
        raise forbidden("Telephone calling is disabled for this installation")
    attempt = await bookings.create_confirmation_call(
        session,
        appt,
        mode=mode,
        actor=f"{user.role.name}:{user.full_name}",
        actor_user_id=str(user.id),
        correlation_id=correlation_id,
    )
    await session.commit()
    telephony_result = None
    if attempt.status != "suppressed" and mode == "telephone":
        provider = provider_for_mode("telephone")
        if provider != "simulation":
            adapter = get_adapter(provider)
            telephony_result = await adapter.initiate_call(
                to_number=user.phone or customer.user.phone or "",
                attempt_id=str(attempt.id),
                webhook_base=settings.backend_public_url.rstrip("/"),
            )
            if telephony_result.get("ok"):
                attempt.provider_call_id = telephony_result.get("provider_call_id")
                attempt.status = "ringing"
            else:
                attempt.status = "failed"
                attempt.outcome = "provider_error"
                attempt.ended_at = now_utc()
            session.add(
                AuditEvent(
                    action="telephony_call_initiated",
                    entity_type="call_attempt",
                    entity_id=str(attempt.id),
                    actor_user_id=str(user.id),
                    actor_role="customer",
                    correlation_id=correlation_id,
                    meta={"provider": provider, "result": telephony_result},
                )
            )
            await session.commit()
        else:
            telephony_result = {
                "provider": "simulation",
                "detail": "Telephone mode requires Twilio or Exotel credentials.",
            }
    await session.refresh(attempt)
    data = await _call_payload(session, attempt, include_transcript=False)
    if telephony_result is not None:
        data["telephony"] = telephony_result
    return data


@router.get("/invitations")
async def call_invitations(
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(CallAttempt)
            .join(Appointment, Appointment.id == CallAttempt.appointment_id)
            .where(
                Appointment.customer_id == customer.id,
                CallAttempt.status.in_(("initiated", "ringing", "in_progress")),
                (CallAttempt.next_attempt_at.is_(None) | (CallAttempt.next_attempt_at <= now_utc())),
                Appointment.status.in_(("pending_confirmation", "rescheduling_required", "confirmed")),
            )
            .order_by(CallAttempt.created_at.desc())
            .limit(5)
        )
    ).scalars().all()
    invitations = []
    for attempt in rows:
        appt = await session.get(Appointment, attempt.appointment_id)
        snapshot = await build_appointment_snapshot(session, attempt.appointment_id)
        invitations.append(
            {
                "id": str(attempt.id),
                "appointment_id": str(attempt.appointment_id),
                "conversation_id": attempt.conversation_id,
                "mode": attempt.mode,
                "status": attempt.status,
                "attempt_number": attempt.attempt_number,
                "reference": appt.reference if appt else None,
                "date": snapshot.get("date"),
                "slot_label": snapshot.get("slot_label"),
                "appliance_label": snapshot.get("appliance_label"),
                "greeting": greeting_for(snapshot, snapshot.get("preferred_language", "en")),
            }
        )
    return {"invitations": invitations}


@router.get("/{call_id}")
async def get_call(
    call_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    attempt = await _owned_attempt(session, call_id, user)
    return await _call_payload(session, attempt)


@router.post("/{call_id}/answer")
async def answer_call(
    call_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    attempt = await _owned_attempt(session, call_id, user)
    if user.role.name == "technician":
        raise forbidden("Only customers and simulation operators can answer.")
    if attempt.next_attempt_at and attempt.next_attempt_at > now_utc():
        raise conflict("not_due", "This invitation is not due yet.")
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        raise conflict("call_closed", "This call attempt is already closed.")
    if attempt.status == "in_progress":
        data = await _call_payload(session, attempt)
        return {
            "call_attempt_id": str(attempt.id),
            "conversation_id": attempt.conversation_id,
            "reply": data["greeting"],
            "execution_status": "call_started",
            "already_answered": True,
            "transcript": data["transcript"],
            "suggested_actions": [
                {"key": "1", "label": "Confirm"},
                {"key": "2", "label": "Cancel"},
                {"key": "3", "label": "Reschedule"},
            ],
        }
    result = await get_runner().start_call(attempt.id)
    if result.get("error"):
        raise not_found("Call attempt not found")
    return {"call_attempt_id": str(attempt.id), **result}


@router.post("/{call_id}/respond")
async def respond_to_call(
    call_id: str,
    payload: CallRespondRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    attempt = await _owned_attempt(session, call_id, user)
    if user.role.name == "technician":
        raise forbidden("Only customers and simulation operators can answer.")
    if attempt.next_attempt_at and attempt.next_attempt_at > now_utc():
        raise conflict("not_due", "This invitation is not due yet.")
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        raise conflict("call_closed", "This call attempt is already closed.")
    result = await get_runner().respond_to_call(
        attempt.id, payload.input.strip(), payload.input_type
    )
    if result.get("error"):
        raise not_found("Call attempt not found")
    await session.refresh(attempt)
    result["call"] = {
        "id": str(attempt.id),
        "status": attempt.status,
        "outcome": attempt.outcome,
    }
    return result


@router.post("/{call_id}/no-answer")
async def no_answer(
    call_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    attempt = await _owned_attempt(session, call_id, user)
    if user.role.name == "technician":
        raise forbidden("Only customers and simulation operators can answer.")
    if attempt.next_attempt_at and attempt.next_attempt_at > now_utc():
        raise conflict("not_due", "This invitation is not due yet.")
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        raise conflict("call_closed", "This call attempt is already closed.")
    result = await get_runner().respond_to_call(attempt.id, "no_answer", "no_answer")
    if result.get("error"):
        raise not_found("Call attempt not found")
    return result


# ── Twilio webhooks (validated signature; duplicate-safe) ───────────────────


def _public_url(request: Request) -> str:
    base = settings.backend_public_url.rstrip("/")
    url = f"{base}{request.url.path}"
    if request.url.query:
        url += f"?{request.url.query}"
    return url


async def _validate_provider(request: Request, form: dict[str, Any], provider: str) -> None:
    adapter = get_adapter(provider)
    if not adapter.validate_webhook(url=_public_url(request), params=form, headers=dict(request.headers)):
        raise forbidden("Invalid webhook signature")


@router.post("/twilio/voice")
async def twilio_voice(
    request: Request,
    attempt_id: str = Query(...),
    session: AsyncSession = Depends(get_db),
) -> Response:
    form = dict(await request.form())
    await _validate_provider(request, form, "twilio")
    attempt = await session.get(CallAttempt, uuid.UUID(attempt_id))
    if attempt is None:
        return Response(content=twiml_reply("This call is not recognised.", None, True), media_type="application/xml")
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        return Response(
            content=twiml_reply("This call is already closed. Goodbye.", None, True),
            media_type="application/xml",
        )
    snapshot = await build_appointment_snapshot(session, attempt.appointment_id)
    greeting = greeting_for(snapshot, snapshot.get("preferred_language", "en"))
    if attempt.status in ("initiated", "ringing"):
        await get_runner().start_call(attempt.id)
    base = settings.backend_public_url.rstrip("/")
    action_url = f"{base}/api/calls/twilio/respond?attempt_id={attempt.id}"
    return Response(content=twiml_greeting(greeting, action_url), media_type="application/xml")


@router.post("/twilio/respond")
async def twilio_respond(
    request: Request,
    attempt_id: str = Query(...),
    session: AsyncSession = Depends(get_db),
) -> Response:
    form = dict(await request.form())
    await _validate_provider(request, form, "twilio")
    attempt = await session.get(CallAttempt, uuid.UUID(attempt_id))
    if attempt is None:
        return Response(content=twiml_reply("This call is not recognised.", None, True), media_type="application/xml")
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        return Response(content=twiml_reply("Thank you. Goodbye.", None, True), media_type="application/xml")
    digits = str(form.get("Digits") or "").strip()
    speech = str(form.get("SpeechResult") or "").strip()
    if digits:
        input_type, raw = "dtmf", digits
    elif speech:
        input_type, raw = "speech", speech
    else:
        result = await get_runner().respond_to_call(attempt.id, "no_answer", "no_answer")
        return Response(content=twiml_reply(result.get("reply", "Goodbye."), None, True), media_type="application/xml")
    result = await get_runner().respond_to_call(attempt.id, raw, input_type)
    status = result.get("execution_status", "")
    hangup = status in TERMINAL_OUTCOMES or status in ("no_answer",)
    base = settings.backend_public_url.rstrip("/")
    action_url = None if hangup else f"{base}/api/calls/twilio/respond?attempt_id={attempt.id}"
    return Response(
        content=twiml_reply(result.get("reply", ""), action_url, hangup), media_type="application/xml"
    )


TWILIO_STATUS_MAP = {
    "queued": "initiated",
    "initiated": "initiated",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "busy": "no_answer",
    "no-answer": "no_answer",
    "failed": "failed",
    "canceled": "failed",
    "completed": "completed",
}


@router.post("/twilio/status")
async def twilio_status(
    request: Request,
    attempt_id: str = Query(...),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    form = dict(await request.form())
    await _validate_provider(request, form, "twilio")
    attempt = await session.get(CallAttempt, uuid.UUID(attempt_id))
    if attempt is None:
        return {"ok": True, "ignored": "unknown_attempt"}
    call_status = str(form.get("CallStatus") or "").lower()
    mapped = TWILIO_STATUS_MAP.get(call_status)
    if mapped is None:
        return {"ok": True, "ignored": "unknown_status"}
    if attempt.status in ("completed", "no_answer", "failed", "suppressed") and mapped != "completed":
        return {"ok": True, "ignored": "duplicate_callback"}
    attempt.status = mapped
    if mapped == "no_answer":
        attempt.outcome = "busy" if call_status == "busy" else "no_answer"
        attempt.ended_at = now_utc()
    elif mapped == "completed":
        attempt.ended_at = attempt.ended_at or now_utc()
        if attempt.outcome is None:
            attempt.outcome = "no_input"
    elif mapped == "failed":
        attempt.ended_at = now_utc()
    session.add(
        audit.AuditEvent(
            action="twilio_status_callback",
            entity_type="call_attempt",
            entity_id=str(attempt.id),
            actor_role="provider",
            meta={"call_status": call_status, "mapped": mapped},
        )
    )
    await session.commit()
    return {"ok": True, "status": attempt.status}


@router.post("/exotel/status")
async def exotel_status(
    request: Request,
    attempt_id: str = Query(...),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    form = dict(await request.form())
    adapter = get_adapter("exotel")
    if not adapter.validate_webhook(url=_public_url(request), params=form, headers=dict(request.headers)):
        raise forbidden("Invalid webhook signature")
    attempt = await session.get(CallAttempt, uuid.UUID(attempt_id))
    if attempt is None:
        return {"ok": True, "ignored": "unknown_attempt"}
    status_value = str(form.get("Status") or form.get("CallStatus") or "").lower()
    mapped = {
        "ringing": "ringing",
        "in-progress": "in_progress",
        "completed": "completed",
        "no-answer": "no_answer",
        "busy": "no_answer",
        "failed": "failed",
    }.get(status_value)
    if mapped is None:
        return {"ok": True, "ignored": "unknown_status"}
    if attempt.status in ("completed", "no_answer", "failed", "suppressed"):
        return {"ok": True, "ignored": "duplicate_callback"}
    attempt.status = mapped
    if mapped in ("no_answer", "failed", "completed"):
        attempt.ended_at = now_utc()
        if mapped == "no_answer":
            attempt.outcome = "no_answer"
        elif attempt.outcome is None:
            attempt.outcome = "no_input"
    await session.commit()
    return {"ok": True, "status": attempt.status}
