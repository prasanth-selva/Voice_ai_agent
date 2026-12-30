"""Technician portal endpoints: assigned jobs, schedule, job status, Telegram linking."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_correlation_id, get_current_technician, get_current_user
from app.api.serializers import appointment_dict, appointment_page
from app.core.db import get_db
from app.core.errors import conflict, not_found
from app.core.timeutil import day_bounds_utc, slot_label_for, today_local, tomorrow_local
from app.integrations import telegram as telegram_integration
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    Technician,
    TechnicianSkill,
    TelegramAccountLink,
    User,
)
from app.schemas.requests import JobStatusRequest
from app.services import audit, jobs

router = APIRouter(prefix="/api", tags=["technician"])


async def _tech_appointment(session: AsyncSession, job_id: str, tech: Technician) -> Appointment:
    try:
        appt = await session.get(Appointment, uuid.UUID(job_id), with_for_update={"of": Appointment})
    except ValueError as exc:
        raise not_found("Job not found") from exc
    if appt is None or appt.technician_id != tech.id:
        raise not_found("Job not found")
    return appt


@router.get("/technicians/me")
async def technician_profile(
    tech: Technician = Depends(get_current_technician),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    skills = (
        (await session.execute(select(TechnicianSkill).where(TechnicianSkill.technician_id == tech.id))).scalars().all()
    )
    link = (
        await session.execute(select(TelegramAccountLink).where(TelegramAccountLink.technician_id == tech.id))
    ).scalar_one_or_none()
    today = today_local()
    start, end = day_bounds_utc(today)
    today_jobs = (
        (
            await session.execute(
                select(Appointment).where(
                    Appointment.technician_id == tech.id,
                    Appointment.slot_start >= start,
                    Appointment.slot_start < end,
                    Appointment.status != "cancelled",
                )
            )
        )
        .scalars()
        .all()
    )
    return {
        "technician": {
            "id": str(tech.id),
            "name": tech.display_name,
            "phone": tech.phone,
            "email": user.email,
            "service_area": tech.service_area,
            "work_start": tech.work_start.isoformat(timespec="minutes"),
            "work_end": tech.work_end.isoformat(timespec="minutes"),
            "max_daily_jobs": tech.max_daily_jobs,
            "is_available": tech.is_available,
            "skills": [s.category for s in skills],
        },
        "telegram": {
            "linked": bool(link and link.is_active),
            "bot_configured": bool(telegram_integration.settings.telegram_bot_token),
            "linked_at": link.linked_at.isoformat() if link and link.linked_at else None,
        },
        "today_counts": {
            "jobs": len(today_jobs),
            "pending_acknowledgement": len([j for j in today_jobs if j.job_status == "assigned"]),
            "completed": len([j for j in today_jobs if j.job_status == "completed"]),
        },
    }


@router.get("/technicians/me/jobs")
async def technician_jobs(
    scope: str = Query(default="all", pattern="^(today|tomorrow|pending|all)$"),
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    today = today_local()
    tomorrow = tomorrow_local()
    stmt = select(Appointment).where(Appointment.technician_id == tech.id)
    if scope == "today":
        s, e = day_bounds_utc(today)
        stmt = stmt.where(Appointment.slot_start >= s, Appointment.slot_start < e, Appointment.status != "cancelled")
    elif scope == "tomorrow":
        s, e = day_bounds_utc(tomorrow)
        stmt = stmt.where(Appointment.slot_start >= s, Appointment.slot_start < e, Appointment.status != "cancelled")
    elif scope == "pending":
        stmt = stmt.where(Appointment.job_status == "assigned", Appointment.status == "confirmed")
    rows = (await session.execute(stmt.order_by(Appointment.slot_start))).scalars().all()
    items = await appointment_page(session, rows, customers=True, contact=True)
    return {"items": items, "count": len(items), "scope": scope, "date": today.isoformat()}


@router.get("/technicians/me/schedule")
async def technician_schedule(
    date_value: str | None = Query(default=None, alias="date"),
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        day = date.fromisoformat(date_value) if date_value else today_local()
    except ValueError as exc:
        raise not_found("Invalid date") from exc
    start, end = day_bounds_utc(day)
    rows = (
        (
            await session.execute(
                select(Appointment)
                .where(
                    Appointment.technician_id == tech.id,
                    Appointment.slot_start >= start,
                    Appointment.slot_start < end,
                    Appointment.status != "cancelled",
                )
                .order_by(Appointment.slot_start)
            )
        )
        .scalars()
        .all()
    )
    by_slot = {slot_label_for(a.slot_start): a for a in rows}
    from app.core.timeutil import SLOT_LABELS

    slots = []
    for label in SLOT_LABELS:
        appt = by_slot.get(label)
        slots.append(
            {
                "slot": label,
                "job": await appointment_dict(session, appt, include_customer=True) if appt else None,
            }
        )
    return {
        "date": day.isoformat(),
        "today": today_local().isoformat(),
        "tomorrow": tomorrow_local().isoformat(),
        "slots": slots,
        "count": len(rows),
    }


@router.get("/jobs/{job_id}")
async def job_detail(
    job_id: str,
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    appt = await _tech_appointment(session, job_id, tech)
    data = await appointment_dict(session, appt, include_customer=True, include_technician_contact=True)
    current = appt.job_status or "assigned"
    data["allowed_statuses"] = (
        sorted(jobs.ALLOWED_TRANSITIONS.get(current, set())) if appt.status == "confirmed" else []
    )
    data["current_job_status"] = current
    history = (
        (
            await session.execute(
                select(AppointmentStatusHistory)
                .where(AppointmentStatusHistory.appointment_id == appt.id)
                .order_by(AppointmentStatusHistory.created_at)
            )
        )
        .scalars()
        .all()
    )
    data["status_history"] = [
        {"from": h.from_status, "to": h.to_status, "actor": h.actor, "reason": h.reason, "at": h.created_at.isoformat()}
        for h in history
    ]
    return data


@router.post("/jobs/{job_id}/acknowledge")
async def acknowledge_job(
    job_id: str,
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    appt = await _tech_appointment(session, job_id, tech)
    if appt.job_status == "acknowledged":
        data = await appointment_dict(session, appt, include_customer=True)
        return {"ok": True, "message": "Job already acknowledged.", "job": data}
    result = await jobs.transition_job_status(
        session, appt, new_status="acknowledged", actor=f"technician:{tech.display_name}"
    )
    if not result["ok"]:
        await session.rollback()
        raise conflict("invalid_transition", result["message"])
    audit.record_audit(
        session,
        action="job_acknowledged",
        entity_type="appointment",
        entity_id=str(appt.id),
        actor_user_id=str(tech.user_id),
        actor_role="technician",
        correlation_id=correlation_id,
        meta={"reference": appt.reference},
    )
    await session.commit()
    refreshed = await session.get(Appointment, appt.id, populate_existing=True)
    return {
        "ok": True,
        "message": result["message"],
        "job": await appointment_dict(session, refreshed, include_customer=True),
    }


@router.post("/jobs/{job_id}/status")
async def update_job_status(
    job_id: str,
    payload: JobStatusRequest,
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    appt = await _tech_appointment(session, job_id, tech)
    result = await jobs.transition_job_status(
        session,
        appt,
        new_status=payload.status,
        actor=f"technician:{tech.display_name}",
        note=payload.note,
    )
    if not result["ok"]:
        await session.rollback()
        raise conflict("invalid_transition", result["message"])
    audit.record_audit(
        session,
        action="job_status_updated",
        entity_type="appointment",
        entity_id=str(appt.id),
        actor_user_id=str(tech.user_id),
        actor_role="technician",
        correlation_id=correlation_id,
        meta={"reference": appt.reference, "status": payload.status},
    )
    await session.commit()
    refreshed = await session.get(Appointment, appt.id, populate_existing=True)
    return {
        "ok": True,
        "message": result["message"],
        "tracking": result["tracking"],
        "job": await appointment_dict(session, refreshed, include_customer=True),
    }


@router.post("/technicians/me/telegram/link-token")
async def telegram_link_token(
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    data = await telegram_integration.create_link_token(session, tech.id)
    await session.commit()
    return data


@router.get("/technicians/me/telegram")
async def telegram_status(
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    link = (
        await session.execute(select(TelegramAccountLink).where(TelegramAccountLink.technician_id == tech.id))
    ).scalar_one_or_none()
    return {
        "linked": bool(link and link.is_active),
        "bot_configured": bool(telegram_integration.settings.telegram_bot_token),
        "linked_at": link.linked_at.isoformat() if link and link.linked_at else None,
        "delivery_mode": "telegram" if telegram_integration.settings.telegram_bot_token else "simulated_in_app",
    }


@router.delete("/technicians/me/telegram")
async def telegram_unlink(
    tech: Technician = Depends(get_current_technician),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    removed = await telegram_integration.unlink(session, tech.id)
    return {"ok": True, "unlinked": removed}
