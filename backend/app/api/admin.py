"""Admin operations endpoints: metrics, schedules, handoffs, knowledge, audit, settings."""

from __future__ import annotations

import hmac
import uuid
from datetime import date, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import store
from app.api.deps import get_correlation_id, pagination, require_roles
from app.api.serializers import appointment_dict, appointment_page, repair_request_dict
from app.core.config import settings
from app.core.db import get_db, get_mongo_db, get_session_factory
from app.core.errors import bad_request, conflict, forbidden, not_found
from app.core.timeutil import (
    SLOT_LABELS,
    day_bounds_utc,
    local_date_of,
    now_utc,
    slot_label_for,
    today_local,
    tomorrow_local,
)
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    AuditEvent,
    CallAttempt,
    Customer,
    HumanHandoff,
    NotificationOutbox,
    RepairRequest,
    Technician,
    TechnicianAvailability,
    TelegramAccountLink,
    User,
    WaitingList,
    WaitingListOffer,
)
from app.rag.knowledge import knowledge_index
from app.schemas.requests import (
    ChatMessageRequest,
    DemoResetRequest,
    HandoffResolveRequest,
    KnowledgeReindexRequest,
    RescheduleRequest,
)
from app.services import audit, scenarios, scheduling, waitlist
from app.workers.outbox import process_once

router = APIRouter(prefix="/api/admin", tags=["admin"])
require_admin_user = require_roles("admin")


async def admin_user(user: User = Depends(require_admin_user)) -> User:
    return user


