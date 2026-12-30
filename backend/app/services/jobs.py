"""Technician job status transitions and customer-facing tracking state."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import now_utc
from app.models import Appointment, AppointmentStatusHistory, RepairRequest
from app.services import outbox

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "assigned": {"acknowledged", "unable_to_complete"},
    "acknowledged": {"on_the_way", "unable_to_complete"},
    "on_the_way": {"arrived", "unable_to_complete"},
    "arrived": {"in_progress", "unable_to_complete"},
    "in_progress": {"completed", "unable_to_complete"},
    "completed": set(),
    "unable_to_complete": set(),
}

JOB_STATUS_LABELS = {
    "assigned": "Technician assigned",
    "acknowledged": "Technician acknowledged",
    "on_the_way": "Technician on the way",
    "arrived": "Technician arrived",
    "in_progress": "Repair in progress",
    "completed": "Repair completed",
    "unable_to_complete": "Unable to complete",
}

TRACKING_STAGES = [
    ("request_submitted", "Request submitted"),
    ("awaiting_confirmation", "Awaiting confirmation"),
    ("confirmed", "Confirmed"),
    ("technician_assigned", "Technician assigned"),
    ("technician_acknowledged", "Technician acknowledged"),
    ("on_the_way", "Technician on the way"),
    ("arrived", "Technician arrived"),
    ("in_progress", "Repair in progress"),
    ("completed", "Repair completed"),
]


def tracking_state(appt: Appointment) -> dict[str, Any]:
    """Customer-facing tracking state derived from real backend fields."""
    if appt.status == "cancelled":
        return {"code": "cancelled", "label": "Cancelled", "terminal": True}
    if appt.status == "unable_to_complete" or appt.job_status == "unable_to_complete":
        return {"code": "unable_to_complete", "label": "Unable to complete", "terminal": True}
    if appt.status == "completed" or appt.job_status == "completed":
        return {"code": "completed", "label": "Repair completed", "terminal": True}
    if appt.status == "human_assistance_required":
        return {"code": "human_assistance_required", "label": "Human assistance required", "terminal": False}
    if appt.status == "rescheduling_required":
        return {"code": "rescheduling_required", "label": "Rescheduling required", "terminal": False}
    job = appt.job_status
    if job == "in_progress":
        return {"code": "in_progress", "label": "Repair in progress", "terminal": False}
    if job == "arrived":
        return {"code": "arrived", "label": "Technician arrived", "terminal": False}
    if job == "on_the_way":
        return {"code": "on_the_way", "label": "Technician on the way", "terminal": False}
    if job == "acknowledged":
        return {"code": "technician_acknowledged", "label": "Technician acknowledged", "terminal": False}
    if appt.technician_id is not None and appt.status == "confirmed":
        return {"code": "technician_assigned", "label": "Technician assigned", "terminal": False}
    if appt.status == "confirmed":
        return {"code": "confirmed", "label": "Confirmed", "terminal": False}
    if appt.status == "pending_confirmation":
        return {"code": "awaiting_confirmation", "label": "Awaiting confirmation", "terminal": False}
    return {"code": appt.status, "label": appt.status.replace("_", " ").title(), "terminal": False}


def timeline_for(appt: Appointment) -> list[dict[str, Any]]:
    current = tracking_state(appt)
    if current["code"] in ("cancelled", "unable_to_complete", "human_assistance_required", "rescheduling_required"):
        stages = [("request_submitted", "Request submitted"), (current["code"], current["label"])]
        return [
            {"code": c, "label": lbl, "done": True, "current": c == current["code"]}
            for c, lbl in stages
        ]
    codes = [c for c, _ in TRACKING_STAGES]
    idx = codes.index(current["code"]) if current["code"] in codes else 0
    out = []
    for i, (code, label) in enumerate(TRACKING_STAGES):
        out.append({"code": code, "label": label, "done": i <= idx, "current": i == idx})
    return out


async def transition_job_status(
    session: AsyncSession,
    appt: Appointment,
    *,
    new_status: str,
    actor: str,
    note: str | None = None,
) -> dict[str, Any]:
    """Validate and apply one technician job-status transition."""
    if appt.status != "confirmed":
        return {"ok": False, "message": "Only confirmed visits can progress."}
    current = appt.job_status or ("assigned" if appt.technician_id else None)
    if current is None:
        return {"ok": False, "message": "This job has no active assignment."}
    allowed = ALLOWED_TRANSITIONS.get(current, set())
    if new_status not in allowed:
        return {
            "ok": False,
            "message": (
                f"Cannot move from '{current.replace('_', ' ')}' to "
                f"'{new_status.replace('_', ' ')}'."
            ),
            "current_status": current,
            "allowed": sorted(allowed),
        }

    appt.job_status = new_status
    if note:
        appt.notes = ((appt.notes or "") + "\n" + note).strip()[:2000]
    if new_status == "acknowledged":
        appt.acknowledged_at = now_utc()
    if new_status == "completed":
        appt.completed_at = now_utc()
        appt.status = "completed"
    if new_status == "unable_to_complete":
        appt.status = "unable_to_complete"

    rr = await session.get(RepairRequest, appt.repair_request_id)
    if rr is not None:
        rr.status = new_status

    session.add(
        AppointmentStatusHistory(
            appointment_id=appt.id,
            from_status=current,
            to_status=new_status,
            actor=actor,
            reason=note[:240] if note else None,
        )
    )
    label = JOB_STATUS_LABELS.get(new_status, new_status.replace("_", " ").title())
    outbox.enqueue_event(
        session,
        outbox.REPAIR_STATUS_UPDATED,
        {
            "recipient_customer_id": str(appt.customer_id),
            "title": f"{label} — {appt.reference}",
            "body": f"Your repair {appt.reference}: {label}.",
            "data": {
                "appointment_id": str(appt.id),
                "reference": appt.reference,
                "job_status": new_status,
                "tracking": tracking_state(appt),
            },
        },
    )
    await session.flush()
    return {
        "ok": True,
        "appointment_id": str(appt.id),
        "reference": appt.reference,
        "job_status": new_status,
        "tracking": tracking_state(appt),
        "message": f"{appt.reference} updated to {label}.",
    }
