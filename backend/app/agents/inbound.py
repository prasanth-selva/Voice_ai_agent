"""Inbound repair-request chatbot graph (LangGraph) shared by chat and voice.

The assistant collects required details progressively, never asks for
information it already has, validates dates and slots against real backend
availability, shows a review summary and only then creates the repair request,
pending appointment and confirmation-call task.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
from typing import Any, TypedDict

from sqlalchemy import select

from app.agents.extraction import (
    APPLIANCE_CATEGORIES,
    APPLIANCE_LABELS,
    extract_turn,
    hazard_guidance,
)
from app.core.config import settings
from app.core.db import get_session_factory
from app.core.security import new_reference
from app.core.timeutil import (
    SLOT_LABELS,
    local_date_of,
    now_utc,
    slot_bounds,
    slot_label_for,
    today_local,
    tomorrow_local,
)
from app.models import (
    Customer,
    CustomerContactPreference,
    HumanHandoff,
)
from app.rag.knowledge import knowledge_index
from app.services import bookings, outbox, scheduling

# Landmark is optional: it is collected when offered but never blocks a booking.
REQUIRED_FIELDS = (
    "appliance",
    "problem",
    "address",
    "preferred_date",
    "preferred_slot",
)

QUESTIONS_EN = {
    "appliance": "Which appliance needs repair? Washing machine, refrigerator, air conditioner, "
    "television, microwave, water purifier or another appliance.",
    "problem": "Please describe the problem in a few words.",
    "address": "What is the service address? (house or flat number, street, area)",
    "landmark": "Is there a nearby landmark? (for example: near the railway station)",
    "preferred_date": "Which date works for you? Tomorrow or another day (YYYY-MM-DD) is fine.",
    "preferred_slot": "Which time slot works for you? Available slots are 09:00-10:00 to 17:00-18:00.",
}

QUESTIONS_HI = {
    "appliance": "किस अप्लायंस की रिपेयर चाहिए? वॉशिंग मशीन, फ्रिज, एसी, टीवी, माइक्रोवेव, वाटर प्यूरीफायर या अन्य।",
    "problem": "कृपया समस्या के बारे में कुछ शब्दों में बताइए।",
    "address": "सर्विस का पता क्या है? (फ्लैट या मकान नंबर, गली, इलाका)",
    "landmark": "कोई पास का लैंडमार्क बताइए। (जैसे: रेलवे स्टेशन के पास)",
    "preferred_date": "कौन सी तारीख ठीक रहेगी? कल या कोई और दिन (YYYY-MM-DD)।",
    "preferred_slot": "कौन सा समय ठीक रहेगा? स्लॉट 09:00-10:00 से 17:00-18:00 तक हैं।",
}


class InboundState(TypedDict, total=False):
    session_state: dict[str, Any]
    rag_result: dict[str, Any] | None
    scenario: str
    conversation_id: str
    customer_id: str
    channel: str
    raw_input: str
    language: str
    stage: str
    expected_field: str | None
    collected: dict[str, Any]
    extracted: dict[str, Any]
    intent: str
    reply: str
    reply_override: str | None
    suggested_actions: list[dict[str, str]]
    execution_status: str
    available_slots: list[str]
    validation_errors: list[str]
    handoff_reason: str | None
    handoff_id: str | None
    booking: dict[str, Any] | None
    ready_to_book: bool
    early_exit: bool
    model_error: str | None
    ai_mode: str
    events: list[dict[str, Any]]


def _ev(state: InboundState, node: str, summary: str) -> list[dict[str, Any]]:
    events = list(state.get("events") or [])
    events.append({"node": node, "summary": summary, "at": now_utc().isoformat()})
    return events


def _lang(state: InboundState) -> str:
    return "hi" if state.get("language") == "hi" else "en"


def _question(field: str, language: str) -> str:
    table = QUESTIONS_HI if language == "hi" else QUESTIONS_EN
    return table.get(field, "Could you share a bit more detail?")


def _summary(collected: dict[str, Any], language: str) -> str:
    appliance = APPLIANCE_LABELS.get(collected.get("appliance", "other"), "Appliance")
    lines = [
        f"Appliance: {appliance}",
        f"Problem: {collected.get('problem')}",
        f"Address: {collected.get('address')}",
        f"Landmark: {collected.get('landmark')}",
        f"Preferred date: {collected.get('preferred_date')}",
        f"Preferred slot: {collected.get('preferred_slot')}",
    ]
    if language == "hi":
        header = "कृपया विवरण जांचें:"
        footer = "सब सही है? फॉर्म भेजने के लिए YES लिखें, या बदलाव बताएं।"
    else:
        header = "Please review your request:"
        footer = "Reply YES to submit, or tell me what to change."
    return header + "\n" + "\n".join(lines) + "\n" + footer


async def load_session(state: InboundState) -> dict[str, Any]:
    factory = get_session_factory()
    customer_id = state.get("customer_id")
    stored = state.get("session_state") or {}
    async with factory() as session:
        customer = await session.get(Customer, uuid.UUID(customer_id)) if customer_id else None
        prefs = None
        if customer is not None:
            prefs = (
                await session.execute(
                    select(CustomerContactPreference).where(
                        CustomerContactPreference.customer_id == customer.id
                    )
                )
            ).scalar_one_or_none()
    collected = dict(stored.get("collected") or state.get("collected") or {})
    if customer is not None:
        if not collected.get("address") and customer.default_address:
            collected["address"] = customer.default_address
        if not collected.get("landmark") and customer.landmark:
            collected["landmark"] = customer.landmark
    language = stored.get("language") or (
        prefs.preferred_language if prefs else None
    ) or (customer.preferred_language if customer else "en") or "en"
    return {
        "collected": collected,
        "stage": stored.get("stage", state.get("stage", "collecting")),
        "expected_field": stored.get("expected_field"),
        "language": language if language in ("en", "hi", "mixed") else "en",
        "ai_mode": settings.ai_mode,
        "intent": "",
        "extracted": {},
        "validation_errors": [],
        "available_slots": [],
        "rag_result": None,
        "reply_override": None,
        "reply": "",
        "suggested_actions": [],
        "booking": None,
        "handoff_reason": None,
        "handoff_id": None,
        "ready_to_book": False,
        "early_exit": False,
        "model_error": None,
        "events": _ev(state, "load_session", f"stage={stored.get('stage', 'collecting')}"),
    }


async def extract_details(state: InboundState) -> dict[str, Any]:
    stage = state.get("stage", "collecting")
    context = {
        "scenario": "inbound_chat",
        "stage": stage,
        "expected_field": state.get("expected_field"),
        "language": state.get("language", "en"),
    }
    info, error = await asyncio.to_thread(extract_turn, state.get("raw_input", ""), context)
    language = info.language if info.language else state.get("language", "en")
    collected = dict(state.get("collected") or {})
    extracted = info.model_dump()

    if info.do_not_call:
        async with get_session_factory()() as session:
            customer_id = uuid.UUID(state["customer_id"])
            prefs = await bookings.get_or_create_preferences(session, customer_id)
            prefs.do_not_call = True
            prefs.consent_confirmation_contact = False
            await bookings.suppress_pending_calls(session, customer_id)
            await session.commit()
        return {"intent": "opt_out", "extracted": extracted, "model_error": error,
                "execution_status": "opted_out",
                "reply_override": "Confirmation calls are disabled. Your bookings are unchanged.",
                "events": _ev(state, "extract_details", "recorded contact opt-out")}
    if info.intent == "faq":
        pass
    elif info.intent == "report_issue" or stage == "collecting":
        for key in ("appliance", "brand", "problem", "address", "landmark", "preferred_date"):
            value = getattr(info, key)
            if value:
                collected[key] = value
        if info.preferred_slot:
            collected["preferred_slot"] = info.preferred_slot
        if info.ambiguous_time and not info.preferred_slot:
            collected["preferred_slot"] = None
            collected["ambiguous_time"] = True
    elif stage == "review":
        for key in ("appliance", "brand", "problem", "address", "landmark", "preferred_date"):
            value = getattr(info, key)
            if value and key not in ("problem",):
                collected[key] = value
            elif value and key == "problem" and info.intent == "report_issue":
                collected[key] = value
        if info.preferred_slot:
            collected["preferred_slot"] = info.preferred_slot
            collected.pop("ambiguous_time", None)

    summary = (
        f"intent={info.intent} hazard={info.hazard} appliance={info.appliance} "
        f"slot={info.preferred_slot} date={info.preferred_date} lang={language}"
    )
    return {
        "extracted": extracted,
        "intent": info.intent,
        "language": language,
        "collected": collected,
        "model_error": error,
        "events": _ev(state, "extract_details", summary + (f" model_error={error}" if error else "")),
    }


def route_after_extract(state: InboundState) -> str:
    extracted = state.get("extracted") or {}
    if state.get("intent") == "opt_out":
        return "final_response"
    if extracted.get("hazard"):
        return "inbound_handoff"
    if state.get("intent") == "faq" or extracted.get("pricing_question"):
        return "inbound_rag"
    return "validate_collected"


async def inbound_rag(state: InboundState) -> dict[str, Any]:
    result = await asyncio.to_thread(knowledge_index.ask, state.get("raw_input", ""))
    out: dict[str, Any] = {
        "reply_override": result["answer"],
        "execution_status": "answered" if result["supported"] else "escalated",
        "rag_result": result,
        "early_exit": True,
        "events": _ev(state, "inbound_rag", f"supported={result['supported']} sources={result['sources']}"),
    }
    if result["supported"]:
        # stay in the current booking stage and prompt the next question
        stage = state.get("stage", "collecting")
        collected = state.get("collected") or {}
        if stage == "review":
            out["reply_override"] = result["answer"] + "\n\n" + _summary(collected, _lang(state))
        else:
            missing = next((f for f in REQUIRED_FIELDS if not collected.get(f)), None)
            if missing:
                out["reply_override"] = result["answer"] + "\n\n" + _question(missing, _lang(state))
                out["expected_field"] = missing
    else:
        out["reply_override"] = result["answer"] + " I am routing this to a human coordinator."
        out["handoff_reason"] = "Unsupported question: no verified answer in the knowledge base"
    return out


def route_after_rag(state: InboundState) -> str:
    if state.get("execution_status") == "escalated":
        return "inbound_handoff"
    return "final_response"


async def validate_collected(state: InboundState) -> dict[str, Any]:
    collected = dict(state.get("collected") or {})
    extracted = state.get("extracted") or {}
    stage = state.get("stage", "collecting")
    language = _lang(state)
    errors: list[str] = []
    out: dict[str, Any] = {}

    # Normalise appliance text to a supported category
    if collected.get("appliance") and collected["appliance"] not in APPLIANCE_CATEGORIES:
        collected["appliance"] = "other"

    # Validate date
    preferred_date = collected.get("preferred_date")
    if preferred_date:
        try:
            d = date.fromisoformat(str(preferred_date))
            if d < today_local():
                errors.append("date_in_past")
                collected.pop("preferred_date", None)
                out["reply_override"] = (
                    "That date is in the past. Which upcoming date should I book?"
                    if language == "en"
                    else "यह तारीख बीत चुकी है। कौन सी आने वाली तारीख चुनें?"
                )
        except ValueError:
            errors.append("invalid_date")
            collected.pop("preferred_date", None)

    preferred_date = collected.get("preferred_date")
    # Validate slot against real availability
    slot = collected.get("preferred_slot")
    available_slots: list[str] = []
    if slot and not errors:
        if slot not in SLOT_LABELS:
            errors.append("invalid_slot")
            collected.pop("preferred_slot", None)
            out["reply_override"] = (
                "That is not a valid slot. Slots run from 09:00-10:00 to 17:00-18:00."
            )
        else:
            day = date.fromisoformat(preferred_date) if preferred_date else tomorrow_local()
            if not preferred_date:
                collected["preferred_date"] = day.isoformat()
            start, _ = slot_bounds(day, slot)
            if day == today_local() and start <= now_utc():
                errors.append("slot_in_past")
                collected.pop("preferred_slot", None)
                out["reply_override"] = "That slot has already started today. Please choose a later slot."
            else:
                async with get_session_factory()() as session:
                    # check that the slot start is still inside working hours and has a free technician
                    candidates = await scheduling.eligible_technicians(
                        session,
                        appliance=collected.get("appliance", "other"),
                        day=day,
                        slot_label=slot,
                        address=collected.get("address", ""),
                    )
                    if not candidates:
                        available_slots = await scheduling.alternative_slots(
                            session, day=day, appliance=collected.get("appliance", "other"),
                            address=collected.get("address", ""),
                        )
                if not candidates:
                    errors.append("slot_full")
                    collected.pop("preferred_slot", None)
                    slots_text = ", ".join(available_slots) if available_slots else "no free slots that day"
                    collected["preferred_date"] = day.isoformat()
                    out["reply_override"] = (
                        f"The {day.isoformat()} {slot} slot is already full. "
                        f"Available alternatives: {slots_text}. Which slot should I book?"
                    )
                    out["available_slots"] = available_slots
                    out["suggested_actions"] = [
                        {"key": alt, "label": f"Choose {alt}"} for alt in available_slots
                    ]
                    out["expected_field"] = "preferred_slot"
                    out["events"] = _ev(
                        state, "validate_collected", f"slot full: {slot} on {day.isoformat()}; offered alternatives"
                    )
                    out.update({"collected": collected, "validation_errors": errors})
                    return out

    if stage == "review":
        if state.get("intent") == "confirm" or extracted.get("notes") == "review_confirmed":
            if errors:
                out["events"] = _ev(state, "validate_collected", f"review submit blocked: {errors}")
                out.update({"collected": collected, "validation_errors": errors})
                return out
            missing = next((f for f in REQUIRED_FIELDS if not collected.get(f)), None)
            if missing:
                stage = "collecting"
                out["stage"] = stage
                out["expected_field"] = missing
                out["reply_override"] = _question(missing, language)
                out["events"] = _ev(state, "validate_collected", f"missing field at review: {missing}")
                out.update({"collected": collected, "validation_errors": errors})
                return out
            out.update(
                {
                    "collected": collected,
                    "stage": "review",
                    "ready_to_book": True,
                    "validation_errors": errors,
                    "events": _ev(state, "validate_collected", "review confirmed; ready to create booking"),
                }
            )
            return out

        # review stage without confirmation: show updated summary or ask
        out.update(
            {
                "collected": collected,
                "stage": "review",
                "reply_override": _summary(collected, language),
                "execution_status": "awaiting_review",
                "events": _ev(state, "validate_collected", "review summary refreshed"),
            }
        )
        return out

    # collecting stage
    if out.get("reply_override"):
        out.setdefault("execution_status", "collecting")
        out.setdefault("expected_field", state.get("expected_field"))
        out["events"] = out.get("events") or _ev(state, "validate_collected", f"validation errors: {errors}")
        out.update({"collected": collected, "validation_errors": errors})
        return out

    missing = next((f for f in REQUIRED_FIELDS if not collected.get(f)), None)
    if missing:
        out.update(
            {
                "collected": collected,
                "validation_errors": errors,
                "stage": "collecting",
                "expected_field": missing,
                "reply_override": _question(missing, language),
                "execution_status": "collecting",
                "available_slots": available_slots,
                "events": _ev(state, "validate_collected", f"next question: {missing}"),
            }
        )
        return out

    out.update(
        {
            "collected": collected,
            "validation_errors": errors,
            "stage": "review",
            "expected_field": None,
            "reply_override": _summary(collected, language),
            "execution_status": "awaiting_review",
            "events": _ev(state, "validate_collected", "all details collected; review shown"),
        }
    )
    return out


def route_after_validate_collected(state: InboundState) -> str:
    if state.get("ready_to_book"):
        return "create_booking"
    return "final_response"


async def create_booking(state: InboundState) -> dict[str, Any]:
    collected = state.get("collected") or {}
    factory = get_session_factory()
    language = _lang(state)
    async with factory() as session:
        customer = await session.get(Customer, uuid.UUID(state["customer_id"]))
        if customer is None:
            return {
                "reply_override": "I could not find your customer profile. Please sign in again.",
                "execution_status": "failed",
                "events": _ev(state, "create_booking", "customer not found"),
            }
        day = date.fromisoformat(collected["preferred_date"])
        slot = collected["preferred_slot"]
        result = await bookings.create_repair_request(
            session, customer=customer, actor_user_id=str(customer.user_id),
            appliance_category=collected["appliance"], brand=collected.get("brand"),
            problem_description=collected["problem"], address=collected["address"],
            landmark=collected.get("landmark"), preferred_date=day, preferred_slot=slot,
            language=language, channel=state.get("channel", "chat"),
        )
        if not result["ok"]:
            alternatives = result.get("alternatives", [])
            return {
                "collected": {k: v for k, v in collected.items() if k != "preferred_slot"},
                "stage": "collecting", "expected_field": "preferred_slot",
                "available_slots": alternatives, "reply_override": result["message"],
                "execution_status": "collecting",
                "events": _ev(state, "create_booking", result["code"]),
            }
        appt, rr, attempt = result["appointment"], result["repair_request"], result["call_attempt"]
        mode, provider = attempt.mode, attempt.provider
        await session.commit()

        booking = {
            "appointment_id": str(appt.id),
            "reference": appt.reference,
            "repair_request_id": str(rr.id),
            "call_attempt_id": str(attempt.id),
            "conversation_id": attempt.conversation_id,
            "date": day.isoformat(),
            "slot": slot,
            "mode": mode,
            "provider": provider,
        }

    if language == "hi":
        reply = (
            f"आपका अनुरोध दर्ज हो गया है। बुकिंग संदर्भ: {booking['reference']}. "
            f"विज़िट {booking['date']} को {booking['slot']} के लिए पुष्टि का इंतज़ार कर रही है। "
            "पुष्टि कॉल ऐप में तैयार है।"
        )
    else:
        reply = (
            f"Your repair request is submitted. Booking reference: {booking['reference']}. "
            f"The visit for {booking['date']} at {booking['slot']} is pending confirmation. "
            "A confirmation call is ready in the app: open Bookings and answer the call to "
            "confirm, cancel or reschedule."
        )
    if attempt.status == "suppressed":
        reply = f"{appt.reference} saved. Calls are disabled. Confirm your visit in Bookings."
    return {
        "booking": booking,
        "stage": "submitted",
        "expected_field": None,
        "reply_override": reply,
        "execution_status": "submitted",
        "suggested_actions": [{"key": "open_booking", "label": f"Open {booking['reference']}"}],
        "events": _ev(state, "create_booking", f"created {booking['reference']} + confirmation call task"),
    }


async def inbound_handoff(state: InboundState) -> dict[str, Any]:
    factory = get_session_factory()
    extracted = state.get("extracted") or {}
    hazard = extracted.get("hazard")
    severity = "urgent" if hazard else "normal"
    reason = state.get("handoff_reason") or f"Urgent safety hazard reported: {hazard}"
    ref = new_reference("HD")
    async with factory() as session:
        handoff = HumanHandoff(
            reference=ref,
            customer_id=uuid.UUID(state["customer_id"]) if state.get("customer_id") else None,
            conversation_id=state.get("conversation_id"),
            reason=reason[:240],
            severity=severity,
            status="open",
            context={
                "intent": state.get("intent"),
                "extracted": extracted,
                "channel": state.get("channel", "chat"),
            },
        )
        session.add(handoff)
        await session.flush()
        outbox.enqueue_event(
            session,
            outbox.HUMAN_HANDOFF_REQUIRED,
            {
                "recipient_role": "admin",
                "title": f"{'URGENT ' if severity == 'urgent' else ''}Human handoff {ref}",
                "body": f"Reason: {reason}. Channel: {state.get('channel', 'chat')}.",
                "data": {
                    "handoff_id": str(handoff.id),
                    "reference": ref,
                    "severity": severity,
                    "conversation_id": state.get("conversation_id"),
                },
            },
        )
        await session.commit()
    if hazard:
        reply = hazard_guidance(hazard) + f" I am routing your case to a human coordinator now. Reference {ref}."
    else:
        reply = (
            "I do not have a verified answer for that, so I have created a human escalation "
            f"(reference {ref}). A coordinator will review it."
        )
    return {
        "handoff_id": ref,
        "handoff_reason": reason,
        "reply_override": reply,
        "execution_status": "escalated",
        "suggested_actions": [],
        "events": _ev(state, "inbound_handoff", f"created {ref} severity={severity} reason={reason}"),
    }


async def inbound_final_response(state: InboundState) -> dict[str, Any]:
    reply = state.get("reply_override") or "How can I help with your appliance? Tell me the appliance and the problem."
    events = list(state.get("events") or [])
    events.append(
        {
            "node": "final_response",
            "summary": f"status={state.get('execution_status')} reply_chars={len(reply)}",
            "at": now_utc().isoformat(),
        }
    )
    return {
        "reply": reply,
        "events": events,
        "execution_status": state.get("execution_status") or "collecting",
    }


def build_inbound_graph(checkpointer: Any = None):
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(InboundState)
    builder.add_node("load_session", load_session)
    builder.add_node("extract_details", extract_details)
    builder.add_node("inbound_rag", inbound_rag)
    builder.add_node("validate_collected", validate_collected)
    builder.add_node("create_booking", create_booking)
    builder.add_node("inbound_handoff", inbound_handoff)
    builder.add_node("final_response", inbound_final_response)

    builder.add_edge(START, "load_session")
    builder.add_edge("load_session", "extract_details")
    builder.add_conditional_edges(
        "extract_details",
        route_after_extract,
        {
            "inbound_handoff": "inbound_handoff",
            "inbound_rag": "inbound_rag",
            "final_response": "final_response",
            "validate_collected": "validate_collected",
        },
    )
    builder.add_conditional_edges(
        "inbound_rag",
        route_after_rag,
        {"inbound_handoff": "inbound_handoff", "final_response": "final_response"},
    )
    builder.add_conditional_edges(
        "validate_collected",
        route_after_validate_collected,
        {"create_booking": "create_booking", "final_response": "final_response"},
    )
    builder.add_edge("create_booking", "final_response")
    builder.add_edge("inbound_handoff", "final_response")
    builder.add_edge("final_response", END)
    return builder.compile(checkpointer=checkpointer)


def mermaid_inbound() -> str:
    return """flowchart TD
    START([START]) --> LS[load_session]
    LS --> EX[extract_details]
    EX -->|hazard| HH[inbound_handoff]
    EX -->|FAQ / pricing| RAG[inbound_rag]
    EX -->|booking details| VC[validate_collected]
    RAG -->|supported| FR[final_response]
    RAG -->|unsupported| HH
    VC -->|review confirmed and slot free| CB[create_booking]
    VC -->|question / review summary| FR
    CB --> FR
    HH --> FR
    FR --> END([END])
"""


def _unused_slot_label() -> str:  # pragma: no cover
    return slot_label_for(now_utc())


def _unused_local_date() -> date:  # pragma: no cover
    return local_date_of(now_utc())