@router.get("/overview")
async def overview(
    day: date | None = Query(None, alias="date"),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    now = now_utc()
    day = day or tomorrow_local()
    start, end = day_bounds_utc(day)
    scope = (Appointment.slot_start >= start, Appointment.slot_start < end)
    status_counts = dict(
        (
            await session.execute(select(Appointment.status, func.count()).where(*scope).group_by(Appointment.status))
        ).all()
    )
    confirmed = status_counts.get("confirmed", 0)
    pending = status_counts.get("pending_confirmation", 0)
    cancelled = status_counts.get("cancelled", 0)
    total_appointments = sum(status_counts.values())
    rescheduled = (
        await session.scalar(
            select(func.count(func.distinct(AppointmentStatusHistory.appointment_id)))
            .join(Appointment, Appointment.id == AppointmentStatusHistory.appointment_id)
            .where(*scope, AppointmentStatusHistory.reason.ilike("%reschedule%"))
        )
    ) or 0
    techs = (await session.scalars(select(Technician).order_by(Technician.display_name))).unique().all()
    loads = dict(
        (
            await session.execute(
                select(Appointment.technician_id, func.count())
                .where(*scope, Appointment.status != "cancelled")
                .group_by(Appointment.technician_id)
            )
        ).all()
    )
    working = set(
        await session.scalars(
            select(TechnicianAvailability.technician_id).where(TechnicianAvailability.day_of_week == day.weekday())
        )
    )
    workload = [
        {
            "technician_id": str(t.id),
            "name": t.display_name,
            "jobs": loads.get(t.id, 0),
            "is_available": t.is_available and t.id in working,
            "max_daily_jobs": t.max_daily_jobs,
        }
        for t in techs
    ]
    available_techs = sum(w["is_available"] and w["jobs"] < w["max_daily_jobs"] for w in workload)

    async def count(stmt) -> int:
        return int((await session.execute(stmt)).scalar_one())

    waiting_count = await count(
        select(func.count()).select_from(WaitingList).where(WaitingList.status.in_(("active", "offered")))
    )
    open_handoffs = await count(
        select(func.count()).select_from(HumanHandoff).where(HumanHandoff.status.in_(("open", "claimed")))
    )
    urgent_handoffs = await count(
        select(func.count())
        .select_from(HumanHandoff)
        .where(HumanHandoff.status.in_(("open", "claimed")), HumanHandoff.severity == "urgent")
    )
    outbox_failed = await count(
        select(func.count()).select_from(NotificationOutbox).where(NotificationOutbox.status == "failed")
    )
    outbox_pending = await count(
        select(func.count()).select_from(NotificationOutbox).where(NotificationOutbox.status == "pending")
    )
    status_distribution = [{"status": k, "count": v} for k, v in status_counts.items()]
    outcome_rows = (
        await session.execute(
            select(CallAttempt.outcome, func.count())
            .where(CallAttempt.outcome.is_not(None))
            .group_by(CallAttempt.outcome)
        )
    ).all()
    confirmation_outcomes = [{"outcome": o, "count": int(c)} for o, c in outcome_rows]

    upcoming_rows = (
        (
            await session.execute(
                select(Appointment)
                .where(*scope, Appointment.status != "cancelled")
                .order_by(Appointment.slot_start)
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    customers = {
        c.id: c
        for c in await session.scalars(select(Customer).where(Customer.id.in_([a.customer_id for a in upcoming_rows])))
    }
    names = {t.id: t.display_name for t in techs}
    upcoming = [
        {
            "id": str(a.id),
            "reference": a.reference,
            "slot_label": slot_label_for(a.slot_start),
            "customer_name": customers[a.customer_id].user.full_name,
            "technician_name": names.get(a.technician_id, "Unassigned"),
            "status": a.status,
            "appliance": a.repair_request.appliance_category,
            "job_status": a.job_status,
        }
        for a in upcoming_rows
    ]

    audit_rows = (
        (
            await session.execute(
                select(AuditEvent)
                .where(AuditEvent.action != "login_success")
                .order_by(AuditEvent.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    recent_activity = [
        {
            "id": str(e.id),
            "action": e.action,
            "entity_type": e.entity_type,
            "entity_id": e.entity_id,
            "actor_role": e.actor_role,
            "at": e.created_at.isoformat(),
            "meta": e.meta,
        }
        for e in audit_rows
    ]

    handoff_rows = (
        (
            await session.execute(
                select(HumanHandoff)
                .where(HumanHandoff.status.in_(("open", "claimed")))
                .order_by(HumanHandoff.severity.desc(), HumanHandoff.created_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    escalation_queue = []
    for h in handoff_rows:
        cust = await session.get(Customer, h.customer_id) if h.customer_id else None
        escalation_queue.append(
            {
                "id": str(h.id),
                "reference": h.reference,
                "reason": h.reason,
                "severity": h.severity,
                "status": h.status,
                "customer_name": cust.user.full_name if cust and cust.user else None,
                "created_at": h.created_at.isoformat(),
            }
        )

    return {
        "date": day.isoformat(),
        "today": today_local().isoformat(),
        "metrics": {
            "total_appointments": total_appointments,
            "confirmed_appointments": confirmed,
            "pending_confirmations": pending,
            "cancelled_appointments": cancelled,
            "rescheduled_appointments": rescheduled,
            "available_technicians": available_techs,
            "total_technicians": len(techs),
            "waiting_list_count": waiting_count,
            "human_escalation_count": open_handoffs,
            "urgent_escalation_count": urgent_handoffs,
            "notification_delivery_failures": outbox_failed,
            "pending_notification_events": outbox_pending,
            "scheduled": total_appointments - cancelled,
        },
        "status_distribution": status_distribution,
        "technician_workload": workload,
        "confirmation_outcomes": confirmation_outcomes,
        "upcoming_appointments": upcoming,
        "recent_activity": recent_activity,
        "escalation_queue": escalation_queue,
        "generated_at": now.isoformat(),
    }


@router.get("/schedule")
async def admin_schedule(
    date_value: str | None = Query(default=None, alias="date"),
    view: str = Query(default="day", pattern="^(day|week)$"),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    try:
        base_day = date.fromisoformat(date_value) if date_value else tomorrow_local()
    except ValueError as exc:
        raise bad_request("invalid_date", "date must be YYYY-MM-DD") from exc
    techs = (await session.execute(select(Technician).order_by(Technician.display_name))).scalars().unique().all()

    if view == "week":
        days = []
        for offset in range(7):
            day = base_day + timedelta(days=offset)
            start, end = day_bounds_utc(day)
            rows = (
                (
                    await session.execute(
                        select(Appointment).where(
                            Appointment.slot_start >= start,
                            Appointment.slot_start < end,
                            Appointment.status != "cancelled",
                        )
                    )
                )
                .scalars()
                .all()
            )
            days.append(
                {
                    "date": day.isoformat(),
                    "weekday": day.strftime("%a"),
                    "total": len(rows),
                    "by_technician": [
                        {
                            "technician_id": str(t.id),
                            "name": t.display_name,
                            "jobs": len([a for a in rows if a.technician_id == t.id]),
                        }
                        for t in techs
                    ],
                }
            )
        return {"view": "week", "today": today_local().isoformat(), "from": base_day.isoformat(), "days": days}

    start, end = day_bounds_utc(base_day)
    rows = (
        (
            await session.execute(
                select(Appointment)
                .where(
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
    by_tech: dict[str, list[Appointment]] = {str(t.id): [] for t in techs}
    unassigned: list[Appointment] = []
    for a in rows:
        if a.technician_id and str(a.technician_id) in by_tech:
            by_tech[str(a.technician_id)].append(a)
        else:
            unassigned.append(a)

    conflicts: list[dict[str, Any]] = []
    for tid, jobs in by_tech.items():
        ordered = sorted(jobs, key=lambda j: j.slot_start)
        for a, b in zip(ordered, ordered[1:], strict=False):
            if b.slot_start < a.slot_end:
                conflicts.append({"technician_id": tid, "a": a.reference, "b": b.reference})

    availability = {
        row.technician_id: row
        for row in (
            await session.execute(
                select(TechnicianAvailability).where(TechnicianAvailability.day_of_week == base_day.weekday())
            )
        ).scalars()
    }
    customers = {
        c.id: c for c in await session.scalars(select(Customer).where(Customer.id.in_([a.customer_id for a in rows])))
    }
    technicians = []
    for t in techs:
        jobs = by_tech[str(t.id)]
        slots = []
        for label in SLOT_LABELS:
            job = next((j for j in jobs if slot_label_for(j.slot_start) == label), None)
            item = None
            if job is not None:
                rr = await session.get(RepairRequest, job.repair_request_id)
                cust = customers.get(job.customer_id)
                item = {
                    "appointment_id": str(job.id),
                    "reference": job.reference,
                    "status": job.status,
                    "job_status": job.job_status,
                    "appliance": rr.appliance_category if rr else "other",
                    "customer_name": cust.user.full_name if cust and cust.user else "",
                }
            window = availability.get(t.id)
            left, right = (time.fromisoformat(value) for value in label.split("-"))
            available = (
                item is None
                and t.is_available
                and window is not None
                and window.start_time <= left
                and right <= window.end_time
                and len(jobs) < t.max_daily_jobs
            )
            slots.append({"slot": label, "job": item, "available": available})
        technicians.append(
            {
                "technician_id": str(t.id),
                "name": t.display_name,
                "service_area": t.service_area,
                "is_available": t.is_available,
                "job_count": len(jobs),
                "max_daily_jobs": t.max_daily_jobs,
                "slots": slots,
            }
        )
    unassigned_items = [
        {
            "appointment_id": str(a.id),
            "reference": a.reference,
            "slot": slot_label_for(a.slot_start),
            "status": a.status,
        }
        for a in unassigned
    ]
    return {
        "view": "day",
        "date": base_day.isoformat(),
        "today": today_local().isoformat(),
        "tomorrow": tomorrow_local().isoformat(),
        "technicians": technicians,
        "unassigned": unassigned_items,
        "conflicts": conflicts,
        "total_jobs": len(rows),
    }


@router.get("/appointments")
async def admin_appointments(
    page: dict[str, int] = Depends(pagination),
    status_filter: str | None = Query(default=None, alias="status"),
    technician_id: str | None = Query(default=None),
    date_value: str | None = Query(default=None, alias="date"),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(Appointment)
    if status_filter:
        stmt = stmt.where(Appointment.status == status_filter)
    if technician_id:
        try:
            stmt = stmt.where(Appointment.technician_id == uuid.UUID(technician_id))
        except ValueError as exc:
            raise bad_request("invalid_technician", "technician_id is not valid") from exc
    if date_value:
        try:
            d = date.fromisoformat(date_value)
        except ValueError as exc:
            raise bad_request("invalid_date", "date must be YYYY-MM-DD") from exc
        s, e = day_bounds_utc(d)
        stmt = stmt.where(Appointment.slot_start >= s, Appointment.slot_start < e)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(Appointment.slot_start.desc()).offset(page["offset"]).limit(page["page_size"])
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": await appointment_page(session, rows, customers=True),
        "total": int(total),
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.get("/appointments/{appointment_id}")
async def admin_appointment_detail(
    appointment_id: str,
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    try:
        appt = await session.get(Appointment, uuid.UUID(appointment_id))
    except ValueError as exc:
        raise not_found("Appointment not found") from exc
    if appt is None:
        raise not_found("Appointment not found")
    data = await appointment_dict(session, appt, include_customer=True)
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
    handoffs = (
        (
            await session.execute(
                select(HumanHandoff)
                .where(HumanHandoff.appointment_id == appt.id)
                .order_by(HumanHandoff.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    data["handoffs"] = [
        {"id": str(h.id), "reference": h.reference, "reason": h.reason, "severity": h.severity, "status": h.status}
        for h in handoffs
    ]
    return data


@router.get("/repair-requests")
async def admin_repair_requests(
    page: dict[str, int] = Depends(pagination),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(RepairRequest).order_by(RepairRequest.created_at.desc())
    total = (await session.execute(select(func.count()).select_from(RepairRequest))).scalar_one()
    rows = (await session.execute(stmt.offset(page["offset"]).limit(page["page_size"]))).scalars().all()
    items = []
    for rr in rows:
        data = await repair_request_dict(session, rr)
        cust = await session.get(Customer, rr.customer_id)
        data["customer_name"] = cust.user.full_name if cust and cust.user else None
        items.append(data)
    return {"items": items, "total": int(total), "page": page["page"], "page_size": page["page_size"]}


@router.get("/calls")
async def admin_calls(
    page: dict[str, int] = Depends(pagination),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(CallAttempt)
    if status_filter:
        stmt = stmt.where(CallAttempt.status == status_filter)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(CallAttempt.created_at.desc()).offset(page["offset"]).limit(page["page_size"])
            )
        )
        .scalars()
        .all()
    )
    items = []
    for a in rows:
        appt = await session.get(Appointment, a.appointment_id)
        cust = await session.get(Customer, a.customer_id)
        items.append(
            {
                "id": str(a.id),
                "appointment_id": str(a.appointment_id),
                "appointment_reference": appt.reference if appt else None,
                "customer_name": cust.user.full_name if cust and cust.user else None,
                "conversation_id": a.conversation_id,
                "mode": a.mode,
                "provider": a.provider,
                "status": a.status,
                "attempt_number": a.attempt_number,
                "outcome": a.outcome,
                "created_at": a.created_at.isoformat(),
                "ended_at": a.ended_at.isoformat() if a.ended_at else None,
            }
        )
    return {"items": items, "total": int(total), "page": page["page"], "page_size": page["page_size"]}


@router.get("/conversations")
async def admin_conversations(
    limit: int = Query(default=30, ge=1, le=100),
    escalated: bool | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    docs = await store.list_conversations(limit=limit, escalated=escalated)
    items = []
    for d in docs:
        messages = d.get("messages") or []
        items.append(
            {
                "conversation_id": d.get("conversation_id"),
                "customer_id": d.get("customer_id"),
                "appointment_id": d.get("appointment_id"),
                "channel": d.get("channel"),
                "scenario": d.get("scenario"),
                "calling_mode": d.get("calling_mode"),
                "language": d.get("language"),
                "status": d.get("status"),
                "escalated": bool(d.get("escalated")),
                "message_count": len(messages),
                "last_message": messages[-1].get("content") if messages else None,
                "updated_at": d.get("updated_at"),
                "created_at": d.get("created_at"),
            }
        )
    return {"items": items}


@router.get("/conversations/{conversation_id}")
async def admin_conversation_detail(
    conversation_id: str,
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    doc = await store.get_conversation(conversation_id)
    if doc is None:
        raise not_found("Conversation not found")
    runs = await store.get_runs(conversation_id)
    handoffs = (
        (
            await session.execute(
                select(HumanHandoff)
                .where(HumanHandoff.conversation_id == conversation_id)
                .order_by(HumanHandoff.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "conversation": doc,
        "runs": runs,
        "handoffs": [
            {
                "id": str(h.id),
                "reference": h.reference,
                "reason": h.reason,
                "severity": h.severity,
                "status": h.status,
                "resolution_note": h.resolution_note,
                "created_at": h.created_at.isoformat(),
                "resolved_at": h.resolved_at.isoformat() if h.resolved_at else None,
            }
            for h in handoffs
        ],
        "langsmith": {
            "enabled": settings.langsmith_tracing,
            "project": settings.langsmith_project if settings.langsmith_tracing else None,
            "note": (
                "Trace metadata (scenario, agent, conversation_id) is attached to each LangGraph run."
                if settings.langsmith_tracing
                else "LANGSMITH_TRACING is disabled; local structured execution logs are shown instead."
            ),
        },
    }


@router.get("/handoffs")
async def admin_handoffs(
    status_filter: str | None = Query(default=None, alias="status"),
    page: dict[str, int] = Depends(pagination),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(HumanHandoff)
    if status_filter:
        stmt = stmt.where(HumanHandoff.status == status_filter)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(HumanHandoff.created_at.desc()).offset(page["offset"]).limit(page["page_size"])
            )
        )
        .scalars()
        .all()
    )
    items = []
    for h in rows:
        cust = await session.get(Customer, h.customer_id) if h.customer_id else None
        appt = await session.get(Appointment, h.appointment_id) if h.appointment_id else None
        items.append(
            {
                "id": str(h.id),
                "reference": h.reference,
                "reason": h.reason,
                "severity": h.severity,
                "status": h.status,
                "customer_name": cust.user.full_name if cust and cust.user else None,
                "customer_phone": cust.user.phone if cust and cust.user else None,
                "appointment_id": str(h.appointment_id) if h.appointment_id else None,
                "appointment_reference": appt.reference if appt else None,
                "appointment_status": appt.status if appt else None,
                "conversation_id": h.conversation_id,
                "context": h.context,
                "resolution_note": h.resolution_note,
                "owner": (await session.get(User, h.claimed_by)).full_name if h.claimed_by else "Unassigned",
                "claimed_by": str(h.claimed_by) if h.claimed_by else None,
                "created_at": h.created_at.isoformat(),
                "claimed_at": h.claimed_at.isoformat() if h.claimed_at else None,
                "resolved_at": h.resolved_at.isoformat() if h.resolved_at else None,
            }
        )
    return {"items": items, "total": int(total), "page": page["page"], "page_size": page["page_size"]}


@router.post("/handoffs/{handoff_id}/claim")
async def claim_handoff(
    handoff_id: str,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    try:
        h = await session.get(HumanHandoff, uuid.UUID(handoff_id), with_for_update=True)
    except ValueError as exc:
        raise not_found("Handoff not found") from exc
    if h is None:
        raise not_found("Handoff not found")
    if h.status == "resolved":
        raise conflict("already_resolved", "Handoff is already resolved.")
    if h.status == "claimed" and h.claimed_by != user.id:
        raise conflict("already_claimed", "Handoff is claimed by another coordinator.")
    h.status = "claimed"
    h.claimed_by = user.id
    h.claimed_at = h.claimed_at or now_utc()
    audit.record_audit(
        session,
        action="handoff_claimed",
        entity_type="human_handoff",
        entity_id=str(h.id),
        actor_user_id=str(user.id),
        actor_role="admin",
        correlation_id=correlation_id,
        meta={"reference": h.reference},
    )
    await session.commit()
    return {"ok": True, "id": str(h.id), "status": h.status, "reference": h.reference}


@router.post("/handoffs/{handoff_id}/resolve")
async def resolve_handoff(
    handoff_id: str,
    payload: HandoffResolveRequest,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    try:
        h = await session.get(HumanHandoff, uuid.UUID(handoff_id), with_for_update=True)
    except ValueError as exc:
        raise not_found("Handoff not found") from exc
    if h is None:
        raise not_found("Handoff not found")
    if h.status == "resolved":
        raise conflict("already_resolved", "Handoff is already resolved.")
    if h.claimed_by and h.claimed_by != user.id:
        raise conflict("already_claimed", "Another coordinator owns this case.")
    h.status = "resolved"
    h.resolution_note = payload.resolution_note.strip()
    h.resolved_at = now_utc()
    if h.claimed_by is None:
        h.claimed_by = user.id
        h.claimed_at = h.claimed_at or now_utc()
    appointment_restored = None
    if h.appointment_id is not None:
        appt = await session.get(Appointment, h.appointment_id)
        if appt is not None and appt.status == "human_assistance_required":
            old = appt.status
            appt.status = "confirmed" if appt.technician_id else "pending_confirmation"
            appointment_restored = appt.status
            session.add(
                AppointmentStatusHistory(
                    appointment_id=appt.id,
                    from_status=old,
                    to_status=appt.status,
                    actor=f"admin:{user.full_name}",
                    reason=f"handoff {h.reference} resolved: {payload.resolution_note[:160]}",
                )
            )
    audit.record_audit(
        session,
        action="handoff_resolved",
        entity_type="human_handoff",
        entity_id=str(h.id),
        actor_user_id=str(user.id),
        actor_role="admin",
        correlation_id=correlation_id,
        meta={"reference": h.reference, "appointment_restored": appointment_restored},
    )
    await session.commit()
    return {
        "ok": True,
        "id": str(h.id),
        "status": "resolved",
        "reference": h.reference,
        "appointment_status": appointment_restored,
    }


@router.get("/technicians")
async def admin_technicians(
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    techs = (await session.execute(select(Technician))).scalars().unique().all()
    tomorrow = tomorrow_local()
    start, end = day_bounds_utc(tomorrow)
    items = []
    for t in techs:
        jobs = (
            (
                await session.execute(
                    select(Appointment).where(
                        Appointment.technician_id == t.id,
                        Appointment.slot_start >= start,
                        Appointment.slot_start < end,
                        Appointment.status != "cancelled",
                    )
                )
            )
            .scalars()
            .all()
        )
        link = (
            await session.execute(select(TelegramAccountLink).where(TelegramAccountLink.technician_id == t.id))
        ).scalar_one_or_none()
        items.append(
            {
                "id": str(t.id),
                "name": t.display_name,
                "email": t.user.email if t.user else None,
                "phone": t.phone,
                "service_area": t.service_area,
                "skills": sorted(s.category for s in t.skills),
                "is_available": t.is_available,
                "max_daily_jobs": t.max_daily_jobs,
                "work_start": t.work_start.isoformat(timespec="minutes"),
                "work_end": t.work_end.isoformat(timespec="minutes"),
                "tomorrow_jobs": len(jobs),
                "telegram_linked": bool(link and link.is_active),
            }
        )
    return {"items": items}


@router.patch("/technicians/{technician_id}/availability")
async def set_technician_availability(
    technician_id: str,
    is_available: bool = Query(...),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    try:
        tech = await session.get(Technician, uuid.UUID(technician_id))
    except ValueError as exc:
        raise not_found("Technician not found") from exc
    if tech is None:
        raise not_found("Technician not found")
    tech.is_available = is_available
    await session.commit()
    return {"ok": True, "id": str(tech.id), "is_available": tech.is_available}


@router.get("/waiting-list")
async def admin_waiting_list(
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    rows = (await session.execute(select(WaitingList).order_by(WaitingList.created_at))).scalars().all()
    offers = (
        (await session.execute(select(WaitingListOffer).order_by(WaitingListOffer.created_at.desc()).limit(50)))
        .scalars()
        .all()
    )
    entries = []
    for w in rows:
        cust = await session.get(Customer, w.customer_id)
        entries.append(
            {
                "id": str(w.id),
                "customer_name": cust.user.full_name if cust and cust.user else None,
                "customer_id": str(w.customer_id),
                "appliance": w.appliance_category,
                "problem": w.problem_description,
                "address": w.address,
                "preferred_date": w.preferred_date.isoformat(),
                "preferred_slot": w.preferred_slot,
                "urgency": w.urgency,
                "status": w.status,
                "created_at": w.created_at.isoformat(),
            }
        )
    offer_items = []
    for o in offers:
        wl = await session.get(WaitingList, o.waiting_list_id)
        cust = await session.get(Customer, wl.customer_id) if wl else None
        cancelled = await session.get(Appointment, o.cancelled_appointment_id)
        offer_items.append(
            {
                "id": str(o.id),
                "waiting_list_id": str(o.waiting_list_id),
                "customer_name": cust.user.full_name if cust and cust.user else None,
                "appliance": wl.appliance_category if wl else None,
                "slot": slot_label_for(o.slot_start),
                "date": local_date_of(o.slot_start).isoformat(),
                "status": o.status,
                "reason": o.reason,
                "cancelled_appointment_reference": cancelled.reference if cancelled else None,
                "expires_at": o.expires_at.isoformat(),
                "created_at": o.created_at.isoformat(),
                "responded_at": o.responded_at.isoformat() if o.responded_at else None,
            }
        )
    return {"entries": entries, "offers": offer_items}


@router.get("/knowledge")
async def admin_knowledge(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    status = knowledge_index.status()
    chunks = knowledge_index.chunks()
    return {
        **status,
        "chunks": [
            {
                "chunk_id": c.chunk_id,
                "doc_id": c.doc_id,
                "title": c.title,
                "heading": c.heading,
                "preview": c.text[:200],
            }
            for c in chunks
        ],
    }


@router.post("/knowledge/query")
def query_knowledge(payload: ChatMessageRequest, _: User = Depends(admin_user)) -> dict[str, Any]:
    return knowledge_index.ask(payload.message)


@router.post("/knowledge/reindex")
async def admin_reindex_knowledge(
    payload: KnowledgeReindexRequest,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    previous = knowledge_index.version
    status = knowledge_index.build(persist=True)
    audit.record_audit(
        session,
        action="knowledge_reindexed",
        entity_type="knowledge_base",
        entity_id=status["version"],
        actor_user_id=str(user.id),
        actor_role="admin",
        correlation_id=correlation_id,
        meta={"previous_version": previous, "new_version": status["version"], "note": payload.note},
    )
    await session.commit()
    return {"ok": True, "previous_version": previous, **status}


@router.get("/notifications")
async def admin_notifications(
    page: dict[str, int] = Depends(pagination),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(NotificationOutbox)
    if status_filter:
        stmt = stmt.where(NotificationOutbox.status == status_filter)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(NotificationOutbox.created_at.desc()).offset(page["offset"]).limit(page["page_size"])
            )
        )
        .scalars()
        .all()
    )
    counts = (
        await session.execute(select(NotificationOutbox.status, func.count()).group_by(NotificationOutbox.status))
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "event_id": str(r.event_id),
                "event_type": r.event_type,
                "status": r.status,
                "attempts": r.attempts,
                "last_error": r.last_error,
                "next_attempt_at": r.next_attempt_at.isoformat(),
                "created_at": r.created_at.isoformat(),
                "processed_at": r.processed_at.isoformat() if r.processed_at else None,
                "delivery_result": (r.payload or {}).get("delivery_result"),
            }
            for r in rows
        ],
        "total": int(total),
        "status_counts": {s: int(c) for s, c in counts},
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.post("/notifications/outbox/{outbox_id}/retry")
async def retry_outbox_event(
    outbox_id: str,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
) -> dict[str, Any]:
    try:
        row = await session.get(NotificationOutbox, uuid.UUID(outbox_id), with_for_update=True)
    except ValueError as exc:
        raise not_found("Outbox event not found") from exc
    if row is None:
        raise not_found("Outbox event not found")
    if row.status != "failed":
        raise conflict("not_failed", "Only failed notifications can be retried.")
    row.status = "pending"
    row.attempts = 0
    row.next_attempt_at = now_utc()
    row.last_error = None
    audit.record_audit(
        session,
        action="outbox_event_retried",
        entity_type="notification_outbox",
        entity_id=str(row.id),
        actor_user_id=str(user.id),
        actor_role="admin",
        correlation_id=correlation_id,
    )
    await session.commit()
    return {"ok": True, "id": str(row.id), "status": "pending"}


@router.post("/notifications/process")
async def process_notifications_now(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    return await process_once()


@router.get("/analytics")
async def admin_analytics(
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    today = today_local()
    days = []
    for offset in range(-6, 2):
        day = today + timedelta(days=offset)
        start, end = day_bounds_utc(day)
        count = (
            await session.execute(
                select(func.count())
                .select_from(Appointment)
                .where(Appointment.slot_start >= start, Appointment.slot_start < end)
            )
        ).scalar_one()
        days.append({"date": day.isoformat(), "label": day.strftime("%a"), "appointments": int(count)})

    appliance_rows = (
        await session.execute(
            select(RepairRequest.appliance_category, func.count()).group_by(RepairRequest.appliance_category)
        )
    ).all()
    outcome_rows = (
        await session.execute(
            select(CallAttempt.outcome, func.count())
            .where(CallAttempt.outcome.is_not(None))
            .group_by(CallAttempt.outcome)
        )
    ).all()
    offer_rows = (
        await session.execute(select(WaitingListOffer.status, func.count()).group_by(WaitingListOffer.status))
    ).all()
    delivery_rows = (
        await session.execute(select(NotificationOutbox.status, func.count()).group_by(NotificationOutbox.status))
    ).all()
    return {
        "appointments_per_day": days,
        "appliance_distribution": [{"appliance": a, "count": int(c)} for a, c in appliance_rows],
        "confirmation_outcomes": [{"outcome": o, "count": int(c)} for o, c in outcome_rows],
        "waitlist_offer_status": [{"status": s, "count": int(c)} for s, c in offer_rows],
        "notification_status": [{"status": s, "count": int(c)} for s, c in delivery_rows],
    }


@router.get("/audit-logs")
async def admin_audit_logs(
    page: dict[str, int] = Depends(pagination),
    action: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    stmt = select(AuditEvent)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(AuditEvent.created_at.desc()).offset(page["offset"]).limit(page["page_size"])
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": str(e.id),
                "action": e.action,
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "actor_role": e.actor_role,
                "actor_user_id": str(e.actor_user_id) if e.actor_user_id else None,
                "correlation_id": e.correlation_id,
                "meta": e.meta,
                "created_at": e.created_at.isoformat(),
            }
            for e in rows
        ],
        "total": int(total),
        "page": page["page"],
        "page_size": page["page_size"],
    }


@router.get("/system")
async def admin_system(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    from app.api.health import _probe
    from app.core.db import ping_mongo, ping_postgres

    pg_state, pg_ms, pg_err = await _probe(ping_postgres)
    mongo_state, mongo_ms, mongo_err = await _probe(ping_mongo)
    mongo_collections: dict[str, int] = {}
    if mongo_state == "ok":
        try:
            db = get_mongo_db()
            mongo_collections = {
                "conversations": await db["conversations"].count_documents({}),
                "agent_runs": await db["agent_runs"].count_documents({}),
            }
        except Exception as exc:  # noqa: BLE001
            mongo_collections = {"error": type(exc).__name__}  # type: ignore[dict-item]
    return {
        "runtime": settings.public_runtime(),
        "dependencies": {
            "postgresql": {"status": pg_state, "latency_ms": pg_ms, **({"error": pg_err} if pg_err else {})},
            "mongodb": {"status": mongo_state, "latency_ms": mongo_ms, **({"error": mongo_err} if mongo_err else {})},
        },
        "mongo_collections": mongo_collections,
        "knowledge_base": knowledge_index.status(),
        "worker": {"inline": settings.worker_inline, "poll_seconds": settings.worker_poll_seconds},
        "limits": {
            "reservation_expiry_minutes": settings.reservation_expiry_minutes,
            "max_call_attempts": settings.max_call_attempts,
            "max_clarifications": settings.max_clarifications,
            "business_hours": "09:00-18:00",
            "slot_length_minutes": 60,
        },
    }


@router.get("/settings")
async def admin_settings(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    return settings.public_runtime()


@router.get("/scenarios")
async def list_scenarios(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    return {"scenarios": scenarios.SCENARIOS}


@router.post("/scenarios/{case_id}/run")
async def run_scenario_endpoint(
    case_id: str,
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    if not settings.demo_mode or settings.app_env == "production":
        raise forbidden("Scenario Lab is available only in demo mode")
    try:
        return await scenarios.run_scenario(case_id)
    except KeyError as exc:
        raise not_found("Scenario not found") from exc


@router.post("/demo/reset")
async def demo_reset(
    payload: DemoResetRequest,
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    if not settings.demo_mode or settings.app_env == "production":
        raise forbidden("Demo reset is disabled outside development DEMO_MODE")
    if not hmac.compare_digest(payload.token, settings.demo_reset_token):
        raise forbidden("Invalid demo reset token")
    from app.seed import reset_demo

    summary = await reset_demo(get_session_factory())
    return {"ok": True, "summary": summary}


@router.get("/waitlist/expire")
async def expire_waitlist_now(
    _: User = Depends(admin_user),
) -> dict[str, Any]:
    async with get_session_factory()() as session:
        count = await waitlist.expire_offers(session)
    return {"expired": count}


@router.post("/appointments/{appointment_id}/reschedule")
async def move_visit(
    appointment_id: uuid.UUID,
    payload: RescheduleRequest,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
):
    try:
        result = await scheduling.reschedule_appointment(
            session,
            appointment_id,
            new_day=payload.new_date,
            new_slot=payload.new_slot,
            actor=f"admin:{user.full_name}",
            reason=payload.reason or "admin reschedule",
        )
        if result["status"] != "rescheduled":
            raise conflict(result["status"], result.get("message") or "Choose a different available slot.")
        audit.record_audit(
            session,
            action="appointment_rescheduled",
            entity_type="appointment",
            entity_id=str(appointment_id),
            actor_user_id=str(user.id),
            actor_role="admin",
            meta={"date": payload.new_date.isoformat(), "slot": payload.new_slot},
        )
        await session.commit()
        return result
    except ValueError as exc:
        raise bad_request("invalid_slot", "Select a valid one-hour service slot.") from exc
    except IntegrityError as exc:
        await session.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23P01":
            raise
        raise conflict("slot_taken", "The slot just filled. Choose another time.") from exc


@router.post("/handoffs/{handoff_id}/notes")
async def note_handoff(
    handoff_id: uuid.UUID,
    payload: HandoffResolveRequest,
    reopen: bool = False,
    user: User = Depends(admin_user),
    session: AsyncSession = Depends(get_db),
):
    case = await session.get(HumanHandoff, handoff_id, with_for_update=True)
    if not case:
        raise not_found("Case not found")
    note = payload.resolution_note.strip()
    if len(note) < 2 or reopen != (case.status == "resolved"):
        raise conflict("invalid_note", "Refresh the case and add a note.")
    if case.claimed_by and case.claimed_by != user.id and not reopen:
        raise conflict("already_claimed", "Another coordinator owns this case.")
    if reopen:
        case.status = "open"
        case.claimed_by = case.claimed_at = case.resolved_at = None
    context = case.context or {}
    case.context = {
        **context,
        "notes": [
            *context.get("notes", []),
            {"by": user.full_name, "at": now_utc().isoformat(), "note": note, "reopen": reopen},
        ],
    }
    audit.record_audit(
        session,
        action="handoff_reopened" if reopen else "handoff_note",
        entity_type="human_handoff",
        entity_id=str(case.id),
        actor_user_id=str(user.id),
        actor_role="admin",
        meta={"reference": case.reference},
    )
    await session.commit()
    return {"ok": True}
