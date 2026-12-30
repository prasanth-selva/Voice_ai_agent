"""Chat and voice-assistant endpoints (same workflow for both channels)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends

from app.agents import store
from app.agents.runner import get_runner
from app.api.deps import get_current_customer, get_current_user
from app.core.config import settings
from app.core.errors import not_found
from app.models import Customer, User
from app.schemas.requests import ChatMessageRequest, ChatSessionCreate

router = APIRouter(prefix="/api", tags=["assistant"])


async def _owned_conversation(conversation_id: str, customer: Customer) -> dict[str, Any]:
    doc = await store.get_conversation(conversation_id)
    if doc is None or doc.get("customer_id") != str(customer.id):
        raise not_found("Conversation not found")
    return doc


async def _new_session(customer: Customer, channel: str, initial_message: str | None) -> dict[str, Any]:
    conversation_id = f"{'voice' if channel == 'voice' else 'chat'}-{uuid.uuid4().hex[:16]}"
    await store.upsert_conversation(
        conversation_id=conversation_id,
        customer_id=str(customer.id),
        channel=channel,
        language=customer.preferred_language,
        state={"collected": {}, "stage": "collecting", "expected_field": None},
        scenario="inbound_chat",
        status="active",
    )
    result: dict[str, Any] = {
        "conversation_id": conversation_id,
        "channel": channel,
        "language": customer.preferred_language,
    }
    if channel == "voice":
        result["voice"] = {
            "mode": "browser_speech",
            "note": (
                "Voice uses the same assistant workflow. The browser converts speech to text "
                "(Web Speech API) and can speak replies (speechSynthesis); typed text is always "
                "available as fallback."
            ),
            "livekit_configured": bool(
                settings.livekit_url and settings.livekit_api_key and settings.livekit_api_secret
            ),
        }
    if initial_message:
        reply = await get_runner().chat_message(
            conversation_id=conversation_id,
            customer_id=str(customer.id),
            raw_input=initial_message,
            channel=channel,
        )
        result["reply"] = reply
    return result


@router.post("/chat/sessions", status_code=201)
async def create_chat_session(
    payload: ChatSessionCreate,
    customer: Customer = Depends(get_current_customer),
) -> dict[str, Any]:
    return await _new_session(customer, payload.channel, payload.initial_message)


@router.get("/chat/sessions")
async def list_chat_sessions(
    customer: Customer = Depends(get_current_customer),
) -> dict[str, Any]:
    docs = await store.list_conversations(limit=30, customer_id=str(customer.id))
    return {
        "items": [
            {
                "conversation_id": d.get("conversation_id"),
                "channel": d.get("channel"),
                "scenario": d.get("scenario"),
                "status": d.get("status"),
                "language": d.get("language"),
                "message_count": len(d.get("messages") or []),
                "updated_at": d.get("updated_at"),
                "created_at": d.get("created_at"),
            }
            for d in docs
            if d.get("scenario") == "inbound_chat"
        ]
    }


@router.get("/chat/sessions/{conversation_id}")
async def get_chat_session(
    conversation_id: str,
    customer: Customer = Depends(get_current_customer),
) -> dict[str, Any]:
    doc = await _owned_conversation(conversation_id, customer)
    runs = await store.get_runs(conversation_id)
    return {"conversation": doc, "runs": runs}


@router.post("/chat/sessions/{conversation_id}/messages")
async def send_chat_message(
    conversation_id: str,
    payload: ChatMessageRequest,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    doc = await _owned_conversation(conversation_id, customer)
    result = await get_runner().chat_message(
        conversation_id=conversation_id,
        customer_id=str(customer.id),
        raw_input=payload.message,
        channel=doc.get("channel", "chat"),
    )
    return {"conversation_id": conversation_id, **result}


@router.post("/voice/sessions", status_code=201)
async def create_voice_session(
    payload: ChatSessionCreate,
    customer: Customer = Depends(get_current_customer),
) -> dict[str, Any]:
    return await _new_session(customer, "voice", payload.initial_message)


@router.post("/voice/sessions/{conversation_id}/messages")
async def send_voice_message(
    conversation_id: str,
    payload: ChatMessageRequest,
    customer: Customer = Depends(get_current_customer),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _owned_conversation(conversation_id, customer)
    result = await get_runner().chat_message(
        conversation_id=conversation_id,
        customer_id=str(customer.id),
        raw_input=payload.message,
        channel="voice",
    )
    return {"conversation_id": conversation_id, **result}
