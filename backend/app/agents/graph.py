"""LangGraph confirmation workflow with typed state and conditional edges.

Nodes: load_context -> calling_agent / parse_response -> validate_intent ->
detail_agent -> validate_details -> decision_agent -> scheduling_transaction ->
waitlist_processing -> human_handoff / notification_event -> final_response.

State-changing work always goes through validated service functions that own
the transaction. The LLM never executes database queries or assigns
technicians; in live mode it only helps interpret language.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, timedelta
from typing import Any, TypedDict

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.agents.extraction import (
    APPLIANCE_LABELS,
    DetailOutput,
    ExtractedInfo,
    extract_turn,
    hazard_guidance,
)
from app.core.config import settings
from app.core.db import get_session_factory
from app.core.security import new_reference
from app.core.timeutil import (
    local_date_of,
    now_utc,
    slot_label_for,
    tomorrow_local,
)
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    CallAttempt,
    Customer,
    CustomerContactPreference,
    HumanHandoff,
    RepairRequest,
    Technician,
)
from app.rag.knowledge import knowledge_index
from app.services import bookings, outbox, scheduling, waitlist

logger = logging.getLogger("repairflow.agent")


class ConfirmationState(TypedDict, total=False):
    # identity
    scenario: str
    conversation_id: str
    customer_id: str
    appointment_id: str
    call_attempt_id: str | None
    calling_mode: str
    attempt_number: int
    input_type: str
    raw_input: str
    is_first_turn: bool
    # context
    appointment: dict[str, Any]
    language: str
    preferred_language: str
    # workflow
    intent: str
    last_intent: str | None
    extracted: dict[str, Any]
    validated: dict[str, Any]
    collected: dict[str, Any]
    needs_clarification: bool
    verification_only: bool
    requires_human: bool
    scheduling_result: dict[str, Any] | None
    validation_errors: list[str]
    clarification_count: int
    clarification_question: str | None
    pending_field: str | None
    available_slots: list[str]
    priority: str
    rag_result: dict[str, Any] | None
    decision: dict[str, Any] | None
    decision_reason: str | None
    handoff_reason: str | None
    handoff_severity: str | None
    handoff_id: str | None
    waitlist_offer: dict[str, Any] | None
    execution_status: str
    executed_actions: list[str]
    reply: str
    reply_override: str | None
    suggested_actions: list[dict[str, str]]
    early_exit: bool
    model_error: str | None
    ai_mode: str
    events: list[dict[str, Any]]


def _ev(state: ConfirmationState, node: str, summary: str) -> list[dict[str, Any]]:
    events = list(state.get("events") or [])
    events.append({"node": node, "summary": summary, "at": now_utc().isoformat()})
    return events


def _menu_actions(language: str = "en") -> list[dict[str, str]]:
    if language == "hi":
        return [
            {"key": "1", "label": "पुष्टि करें (Confirm)"},
            {"key": "2", "label": "रद्द करें (Cancel)"},
            {"key": "3", "label": "समय बदलें (Reschedule)"},
        ]
    return [
        {"key": "1", "label": "Confirm"},
        {"key": "2", "label": "Cancel"},
        {"key": "3", "label": "Reschedule"},
    ]


def _slot_actions(slots: list[str]) -> list[dict[str, str]]:
    return [{"key": slot, "label": f"Move to {slot}"} for slot in slots]


def _date_word(iso_day: str) -> str:
    if iso_day == tomorrow_local().isoformat():
        return "tomorrow"
    return iso_day


def greeting_for(appointment: dict[str, Any], language: str = "en") -> str:
    day = _date_word(appointment.get("date", ""))
    slot = appointment.get("slot_label", "")
    ref = appointment.get("reference", "")
    appliance = appointment.get("appliance_label", "appliance")
    if language == "hi":
        return (
            f"नमस्ते, मैं RepairFlow AI बोल रहा हूँ। आपकी {day} को {slot} बजे की "
            f"{appliance} रिपेयर विज़िट ({ref}) के बारे में कॉल कर रहा हूँ। "
            "पुष्टि के लिए 1 दबाएँ, रद्द करने के लिए 2 दबाएँ, या समय बदलने के लिए 3 दबाएँ।"
        )
    if day == "tomorrow":
        return (
            "Hello, this is your appliance repair service. Press 1 to confirm tomorrow's visit, "
            "2 to cancel, or 3 to reschedule."
        )
    return (
        f"Hello, this is RepairFlow AI calling about your {appliance} repair visit "
        f"scheduled for {day} at {slot} ({ref}). "
        "Press 1 to confirm, press 2 to cancel, or press 3 to reschedule."
    )


async def build_appointment_snapshot(session, appointment_id) -> dict[str, Any]:
    appt = await session.get(Appointment, appointment_id)
    if appt is None:
        return {}
    rr = await session.get(RepairRequest, appt.repair_request_id)
    customer = await session.get(Customer, appt.customer_id)
    prefs = (
        await session.execute(
            select(CustomerContactPreference).where(
                CustomerContactPreference.customer_id == appt.customer_id
            )
        )
    ).scalar_one_or_none()
    tech = await session.get(Technician, appt.technician_id) if appt.technician_id else None
    day = local_date_of(appt.slot_start)
    return {
        "appointment_id": str(appt.id),
        "customer_id": str(appt.customer_id),
        "reference": appt.reference,
        "status": appt.status,
        "job_status": appt.job_status,
        "availability_status": appt.availability_status,
        "appliance": rr.appliance_category if rr else "other",
        "appliance_label": APPLIANCE_LABELS.get(rr.appliance_category, "Appliance") if rr else "Appliance",
        "brand": rr.brand if rr else None,
        "problem": rr.problem_description if rr else "",
        "address": rr.address if rr else "",
        "landmark": rr.landmark if rr else None,
        "date": day.isoformat(),
        "slot_label": slot_label_for(appt.slot_start),
        "slot_start": appt.slot_start.isoformat(),
        "technician_id": str(appt.technician_id) if appt.technician_id else None,
        "technician_name": tech.display_name if tech else None,
        "customer_name": customer.user.full_name if customer and customer.user else "",
        "customer_user_id": str(customer.user_id) if customer else None,
        "preferred_language": (prefs.preferred_language if prefs else None)
        or (customer.preferred_language if customer else "en"),
        "do_not_call": bool(prefs.do_not_call) if prefs else False,
        "consent_confirmation_contact": bool(prefs.consent_confirmation_contact) if prefs else True,
    }


# ── nodes ──────────────────────────────────────────────────────────────────────


async def load_context(state: ConfirmationState) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        snapshot = await build_appointment_snapshot(session, uuid.UUID(state["appointment_id"]))

    return {
        "appointment": snapshot,
        "preferred_language": snapshot.get("preferred_language", "en"),
        "language": snapshot.get("preferred_language", "en") if not state.get("language") else state["language"],
        "ai_mode": settings.ai_mode,
        "validation_errors": [],
        "extracted": {},
        "intent": "",
        "decision": None,
        "decision_reason": None,
        "handoff_reason": None,
        "handoff_severity": None,
        "handoff_id": None,
        "waitlist_offer": None,
        "rag_result": None,
        "reply_override": None,
        "reply": "",
        "suggested_actions": [],
        "priority": "normal",
        "early_exit": False,
        "model_error": None,
        "available_slots": [],
        "needs_clarification": False,
        "verification_only": False,
        "requires_human": False,
        "clarification_question": None,
        "scheduling_result": None,
        "execution_status": "",
        "is_first_turn": bool(state.get("is_first_turn")),
        "events": _ev(
            state,
            "load_context",
            f"Loaded {snapshot.get('reference')} status={snapshot.get('status')} "
            f"slot={snapshot.get('date')} {snapshot.get('slot_label')}",
        ),
    }


async def calling_agent(state: ConfirmationState) -> dict[str, Any]:
    appt = state.get("appointment", {})
    language = state.get("language", "en")
    text = greeting_for(appt, language)
    return {
        "reply_override": text,
        "execution_status": "call_started",
        "suggested_actions": _menu_actions(language),
        "decision_reason": "Calling Agent presented the deterministic keypad menu",
        "events": _ev(state, "calling_agent", f"Greeting delivered in {language}"),
    }


async def parse_response(state: ConfirmationState) -> dict[str, Any]:
    appt = state.get("appointment", {})
    context = {
        "scenario": state.get("scenario", "confirmation"),
        "input_type": state.get("input_type", "text"),
        "last_intent": state.get("last_intent"),
        "expected_field": state.get("pending_field"),
        "appointment": {
            "reference": appt.get("reference"),
            "slot": appt.get("slot_label"),
            "date": appt.get("date"),
            "appliance": appt.get("appliance"),
        },
    }
    if appt.get("do_not_call"):
        info = ExtractedInfo(intent="opt_out", do_not_call=True, language=state.get("language", "en"))
        error = None
    else:
        info, error = await asyncio.to_thread(extract_turn, state.get("raw_input", ""), context)
    priority = "urgent" if (info.urgency == "urgent" or info.hazard) else "normal"
    summary = f"intent={info.intent} hazard={info.hazard} availability={info.availability} " \
              f"contradiction={info.contradiction} ambiguous={info.ambiguous_time}"
    return {
        "extracted": info.model_dump(),
        "intent": info.intent,
        "last_intent": info.intent,
        "language": info.language if info.language else state.get("language", "en"),
        "priority": priority,
        "model_error": error,
        "events": _ev(state, "parse_response", summary + (f" model_error={error}" if error else "")),
    }


def route_after_parse(state: ConfirmationState) -> str:
    extracted = state.get("extracted") or {}
    if extracted.get("hazard") or state.get("priority") == "urgent":
        return "urgency_detection"
    if state.get("intent") == "faq":
        return "rag_retrieval"
    return "validate_intent"


async def urgency_detection(state: ConfirmationState) -> dict[str, Any]:
    extracted = state.get("extracted") or {}
    hazard = extracted.get("hazard")
    guidance = hazard_guidance(hazard)
    return {
        "priority": "urgent",
        "handoff_reason": f"Urgent safety hazard reported: {hazard or 'safety risk'}",
        "handoff_severity": "urgent",
        "reply_override": guidance + " I am routing your case to a human coordinator now.",
        "events": _ev(state, "urgency_detection", f"hazard={hazard} -> urgent human escalation"),
    }


async def validate_intent(state: ConfirmationState) -> dict[str, Any]:
    appt = state.get("appointment", {})
    intent = state.get("intent", "unclear")
    extracted = state.get("extracted") or {}
    errors: list[str] = []
    early_exit = False
    reply_override = None

    if intent == "opt_out":
        return {
            "events": _ev(state, "validate_intent", "opt-out request validated (no appointment change)"),
        }
    if intent == "invalid":
        errors.append("invalid_keypad_input")
        return {
            "validation_errors": errors,
            "events": _ev(state, "validate_intent", "invalid keypad input"),
        }
    if intent == "unclear":
        errors.append("unclear_response")
        return {
            "validation_errors": errors,
            "events": _ev(state, "validate_intent", "response unclear"),
        }
    if intent in ("no_answer",):
        return {"events": _ev(state, "validate_intent", "no answer recorded")}

    if appt.get("status") == "cancelled":
        early_exit = True
        reply_override = (
            f"This appointment ({appt.get('reference')}) is already cancelled. "
            "No changes were made."
        )
    elif appt.get("status") == "completed":
        early_exit = True
        reply_override = (
            f"This appointment ({appt.get('reference')}) is already completed. "
            "No changes were made."
        )
    elif intent == "confirm" and extracted.get("availability") == "not_available":
        errors.append("contradictory_availability")
    elif intent == "reschedule" and extracted.get("ambiguous_time") and not extracted.get("preferred_slot"):
        errors.append("ambiguous_time")
    elif state.get("pending_field") == "availability" and intent == "confirm" and extracted.get(
        "availability"
    ) in ("available", "not_available", "unclear", "unknown"):
        if extracted.get("availability") == "not_available":
            errors.append("contradictory_availability")

    return {
        "validation_errors": errors,
        "early_exit": early_exit,
        "reply_override": reply_override,
        "execution_status": "completed" if early_exit else state.get("execution_status", ""),
        "decision": {"action": "none", "reason": "appointment already closed"} if early_exit else None,
        "events": _ev(state, "validate_intent", f"intent={intent} errors={errors or 'none'}"),
    }


def route_after_validate_intent(state: ConfirmationState) -> str:
    if state.get("early_exit"):
        return "final_response"
    intent = state.get("intent")
    if intent in ("invalid", "unclear"):
        return "clarify_or_handoff"
    return "detail_agent"


async def detail_agent(state: ConfirmationState) -> dict[str, Any]:
    appt = dict(state.get("appointment") or {})
    extracted = state.get("extracted") or {}
    intent = state.get("intent", "unclear")
    language = state.get("language", "en")
    pending_field = state.get("pending_field")

    collected = dict(state.get("collected") or {})
    for key in ("address", "landmark", "problem", "brand"):
        if extracted.get(key):
            collected[key] = extracted[key]
    if extracted.get("preferred_slot"):
        collected["preferred_slot"] = extracted["preferred_slot"]
    if extracted.get("preferred_date"):
        collected["preferred_date"] = extracted["preferred_date"]
    if extracted.get("notes"):
        collected["notes"] = extracted["notes"]

    needs_clarification = False
    verification_only = False
    question = None
    next_pending = pending_field
    available_slots: list[str] = []
    requires_human = False

    day = date.fromisoformat(collected.get("preferred_date") or appt.get("date") or tomorrow_local().isoformat())
    appliance = appt.get("appliance", "other")
    address_text = collected.get("address") or appt.get("address", "")

    if intent == "confirm":
        if extracted.get("availability") == "not_available" or extracted.get("contradiction"):
            needs_clarification = True
            next_pending = "availability"
            if language == "hi":
                question = (
                    "आपने पुष्टि दबाई, लेकिन कहा कि आप घर पर नहीं होंगे। "
                    "क्या विज़िट रद्द करूँ या समय बदलूँ?"
                )
            else:
                question = (
                    "You chose confirm, but you said you will not be home. "
                    "Should I cancel the visit, or reschedule it to another time? "
                    "Say cancel, or give me a new time slot."
                )
        elif extracted.get("ambiguous_time") and not extracted.get("preferred_slot"):
            needs_clarification = True
            next_pending = "preferred_slot"
        if needs_clarification and next_pending == "preferred_slot":
            async with get_session_factory()() as session:
                available_slots = await scheduling.alternative_slots(
                    session,
                    day=day,
                    appliance=appliance,
                    address=address_text,
                    exclude_appointment_id=uuid.UUID(state["appointment_id"]),
                )
            slots_text = ", ".join(available_slots) if available_slots else "no free slots on that day"
            question = (
                f"What exact time works for you? Available slots on {day.isoformat()}: {slots_text}. "
                "Please reply with one slot, for example 10:00-11:00."
            )
        elif extracted.get("availability") != "available":
            # Detail verification: a keypad press 1 is not enough evidence that
            # the customer will be home. Ask one explicit verification question.
            needs_clarification = True
            verification_only = True
            next_pending = "availability"
            day_text = _date_word(appt.get("date", ""))
            if language == "hi":
                question = (
                    f"बस पुष्टि के लिए: क्या आप {day_text} {appt.get('slot_label')} की विज़िट के समय "
                    "घर पर रहेंगे? पुष्टि के लिए YES लिखें या फिर 1 दबाएँ।"
                )
            else:
                question = (
                    f"Just to verify: will you be home during the {day_text} "
                    f"{appt.get('slot_label')} visit? Reply YES or press 1 again to confirm. "
                    "Or tell me if you want to reschedule or cancel."
                )
        elif state.get("pending_field") == "availability":
            if extracted.get("availability") == "available":
                # customer resolved the contradiction: they will be home
                needs_clarification = False
                next_pending = None
            else:
                needs_clarification = True
                next_pending = "availability"
                question = (
                    "I need one clear answer: will you be home during the appointment, "
                    "or should I cancel or reschedule it?"
                )
        elif collected.get("preferred_slot") and not extracted.get("contradiction"):
            # customer chose a new slot after an availability contradiction -> reschedule
            if intent == "confirm" and state.get("pending_field") == "availability":
                needs_clarification = False
                next_pending = None

    elif intent == "reschedule":
        slot = extracted.get("preferred_slot") or collected.get("preferred_slot")
        if extracted.get("ambiguous_time") and not extracted.get("preferred_slot"):
            needs_clarification = True
            next_pending = "preferred_slot"
            async with get_session_factory()() as session:
                available_slots = await scheduling.alternative_slots(
                    session,
                    day=day,
                    appliance=appliance,
                    address=address_text,
                    exclude_appointment_id=uuid.UUID(state["appointment_id"]),
                )
            slots_text = ", ".join(available_slots) if available_slots else "no free slots on that day"
            question = (
                f"Which exact time should I move your visit to on {day.isoformat()}? "
                f"Available slots: {slots_text}."
            )
        elif slot and not extracted.get("preferred_date"):
            # keep the appointment's current day unless the customer named another day
            pass
        elif not slot:
            needs_clarification = True
            next_pending = "preferred_slot"
            async with get_session_factory()() as session:
                available_slots = await scheduling.alternative_slots(
                    session,
                    day=day,
                    appliance=appliance,
                    address=address_text,
                    exclude_appointment_id=uuid.UUID(state["appointment_id"]),
                )
            slots_text = ", ".join(available_slots) if available_slots else "no free slots on that day"
            question = f"Which slot works for you on {day.isoformat()}? Available: {slots_text}."

    return {
        "collected": collected,
        "clarification_question": question,
        "pending_field": next_pending,
        "available_slots": available_slots,
        "needs_clarification": needs_clarification,
        "verification_only": verification_only,
        "requires_human": requires_human,
        "events": _ev(
            state,
            "detail_agent",
            f"collected={sorted(k for k, v in collected.items() if v)} "
            f"needs_clarification={needs_clarification}",
        ),
    }


async def validate_details(state: ConfirmationState) -> dict[str, Any]:
    appt = state.get("appointment", {})
    extracted = state.get("extracted") or {}
    collected = state.get("collected") or {}
    intent = state.get("intent", "unclear")
    language = state.get("language", "en")
    needs_clarification = bool(state.get("needs_clarification"))
    errors = list(state.get("validation_errors") or [])
    requires_human = bool(state.get("requires_human"))

    preferred_slot = collected.get("preferred_slot") or extracted.get("preferred_slot")
    preferred_date = collected.get("preferred_date") or extracted.get("preferred_date")

    if intent == "confirm":
        availability_confirmed = (
            extracted.get("availability") == "available"
            and not extracted.get("contradiction")
            and not extracted.get("ambiguous_time")
            and not needs_clarification
        )
        if state.get("pending_field") == "availability" and collected.get("preferred_slot"):
            intent = "reschedule"
            availability_confirmed = bool(preferred_slot) and not needs_clarification
    elif intent == "reschedule":
        availability_confirmed = (
            bool(preferred_slot) and not extracted.get("ambiguous_time") and not needs_clarification
        )
    else:
        availability_confirmed = False

    detail_intent = (
        intent
        if intent in ("confirm", "cancel", "reschedule", "opt_out", "no_answer", "faq")
        else "confirm"
    )
    payload = {
        "appointment_id": appt.get("reference", ""),
        "intent": detail_intent,
        "appliance": collected.get("appliance") or appt.get("appliance"),
        "problem": collected.get("problem") or appt.get("problem"),
        "address": collected.get("address") or appt.get("address"),
        "landmark": collected.get("landmark") or appt.get("landmark"),
        "preferred_slot": preferred_slot,
        "preferred_date": preferred_date,
        "availability_confirmed": availability_confirmed,
        "language": language if language in ("en", "hi", "mixed") else "en",
        "urgency": "urgent" if state.get("priority") == "urgent" else "normal",
        "needs_clarification": needs_clarification
        or (intent in ("confirm", "reschedule") and not availability_confirmed),
        "requires_human": requires_human,
    }

    try:
        detail = DetailOutput.model_validate(payload)
    except ValidationError as exc:
        errors.append("detail_schema_invalid")
        return {
            "validation_errors": errors,
            "needs_clarification": True,
            "clarification_question": "Please say confirm, cancel or reschedule so I can help.",
            "validated": {},
            "events": _ev(state, "validate_details", f"schema validation failed: {exc.errors()[:1]}"),
        }

    return {
        "validated": detail.model_dump(),
        "validation_errors": errors,
        "needs_clarification": detail.needs_clarification,
        "requires_human": detail.requires_human,
        "events": _ev(
            state,
            "validate_details",
            f"validated intent={detail.intent} availability_confirmed={detail.availability_confirmed} "
            f"needs_clarification={detail.needs_clarification}",
        ),
    }


def route_after_validate_details(state: ConfirmationState) -> str:
    validated = state.get("validated") or {}
    if validated.get("requires_human"):
        return "human_handoff"
    if validated.get("needs_clarification") or state.get("needs_clarification"):
        return "clarify_or_handoff"
    return "decision_agent"


def clarify_or_handoff(state: ConfirmationState) -> str:
    if state.get("verification_only"):
        return "clarify"
    count = int(state.get("clarification_count") or 0)
    if count >= settings.max_clarifications:
        return "human_handoff"
    return "clarify"


async def clarify(state: ConfirmationState) -> dict[str, Any]:
    language = state.get("language", "en")
    intent = state.get("intent")
    question = state.get("clarification_question")
    verification = bool(state.get("verification_only"))
    count = int(state.get("clarification_count") or 0) + (0 if verification else 1)

    if not question:
        if intent == "invalid":
            if language == "hi":
                question = (
                    "यह विकल्प सही नहीं है। पुष्टि के लिए 1, रद्द करने के लिए 2, "
                    "या समय बदलने के लिए 3 दबाएँ।"
                )
            else:
                question = (
                    "That option is not valid. Press 1 to confirm, press 2 to cancel, "
                    "or press 3 to reschedule."
                )
        elif intent == "unclear":
            if language == "hi":
                question = (
                    "माफ़ कीजिए, मैं समझ नहीं पाया। पुष्टि के लिए 1, रद्द करने के लिए 2, "
                    "या समय बदलने के लिए 3 दबाएँ।"
                )
            else:
                question = (
                    "Sorry, I did not catch that. Press 1 to confirm, press 2 to cancel, "
                    "or press 3 to reschedule."
                )
        else:
            question = "Could you clarify that once more, please?"

    actions = _menu_actions(language) if intent in ("invalid", "unclear") else _slot_actions(
        state.get("available_slots") or []
    )
    return {
        "clarification_count": count,
        "clarification_question": question,
        "reply_override": question,
        "execution_status": "needs_clarification",
        "suggested_actions": actions,
        "decision": {"action": "clarify", "reason": "clarification requested"},
        "decision_reason": "Clarification requested before any state change",
        "events": _ev(state, "clarify", f"clarification {count}/{settings.max_clarifications}"),
    }


async def rag_retrieval(state: ConfirmationState) -> dict[str, Any]:
    question = state.get("raw_input", "")
    appt = state.get("appointment", {})
    query = question
    if not any(w in question.lower() for w in ("price", "cost", "charge", "policy", "hours", "track", "home")):
        query = f"{question} {appt.get('appliance', '')}".strip()
    result = await asyncio.to_thread(knowledge_index.ask, query)
    summary = (
        f"supported={result['supported']} sources={result['sources']} reason={result['reason']}"
    )
    out: dict[str, Any] = {
        "rag_result": result,
        "reply_override": result["answer"],
        "decision": {"action": "answer_faq", "reason": result["reason"]},
        "decision_reason": f"RAG: {result['reason']}",
        "execution_status": "completed" if result["supported"] else "escalated",
        "events": _ev(state, "rag_retrieval", summary),
    }
    if not result["supported"]:
        out["handoff_reason"] = "Unsupported question: no verified answer in the knowledge base"
        out["handoff_severity"] = "normal"
        # Ensure the customer sees the grounded refusal plus escalation notice.
        out["reply_override"] = result["answer"] + " I am escalating this to a human coordinator."
    return out


def route_after_rag(state: ConfirmationState) -> str:
    rag = state.get("rag_result") or {}
    if rag.get("supported"):
        return "notification_event"
    return "human_handoff"


async def decision_agent(state: ConfirmationState) -> dict[str, Any]:
    validated = state.get("validated") or {}
    intent = validated.get("intent", "no_answer" if state.get("intent") == "no_answer" else "confirm")
    appt = state.get("appointment", {})
    decision: dict[str, Any]
    reason: str

    if intent == "confirm":
        decision = {"action": "confirm_appointment"}
        reason = (
            "Customer confirmed availability; assigning the best eligible technician "
            "inside one transaction"
        )
    elif intent == "cancel":
        decision = {"action": "cancel_appointment"}
        reason = "Customer explicitly cancelled; release the slot and offer it to the waiting list"
    elif intent == "reschedule":
        day = validated.get("preferred_date") or appt.get("date")
        slot = validated.get("preferred_slot")
        decision = {"action": "reschedule_appointment", "date": day, "slot": slot}
        reason = f"Customer requested reschedule to {day} {slot}; validating availability first"
    elif intent == "opt_out":
        decision = {"action": "record_opt_out"}
        reason = "Customer asked for no more automated calls; appointment state stays unchanged"
    elif intent == "no_answer":
        decision = {"action": "record_no_answer"}
        reason = "No answer: appointment stays pending; bounded retry policy applies"
    else:
        decision = {"action": "none"}
        reason = f"No scheduling action for intent {intent}"

    return {
        "decision": decision,
        "decision_reason": reason,
        "events": _ev(state, "decision_agent", f"action={decision['action']} reason={reason}"),
    }


async def scheduling_transaction(state: ConfirmationState) -> dict[str, Any]:
    decision = state.get("decision") or {}
    action = decision.get("action")
    appt = state.get("appointment", {})
    appointment_id = uuid.UUID(state["appointment_id"])
    factory = get_session_factory()
    executed = list(state.get("executed_actions") or [])
    out: dict[str, Any] = {}

    if action == "confirm_appointment":
        async with factory() as session:
            try:
                result = await scheduling.confirm_appointment(
                    session,
                    appointment_id,
                    actor="calling_agent",
                    reason="customer confirmed during call",
                    availability_status="confirmed",
                )
                await session.commit()
            except IntegrityError:
                await session.rollback()
                result = {"status": "slot_conflict"}
        if result["status"] in ("confirmed", "already_confirmed"):
            executed.append("appointment_confirm")
            tech = result.get("technician_name")
            day = _date_word(appt.get("date", ""))
            slot = result.get("slot_label", appt.get("slot_label", ""))
            reply = (
                f"Your {appt.get('appliance_label', 'appliance')} visit ({appt.get('reference')}) "
                f"is confirmed for {day} at {slot}. Technician {tech} is assigned and will "
                "receive the job details now."
            )
            if result["status"] == "already_confirmed":
                reply = f"Your visit ({appt.get('reference')}) is already confirmed for {day} at {slot}."
            out.update(
                {
                    "reply_override": reply,
                    "execution_status": "confirmed",
                    "decision_reason": f"{state.get('decision_reason')} → confirmed: {result.get('reason', '')}",
                    "suggested_actions": [],
                    "scheduling_result": result,
                }
            )
        elif result["status"] == "no_technician" or result["status"] == "slot_conflict":
            alternatives = result.get("alternatives")
            if alternatives is None:
                async with factory() as session:
                    alternatives = await scheduling.alternative_slots(
                        session,
                        day=date.fromisoformat(appt.get("date") or tomorrow_local().isoformat()),
                        appliance=appt.get("appliance", "other"),
                        address=appt.get("address", ""),
                        exclude_appointment_id=appointment_id,
                    )
            slots_text = ", ".join(alternatives) if alternatives else "no free slots that day"
            reply = (
                "Sorry, that requested slot is already full, so it was not double-booked. "
                f"Available alternatives: {slots_text}. "
                "Reply with a slot to move the visit, or press 2 to cancel."
            )
            out.update(
                {
                    "reply_override": reply,
                    "execution_status": "slot_unavailable",
                    "pending_field": "preferred_slot",
                    "available_slots": alternatives or [],
                    "suggested_actions": _slot_actions(alternatives or []),
                    "decision_reason": "Requested slot is full; no double booking; offered valid alternatives",
                }
            )
        else:
            reply = (
                f"Your appointment is already {result['status'].replace('_', ' ')}. "
                "No new assignment was created."
            )
            out.update(
                {
                    "reply_override": reply,
                    "execution_status": "completed",
                    "decision_reason": f"Appointment already {result['status']}; idempotent no-op",
                }
            )

    elif action == "cancel_appointment":
        async with factory() as session:
            result = await scheduling.cancel_appointment(
                session,
                appointment_id,
                actor="calling_agent",
                reason="customer cancelled during call",
            )
            await session.commit()
        if result["status"] == "cancelled":
            executed.append("appointment_cancel")
            day = _date_word(appt.get("date", ""))
            out.update(
                {
                    "reply_override": (
                        f"Your visit ({appt.get('reference')}) on {day} at "
                        f"{appt.get('slot_label')} is cancelled and the slot is released."
                    ),
                    "execution_status": "cancelled",
                    "decision_reason": f"{state.get('decision_reason')} → cancelled; slot released",
                    "scheduling_result": result,
                }
            )
        else:
            out.update(
                {
                    "reply_override": "This appointment is already closed. No changes were made.",
                    "execution_status": "completed",
                    "decision_reason": f"Appointment already {result['status']}; idempotent no-op",
                }
            )

    elif action == "reschedule_appointment":
        new_day_s = decision.get("date") or appt.get("date")
        new_slot = decision.get("slot") or state.get("collected", {}).get("preferred_slot")
        if not new_day_s or not new_slot:
            out.update(
                {
                    "reply_override": "Please tell me the new date and slot, for example 10:00-11:00.",
                    "execution_status": "needs_clarification",
                    "pending_field": "preferred_slot",
                }
            )
        else:
            async with factory() as session:
                try:
                    result = await scheduling.reschedule_appointment(
                        session,
                        appointment_id,
                        new_day=date.fromisoformat(new_day_s),
                        new_slot=new_slot,
                        actor="calling_agent",
                        reason="customer rescheduled during call",
                    )
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    result = {"status": "slot_conflict", "alternatives": []}
                except ValueError as exc:
                    await session.rollback()
                    result = {"status": "invalid_slot", "message": str(exc)}
            if result["status"] == "rescheduled":
                executed.append("appointment_reschedule")
                out.update(
                    {
                        "reply_override": (
                            f"Your visit ({appt.get('reference')}) is rescheduled to "
                            f"{_date_word(result['date'])} at {result['slot_label']}. "
                            f"Technician {result.get('technician_name')} is assigned."
                        ),
                        "execution_status": "rescheduled",
                        "decision_reason": (
                            f"Rescheduled → {result['date']} {result['slot_label']}: "
                            f"{result.get('reason', '')}"
                        ),
                        "scheduling_result": result,
                        "suggested_actions": [],
                    }
                )
            elif result["status"] in ("no_technician", "slot_conflict"):
                alternatives = result.get("alternatives") or []
                if not alternatives:
                    async with factory() as session:
                        alternatives = await scheduling.alternative_slots(
                            session,
                            day=date.fromisoformat(new_day_s),
                            appliance=appt.get("appliance", "other"),
                            address=appt.get("address", ""),
                            exclude_appointment_id=appointment_id,
                        )
                slots_text = ", ".join(alternatives) if alternatives else "no free slots that day"
                out.update(
                    {
                        "reply_override": (
                            f"{new_day_s} {new_slot} is full, so the visit was not double-booked. "
                            f"Available alternatives: {slots_text}."
                        ),
                        "execution_status": "slot_unavailable",
                        "pending_field": "preferred_slot",
                        "available_slots": alternatives,
                        "suggested_actions": _slot_actions(alternatives),
                        "decision_reason": "Reschedule target is full; offered valid alternatives",
                    }
                )
            else:
                out.update(
                    {
                        "reply_override": result.get(
                            "message",
                            "That new slot is not valid. Please choose a slot between 09:00 and 18:00.",
                        ),
                        "execution_status": "slot_unavailable",
                        "pending_field": "preferred_slot",
                        "decision_reason": f"Reschedule rejected: {result['status']}",
                    }
                )

    elif action == "record_no_answer":
        async with factory() as session:
            attempt = None
            if state.get("call_attempt_id"):
                attempt = await session.get(CallAttempt, uuid.UUID(state["call_attempt_id"]))
            if attempt is not None:
                attempt.status = "no_answer"
                attempt.outcome = "no_answer"
                attempt.ended_at = now_utc()
                count = (
                    await session.execute(
                        select(func.count())
                        .select_from(CallAttempt)
                        .where(CallAttempt.appointment_id == appointment_id)
                    )
                ).scalar_one()
                if count < settings.max_call_attempts:
                    retry_at = now_utc() + timedelta(minutes=15)
                    attempt.next_attempt_at = retry_at
                    nxt = CallAttempt(
                        appointment_id=appointment_id,
                        customer_id=attempt.customer_id,
                        conversation_id=f"call-{uuid.uuid4().hex[:20]}",
                        mode=attempt.mode,
                        provider=attempt.provider,
                        status="initiated",
                        attempt_number=attempt.attempt_number + 1,
                        next_attempt_at=retry_at,
                    )
                    session.add(nxt)
                    await session.flush()
                    retry_event = outbox.enqueue_event(
                        session,
                        outbox.CONFIRMATION_CALL_REQUESTED,
                        {
                            "recipient_customer_id": str(attempt.customer_id),
                            "title": f"We missed you — {appt.get('reference')}",
                            "body": (
                                "We could not reach you for the confirmation call. "
                                "Your appointment stays pending and we will try again."
                            ),
                            "data": {
                                "appointment_id": str(appointment_id),
                                "call_attempt_id": str(nxt.id),
                                "attempt_number": nxt.attempt_number,
                            },
                        },
                    )
                    retry_event.next_attempt_at = retry_at
                    reply = (
                        "We could not reach you just now. Your appointment remains pending. "
                        "We will try the confirmation call again later."
                    )
                    reason = (
                        f"No answer recorded; appointment remains pending_confirmation; "
                        f"retry {nxt.attempt_number}/{settings.max_call_attempts} scheduled"
                    )
                    executed.append("call_no_answer_retry_scheduled")
                else:
                    reply = (
                        "We could not reach you after several attempts. Your appointment remains "
                        "pending and a coordinator will follow up."
                    )
                    reason = (
                        f"No answer; max attempts ({settings.max_call_attempts}) reached; "
                        "appointment remains pending_confirmation; human follow-up created"
                    )
                    executed.append("call_no_answer_max_attempts")
                    out["handoff_reason"] = "Customer unreachable after all confirmation call attempts"
                    out["handoff_severity"] = "normal"
                await session.commit()
            else:
                reply = "No answer recorded. Your appointment remains pending."
                reason = "No answer recorded; appointment remains pending_confirmation"
        out.update(
            {
                "reply_override": reply,
                "execution_status": "no_answer",
                "decision_reason": reason,
            }
        )
        if out.get("handoff_reason"):
            out["execution_status"] = "needs_handoff"

    elif action == "record_opt_out":
        async with factory() as session:
            appt_row = await session.get(Appointment, appointment_id)
            customer_id = appt_row.customer_id if appt_row is not None else None
            if customer_id is not None:
                prefs = (
                    await session.execute(
                        select(CustomerContactPreference).where(
                            CustomerContactPreference.customer_id == customer_id
                        )
                    )
                ).scalar_one_or_none()
                if prefs is None:
                    prefs = CustomerContactPreference(
                        customer_id=customer_id, do_not_call=True, consent_confirmation_contact=False
                    )
                    session.add(prefs)
                else:
                    prefs.do_not_call = True
                    prefs.consent_confirmation_contact = False
                await bookings.suppress_pending_calls(session, customer_id)
            if state.get("call_attempt_id"):
                attempt = await session.get(CallAttempt, uuid.UUID(state["call_attempt_id"]))
                if attempt is not None:
                    attempt.status = "completed"
                    attempt.outcome = "opted_out"
                    attempt.ended_at = now_utc()
                    attempt.next_attempt_at = None
            await session.commit()
        executed.append("contact_opt_out_recorded")
        out.update(
            {
                "reply_override": (
                    "Understood. I have recorded that you do not want automated calls, and no "
                    "further automated calls will be made. Your appointment is not cancelled. "
                    "If you want to cancel the visit, tell me cancel or use the app."
                ),
                "execution_status": "opted_out",
                "decision_reason": (
                    "Customer requested no more calls; opt-out recorded; appointment state unchanged"
                ),
            }
        )

    else:
        out.update(
            {
                "reply_override": "No action is needed for this request.",
                "execution_status": "completed",
            }
        )

    result_dict = dict(out)
    result_dict["events"] = _ev(
        state,
        "scheduling_transaction",
        f"action={action} status={out.get('execution_status')}",
    )
    result_dict["executed_actions"] = executed
    return result_dict


def route_after_scheduling(state: ConfirmationState) -> str:
    status = state.get("execution_status")
    if status == "cancelled":
        return "waitlist_processing"
    if status == "needs_handoff":
        return "human_handoff"
    if status == "slot_unavailable":
        return "final_response"
    return "notification_event"


async def waitlist_processing(state: ConfirmationState) -> dict[str, Any]:
    factory = get_session_factory()
    offer = None
    try:
        async with factory() as session:
            offer = await waitlist.create_offer_for_cancelled(
                session, cancelled_appointment_id=uuid.UUID(state["appointment_id"])
            )
            await session.commit()
    except IntegrityError:
        offer = None
    reply = state.get("reply_override", "")
    if offer:
        reply += (
            f" The freed slot ({offer['date']}, {offer['slot_label']}) is offered to an "
            "eligible waiting-list customer, who must accept before the slot can be booked."
        )
    else:
        reply += " No matching waiting-list customer was found for this slot."
    return {
        "waitlist_offer": offer,
        "reply_override": reply,
        "events": _ev(
            state,
            "waitlist_processing",
            f"offer_created={bool(offer)}"
            + (f" offer_id={offer['offer_id']} reason={offer['reason']}" if offer else ""),
        ),
    }


async def notification_event(state: ConfirmationState) -> dict[str, Any]:
    # Appointment/technician/wait-list/handoff events are enqueued inside the
    # same transaction as their state change. This node records the trace step.
    return {
        "events": _ev(
            state,
            "notification_event",
            f"outbox events committed with status={state.get('execution_status')}",
        )
    }


async def human_handoff(state: ConfirmationState) -> dict[str, Any]:
    factory = get_session_factory()
    appt = state.get("appointment", {})
    reason = state.get("handoff_reason")
    if not reason:
        if int(state.get("clarification_count") or 0) >= settings.max_clarifications:
            reason = (
                f"Unresolved clarification after {settings.max_clarifications} attempts "
                f"(intent={state.get('intent')})"
            )
        else:
            reason = "Human review required"
    severity = state.get("handoff_severity") or "normal"
    extracted = state.get("extracted") or {}
    context = {
        "intent": state.get("intent"),
        "extracted": extracted,
        "decision_reason": state.get("decision_reason"),
        "clarification_count": state.get("clarification_count", 0),
        "call_attempt_id": state.get("call_attempt_id"),
        "appointment_reference": appt.get("reference"),
        "priority": state.get("priority", "normal"),
    }
    handoff_ref = new_reference("HD")
    handoff_id = None
    async with factory() as session:
        handoff = HumanHandoff(
            reference=handoff_ref,
            customer_id=uuid.UUID(appt["customer_id"]) if appt.get("customer_id") else None,
            appointment_id=uuid.UUID(state["appointment_id"]) if state.get("appointment_id") else None,
            conversation_id=state.get("conversation_id"),
            reason=reason[:240],
            severity=severity,
            status="open",
            context=context,
        )
        session.add(handoff)
        await session.flush()
        handoff_id = str(handoff.id)

        # Unresolved clarification/invalid loops move the appointment to
        # human_assistance_required. A safety hazard leaves the visit pending:
        # the escalation is urgent, but the appointment itself is not changed.
        if not extracted.get("hazard") and (
            state.get("intent") in ("invalid", "unclear")
            or state.get("clarification_count", 0) >= settings.max_clarifications
        ):
            appt_row = await session.get(Appointment, uuid.UUID(state["appointment_id"]))
            if appt_row is not None and appt_row.status in (
                "pending_confirmation",
                "rescheduling_required",
            ):
                old = appt_row.status
                appt_row.status = "human_assistance_required"
                session.add(
                    AppointmentStatusHistory(
                        appointment_id=appt_row.id,
                        from_status=old,
                        to_status="human_assistance_required",
                        actor="agent",
                        reason=reason[:240],
                    )
                )

        outbox.enqueue_event(
            session,
            outbox.HUMAN_HANDOFF_REQUIRED,
            {
                "recipient_role": "admin",
                "title": f"{'URGENT ' if severity == 'urgent' else ''}Human handoff {handoff_ref}",
                "body": (
                    f"Reason: {reason}. Appointment: {appt.get('reference')}. "
                    f"Customer: {appt.get('customer_name')}."
                ),
                "data": {
                    "handoff_id": handoff_id,
                    "reference": handoff_ref,
                    "severity": severity,
                    "appointment_id": state.get("appointment_id"),
                    "appointment_reference": appt.get("reference"),
                    "conversation_id": state.get("conversation_id"),
                },
            },
        )
        if state.get("call_attempt_id"):
            attempt = await session.get(CallAttempt, uuid.UUID(state["call_attempt_id"]))
            if attempt is not None and attempt.status not in ("completed", "no_answer"):
                attempt.status = "completed"
                attempt.outcome = "escalated"
                attempt.ended_at = now_utc()
        await session.commit()

    reply = state.get("reply_override")
    if not reply:
        if severity == "urgent":
            reply = hazard_guidance(extracted.get("hazard"))
        else:
            reply = (
                "I am not able to resolve this safely here, so I have created a priority request "
                f"for a human coordinator (reference {handoff_ref}). They will review this case."
            )
    else:
        reply = reply + f" Human escalation reference: {handoff_ref}."
    return {
        "handoff_id": handoff_id,
        "handoff_reason": reason,
        "handoff_severity": severity,
        "reply_override": reply,
        "execution_status": "escalated",
        "suggested_actions": [],
        "events": _ev(state, "human_handoff", f"created {handoff_ref} severity={severity} reason={reason}"),
    }


async def final_response(state: ConfirmationState) -> dict[str, Any]:
    reply = state.get("reply_override") or "How can I help with your repair appointment?"
    language = state.get("language", "en")
    actions = list(state.get("suggested_actions") or [])
    status = state.get("execution_status") or "completed"
    if not actions and status == "needs_clarification":
        actions = _menu_actions(language)
    events = _ev({}, "final_response", f"status={status} reply_chars={len(reply)}")
    merged_events = list(state.get("events") or []) + events
    return {
        "reply": reply,
        "suggested_actions": actions,
        "execution_status": status,
        "events": merged_events,
    }


# ── graph assembly ─────────────────────────────────────────────────────────────


def build_confirmation_graph(checkpointer: Any = None):
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(ConfirmationState)
    builder.add_node("load_context", load_context)
    builder.add_node("calling_agent", calling_agent)
    builder.add_node("parse_response", parse_response)
    builder.add_node("urgency_detection", urgency_detection)
    builder.add_node("rag_retrieval", rag_retrieval)
    builder.add_node("validate_intent", validate_intent)
    builder.add_node("detail_agent", detail_agent)
    builder.add_node("validate_details", validate_details)
    builder.add_node("clarify", clarify)
    builder.add_node("decision_agent", decision_agent)
    builder.add_node("scheduling_transaction", scheduling_transaction)
    builder.add_node("waitlist_processing", waitlist_processing)
    builder.add_node("notification_event", notification_event)
    builder.add_node("human_handoff", human_handoff)
    builder.add_node("final_response", final_response)

    builder.add_edge(START, "load_context")
    builder.add_conditional_edges(
        "load_context",
        lambda s: "calling_agent" if s.get("is_first_turn") else "parse_response",
        {"calling_agent": "calling_agent", "parse_response": "parse_response"},
    )
    builder.add_edge("calling_agent", "final_response")
    builder.add_conditional_edges(
        "parse_response",
        route_after_parse,
        {
            "urgency_detection": "urgency_detection",
            "rag_retrieval": "rag_retrieval",
            "validate_intent": "validate_intent",
        },
    )
    builder.add_edge("urgency_detection", "human_handoff")
    builder.add_conditional_edges(
        "rag_retrieval",
        route_after_rag,
        {"notification_event": "notification_event", "human_handoff": "human_handoff"},
    )
    builder.add_conditional_edges(
        "validate_intent",
        route_after_validate_intent,
        {
            "final_response": "final_response",
            "clarify_or_handoff": "clarify_or_handoff",
            "detail_agent": "detail_agent",
        },
    )
    builder.add_node("clarify_or_handoff", lambda state: {})  # routing-only node
    builder.add_conditional_edges(
        "clarify_or_handoff",
        clarify_or_handoff,
        {"clarify": "clarify", "human_handoff": "human_handoff"},
    )
    builder.add_edge("detail_agent", "validate_details")
    builder.add_conditional_edges(
        "validate_details",
        route_after_validate_details,
        {
            "human_handoff": "human_handoff",
            "clarify_or_handoff": "clarify_or_handoff",
            "decision_agent": "decision_agent",
        },
    )
    builder.add_edge("clarify", "final_response")
    builder.add_edge("decision_agent", "scheduling_transaction")
    builder.add_conditional_edges(
        "scheduling_transaction",
        route_after_scheduling,
        {
            "waitlist_processing": "waitlist_processing",
            "human_handoff": "human_handoff",
            "notification_event": "notification_event",
            "final_response": "final_response",
        },
    )
    builder.add_edge("waitlist_processing", "notification_event")
    builder.add_edge("notification_event", "final_response")
    builder.add_edge("human_handoff", "final_response")
    builder.add_edge("final_response", END)
    return builder.compile(checkpointer=checkpointer)


def graph_mermaid() -> str:
    return """flowchart TD
    START([START]) --> LC[load_context]
    LC -->|first turn| CA[calling_agent]
    CA --> FR[final_response]
    LC -->|customer response| PR[parse_response]
    PR -->|urgent hazard| UD[urgency_detection]
    PR -->|FAQ / pricing| RR[rag_retrieval]
    PR -->|booking intent| VI[validate_intent]
    UD --> HH[human_handoff]
    RR -->|supported| NE[notification_event]
    RR -->|unsupported| HH
    VI -->|closed appointment| FR
    VI -->|invalid / unclear| CH[clarify_or_handoff]
    VI --> DA[detail_agent]
    CH -->|clarification bound reached| HH
    CH --> CL[clarify]
    CL --> FR
    DA --> VD[validate_details]
    VD -->|requires human| HH
    VD -->|needs clarification| CH
    VD -->|validated| DEC[decision_agent]
    DEC --> ST[scheduling_transaction]
    ST -->|cancelled| WL[waitlist_processing]
    ST -->|unresolved no-answer| HH
    ST -->|other| NE
    WL --> NE
    NE --> FR
    HH --> FR
    FR --> END([END])
"""


def routing_only_node(state: ConfirmationState) -> dict[str, Any]:
    return {}
