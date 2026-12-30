from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.agents import extraction, store
from app.core.config import settings
from app.core.db import get_session_factory
from app.core.errors import ApiError
from app.core.timeutil import now_utc
from app.integrations import telegram
from app.models import Appointment, Notification, NotificationOutbox, Technician
from app.rag.knowledge import knowledge_index
from app.services import notifications, scheduling


def test_grounded_faq():
    for question, expected in [("What is the inspection charge?", "299"), ("What are your working hours?", "09:00")]:
        answer = knowledge_index.ask(question)
        assert answer["supported"] and expected in answer["answer"] and answer["sources"], answer
    for question in ("How much will the repair cost?", "How much for model XZ991?", "Orbital astrophysics?"):
        assert not knowledge_index.ask(question)["supported"]


def test_hindi_extraction():
    info = extraction.parse_deterministic("वॉशिंग मशीन से पानी गिर रहा है", {"scenario": "inbound_chat"})
    assert info.appliance == "washing_machine" and info.language == "hi"
    assert extraction.extract_slot("3 बजे") == "15:00-16:00"


def test_structured_model_and_failure_modes(monkeypatch):
    monkeypatch.setattr(settings, "ai_mode", "live")
    with patch("langchain_google_genai.ChatGoogleGenerativeAI") as provider:
        invoke = provider.return_value.with_structured_output.return_value.invoke
        invoke.return_value = {"intent": "confirm", "availability": "available"}
        assert extraction.extract_turn("Yes")[0].intent == "confirm"
        assert extraction.extract_turn("Actually, I will not be home.")[0].contradiction
        assert extraction.extract_turn("Come sometime after lunch, maybe.")[0].ambiguous_time
        assert extraction.extract_turn("Do not call me again.")[0].do_not_call
        invoke.return_value = {"intent": "invalid_model_intent"}
        assert extraction.extract_turn("Yes")[1] == "ValidationError"
        for error in [TimeoutError(), RuntimeError("rate limit 429"), ConnectionError()]:
            invoke.side_effect = error
            info, reason = extraction.extract_turn("burning smell")
            assert reason == type(error).__name__ and info.hazard


@pytest.mark.asyncio
async def test_chat_storage_failure(monkeypatch):
    from unittest.mock import MagicMock

    fake = MagicMock()
    fake.__getitem__.return_value.update_one = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(store, "get_mongo_db", lambda: fake)
    with pytest.raises(ApiError) as error:
        await store.upsert_conversation(conversation_id="mock", customer_id="mock")
    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_telegram_link_callback_retry_and_in_app_dedup(monkeypatch):
    factory = get_session_factory()
    async with factory() as db:
        visit = await db.scalar(select(Appointment).where(Appointment.reference == "RF-1012"))
        tech = await db.get(Technician, visit.technician_id)
        token = (await telegram.create_link_token(db, tech.id))["token"]
        await db.commit()
        with monkeypatch.context() as m:
            clock = now_utc() + timedelta(minutes=16)
            m.setattr(telegram, "now_utc", lambda clock=clock: clock)
            assert not (await telegram.link_chat_by_token(db, token, 8123))["ok"]
        assert (await telegram.link_chat_by_token(db, token, 8123))["ok"]
        assert not (await telegram.link_chat_by_token(db, token, 8123))["ok"]
        reply = await telegram.process_update(
            db,
            {
                "callback_query": {
                    "from": {"id": 8123},
                    "message": {"chat": {"type": "private", "id": 8123}},
                    "data": "ack:" + str(visit.id),
                }
            },
        )
        assert reply["ok"]
        assert visit.job_status == "acknowledged"
        result = await scheduling.reschedule_appointment(
            db, visit.id, new_day=visit.slot_start.date() + timedelta(days=5), new_slot="15:00-16:00"
        )
        assert result["status"] == "rescheduled"
        await db.commit()
    monkeypatch.setattr(settings, "telegram_bot_token", "test-only")
    send = AsyncMock(return_value=(False, "telegram_http_429"))
    monkeypatch.setattr(telegram, "send_message", send)
    for attempt in range(1, 6):
        clock = now_utc() + timedelta(minutes=attempt)
        monkeypatch.setattr(notifications, "now_utc", lambda clock=clock: clock)
        assert (await notifications.process_outbox_once(factory))["failed"] == 1
        async with factory() as db:
            row = await db.scalar(
                select(NotificationOutbox).where(NotificationOutbox.event_type == "TECHNICIAN_ASSIGNMENT_CHANGED")
            )
            assert row.attempts == attempt
            assert row.status == ("failed" if attempt == 5 else "pending")
            assert len((await db.scalars(select(Notification).where(Notification.event_id == row.event_id))).all()) == 1
            assert (await db.get(Appointment, visit.id)).status == "confirmed"
    assert send.call_count == 5 and send.call_args.args[0] == 8123
    assert send.call_args.args[2]["inline_keyboard"][0][0]["callback_data"] == "ack:" + str(visit.id)
