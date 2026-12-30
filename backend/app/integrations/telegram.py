"""Telegram Bot adapter: account linking, technician commands and notifications.

Security:
- usernames are never proof of identity; linking uses a single-use, expiring
  token bound to a verified technician account
- every callback is authorized against the technician that owns the chat id
- full customer addresses/phone numbers are not sent to Telegram
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeutil import day_bounds_utc, format_local, now_utc, today_local, tomorrow_local
from app.models import (
    Appointment,
    RepairRequest,
    Technician,
    TelegramAccountLink,
)

logger = logging.getLogger("repairflow.telegram")
API_BASE = "https://api.telegram.org"

ALLOWED_TECH_TRANSITIONS = {
    "assigned": {"acknowledged", "unable_to_complete"},
    "acknowledged": {"on_the_way", "unable_to_complete"},
    "on_the_way": {"arrived", "unable_to_complete"},
    "arrived": {"in_progress", "unable_to_complete"},
    "in_progress": {"completed", "unable_to_complete"},
    "completed": set(),
    "unable_to_complete": set(),
}


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def send_message(
    chat_id: int, text: str, reply_markup: dict[str, Any] | None = None
) -> tuple[bool, str]:
    if not settings.telegram_bot_token:
        return False, "bot_token_missing"
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(
                f"{API_BASE}/bot{settings.telegram_bot_token}/sendMessage", json=payload
            )
        if res.status_code >= 400:
            return False, f"telegram_http_{res.status_code}"
        return True, "sent"
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


async def answer_callback(callback_query_id: str, text: str = "") -> None:
    if not settings.telegram_bot_token:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{API_BASE}/bot{settings.telegram_bot_token}/answerCallbackQuery",
                json={"callback_query_id": callback_query_id, "text": text},
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram callback answer failed: %s", type(exc).__name__)


# ── account linking ──────────────────────────────────────────────────────────


async def create_link_token(session: AsyncSession, technician_id) -> dict[str, Any]:
    token = secrets.token_urlsafe(24)
    expires = now_utc() + timedelta(minutes=15)
    link = (
        await session.execute(
            select(TelegramAccountLink).where(TelegramAccountLink.technician_id == technician_id)
        )
    ).scalar_one_or_none()
    if link is None:
        link = TelegramAccountLink(
            technician_id=technician_id,
            link_token_hash=_hash_token(token),
            link_token_expires_at=expires,
            is_active=False,
        )
        session.add(link)
    else:
        link.link_token_hash = _hash_token(token)
        link.link_token_expires_at = expires
    return {
        "token": token,
        "expires_at": expires.isoformat(),
        "command": f"/start {token}",
        "bot_configured": bool(settings.telegram_bot_token),
        "label": (
            "Send this command to the RepairFlow bot in Telegram."
            if settings.telegram_bot_token
            else "Bot token is not configured. The command is shown for the demo; delivery stays simulated."
        ),
    }


async def link_chat_by_token(session: AsyncSession, token: str, chat_id: int) -> dict[str, Any]:
    token_hash = _hash_token(token)
    link = (
        await session.execute(
            select(TelegramAccountLink).where(
                TelegramAccountLink.link_token_hash == token_hash,
                TelegramAccountLink.is_active.is_(False),
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if link is None:
        return {"ok": False, "message": "This link token is not valid. Generate a new one in the portal."}
    if link.link_token_expires_at is None or link.link_token_expires_at <= now_utc():
        return {"ok": False, "message": "This link token has expired. Generate a new one in the portal."}
    existing = (
        await session.execute(
            select(TelegramAccountLink).where(
                TelegramAccountLink.telegram_chat_id == chat_id,
                TelegramAccountLink.id != link.id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.is_active = False
        existing.telegram_chat_id = None
    tech = await session.get(Technician, link.technician_id)
    link.telegram_chat_id = chat_id
    link.is_active = True
    link.linked_at = now_utc()
    # single-use: clear the token after successful linking
    link.link_token_hash = None
    link.link_token_expires_at = None
    await session.commit()
    name = tech.display_name if tech else "technician"
    return {
        "ok": True,
        "message": (
            f"Linked. Welcome {name}. Commands: /today /tomorrow /jobs /pending /help"
        ),
    }


async def unlink(session: AsyncSession, technician_id) -> bool:
    link = (
        await session.execute(
            select(TelegramAccountLink).where(TelegramAccountLink.technician_id == technician_id)
        )
    ).scalar_one_or_none()
    if link is None:
        return False
    link.is_active = False
    link.telegram_chat_id = None
    link.linked_at = None
    link.link_token_hash = None
    link.link_token_expires_at = None
    await session.commit()
    return True


async def technician_for_chat(session: AsyncSession, chat_id: int) -> Technician | None:
    link = (
        await session.execute(
            select(TelegramAccountLink).where(
                TelegramAccountLink.telegram_chat_id == chat_id,
                TelegramAccountLink.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if link is None:
        return None
    return await session.get(Technician, link.technician_id)


# ── bot message / callback handling ─────────────────────────────────────────


def _job_line(appt: Appointment, rr: RepairRequest) -> str:
    return (
        f"{appt.reference} | {rr.appliance_category.replace('_', ' ')} | "
        f"{format_local(appt.slot_start)} | {appt.job_status or appt.status}"
    )


async def _jobs_for_day(session: AsyncSession, tech: Technician, day) -> list[tuple[Appointment, RepairRequest]]:
    start, end = day_bounds_utc(day)
    rows = (
        await session.execute(
            select(Appointment, RepairRequest)
            .join(RepairRequest, RepairRequest.id == Appointment.repair_request_id)
            .where(
                Appointment.technician_id == tech.id,
                Appointment.slot_start >= start,
                Appointment.slot_start < end,
                Appointment.status.notin_(("cancelled",)),
            )
            .order_by(Appointment.slot_start)
        )
    ).all()
    return [(a, r) for a, r in rows]


async def process_update(session: AsyncSession, update: dict[str, Any]) -> dict[str, Any]:
    """Process one Telegram update (message or callback). Returns a reply object."""
    source = update.get("callback_query") or update.get("message") or {}
    chat = (source.get("message") or source).get("chat") or {}
    if chat.get("type") != "private" or chat.get("id") != (source.get("from") or {}).get("id"):
        return {"ok": False, "reply": "Use a private chat with the bot."}
    if "callback_query" in update:
        cq = update["callback_query"]
        data = str(cq.get("data") or "")
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
        user = await technician_for_chat(session, int(chat_id)) if chat_id else None
        if user is None:
            return {"ok": False, "reply": "This chat is not linked to a technician account."}
        parts = data.split(":")
        action = parts[0]
        appointment_id = parts[1] if len(parts) > 1 else ""
        if action == "ack":
            result = await update_job_status(session, user, appointment_id, "acknowledged")
            return {"ok": result.get("ok", False), "reply": result.get("message", "")}
        if action == "status" and len(parts) > 2:
            result = await update_job_status(session, user, appointment_id, parts[2])
            return {"ok": result.get("ok", False), "reply": result.get("message", "")}
        if action == "view":
            appt = await _appointment_for_tech(session, user, appointment_id)
            if appt is None:
                return {"ok": False, "reply": "Job not found for your account."}
            rr = await session.get(RepairRequest, appt.repair_request_id)
            return {
                "ok": True,
                "reply": (
                    f"{appt.reference}\nAppliance: {rr.appliance_category.replace('_', ' ')}\n"
                    f"Problem: {rr.problem_description}\nTime: {format_local(appt.slot_start)}\n"
                    f"Status: {appt.job_status or appt.status}\n"
                    "Open the technician portal for address and contact details."
                ),
            }
        return {"ok": False, "reply": "Unknown action."}

    message = update.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = str(message.get("text") or "").strip()
    if not chat_id or not text:
        return {"ok": False, "reply": "Unsupported update."}

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].strip():
            result = await link_chat_by_token(session, parts[1].strip(), int(chat_id))
            return {**result, "reply": result.get("message")}
        tech = await technician_for_chat(session, int(chat_id))
        if tech is None:
            return {
                "ok": False,
                "reply": (
                    "This chat is not linked. Open the technician portal, generate a link "
                    "command and send it here."
                ),
            }
        return {"ok": True, "reply": f"Hello {tech.display_name}. Use /today /tomorrow /jobs /pending /help."}

    tech = await technician_for_chat(session, int(chat_id))
    if tech is None:
        return {
            "ok": False,
            "reply": "This chat is not linked to a verified technician account. Use /start <link-token>.",
        }

    cmd = text.split()[0].lower().split("@")[0]
    if cmd == "/help":
        return {
            "ok": True,
            "reply": (
                "Commands:\n/today — today's jobs\n/tomorrow — tomorrow's schedule\n"
                "/jobs — assigned jobs\n/pending — jobs waiting for acknowledgement\n/help — this message\n\n"
                "Job details and customer contact stay in the authenticated technician portal."
            ),
        }
    if cmd in ("/today", "/tomorrow", "/jobs", "/pending"):
        if cmd == "/today":
            jobs = await _jobs_for_day(session, tech, today_local())
        elif cmd == "/tomorrow":
            jobs = await _jobs_for_day(session, tech, tomorrow_local())
        else:
            rows = (
                await session.execute(
                    select(Appointment, RepairRequest)
                    .join(RepairRequest, RepairRequest.id == Appointment.repair_request_id)
                    .where(
                        Appointment.technician_id == tech.id,
                        Appointment.status.in_(("confirmed", "pending_confirmation")),
                    )
                    .order_by(Appointment.slot_start)
                )
            ).all()
            jobs = [(a, r) for a, r in rows]
            if cmd == "/pending":
                jobs = [(a, r) for a, r in jobs if (a.job_status or "") == "assigned"]
        if not jobs:
            return {"ok": True, "reply": "No jobs found."}
        lines = [f"{len(jobs)} job(s):"] + [_job_line(a, r) for a, r in jobs[:15]]
        return {
            "ok": True,
            "reply": "\n".join(lines),
            "jobs": [
                {
                    "appointment_id": str(a.id),
                    "reference": a.reference,
                    "job_status": a.job_status,
                }
                for a, _ in jobs
            ],
        }
    return {"ok": True, "reply": "Unknown command. Use /help."}


async def _appointment_for_tech(session: AsyncSession, tech: Technician, appointment_id: str) -> Appointment | None:
    import uuid

    try:
        appt = await session.get(Appointment, uuid.UUID(appointment_id), with_for_update={"of": Appointment})
    except ValueError:
        return None
    if appt is None or appt.technician_id != tech.id:
        return None
    return appt


async def update_job_status(
    session: AsyncSession, tech: Technician, appointment_id: str, new_status: str
) -> dict[str, Any]:
    from app.services.jobs import transition_job_status

    appt = await _appointment_for_tech(session, tech, appointment_id)
    if appt is None:
        return {"ok": False, "message": "Job not found for your account."}
    result = await transition_job_status(
        session, appt, new_status=new_status, actor=f"telegram:{tech.display_name}"
    )
    if result.get("ok"):
        from app.services.audit import record_audit
        record_audit(session, action="telegram_job_status", entity_type="appointment",
                     entity_id=str(appt.id), actor_user_id=str(tech.user_id), actor_role="technician",
                     meta={"status": new_status})
    await session.commit()
    if not result.get("ok"):
        return {"ok": False, "message": result.get("message", "Transition not allowed.")}
    return {"ok": True, "message": f"{appt.reference}: status updated to {new_status.replace('_', ' ')}."}


def assignment_keyboard(appointment_id: str) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Acknowledge", "callback_data": f"ack:{appointment_id}"},
                {"text": "View job", "callback_data": f"view:{appointment_id}"},
            ],
            [
                {"text": "On the way", "callback_data": f"status:{appointment_id}:on_the_way"},
                {"text": "Arrived", "callback_data": f"status:{appointment_id}:arrived"},
            ],
        ]
    }
