"""Telegram webhook (authenticated by secret token header)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.errors import forbidden
from app.integrations import telegram as tg

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    secret = settings.telegram_webhook_secret
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(provided, secret):
        raise forbidden("Invalid Telegram webhook secret")
    update = await request.json()
    result = await tg.process_update(session, update)
    reply = result.get("reply")
    if reply:
        callback = update.get("callback_query")
        if callback and callback.get("id"):
            await tg.answer_callback(str(callback["id"]), reply[:180])
        chat_id = None
        if callback:
            chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
        else:
            chat_id = ((update.get("message") or {}).get("chat") or {}).get("id")
        if chat_id:
            markup = None
            jobs = result.get("jobs") or []
            if jobs:
                appt_id = jobs[0]["appointment_id"]
                markup = tg.assignment_keyboard(appt_id)
            delivered, detail = await tg.send_message(int(chat_id), reply, markup)
            return {"ok": True, "delivered": delivered, "detail": detail}
    return {"ok": True, "result": result}
