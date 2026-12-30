"""The eight mandatory edge-case scenarios, executed against the real services.

Each scenario creates real PostgreSQL/Mongo records through the real graph and
returns the expected vs actual result. Used by tests and the admin Scenario Lab.
"""

from __future__ import annotations

import time
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select

from app.agents import store
from app.agents.runner import get_runner
from app.core.db import get_session_factory
from app.core.security import hash_password
from app.core.timeutil import slot_bounds
from app.models import (
    Appointment,
    CallAttempt,
    CallResponse,
    Customer,
    CustomerContactPreference,
    HumanHandoff,
    NotificationOutbox,
    RepairRequest,
    Role,
    ScheduleAssignment,
    User,
)
from app.services import bookings, scheduling

SCENARIO_EMAIL = "scenario.bot@repairflow.dev"

SCENARIOS: list[dict[str, str]] = [
    {
        "id": "case1",
        "title": "Case 1 — Customer presses 7",
        "input": "DTMF '7' three times on the confirmation call",
        "expected": (
            "Invalid keypad input handled safely; bounded retry then human escalation; every response persisted."
        ),
    },
    {
        "id": "case2",
        "title": "Case 2 — Customer does not answer",
        "input": "Confirmation call with no answer",
        "expected": "Appointment stays pending; attempt recorded as no_answer; bounded retry attempt scheduled.",
    },
    {
        "id": "case3",
        "title": "Case 3 — Presses 1, then says 'Actually, I will not be home.'",
        "input": "DTMF '1' then text 'Actually, I will not be home.'",
        "expected": "Contradiction detected; availability clarified; invalid confirmation is not finalized.",
    },
    {
        "id": "case4",
        "title": "Case 4 — 'Come sometime after lunch, maybe.'",
        "input": "Ambiguous time preference",
        "expected": "Ambiguous preference detected; clarification requested with real slots; escalation if unresolved.",
    },
    {
        "id": "case5",
        "title": "Case 5 — Requested slot is already full",
        "input": "Move an existing washing-machine visit to a full slot",
        "expected": "The original booking is preserved, alternatives are offered, and no overlap is created.",
    },
    {
        "id": "case6",
        "title": "Case 6 — Customer reports a burning smell",
        "input": "Text 'There is a burning smell coming from the washing machine.'",
        "expected": "Safety guidance given; urgent human escalation created; appointment not cancelled.",
    },
    {
        "id": "case7",
        "title": "Case 7 — Unsupported repair cost question",
        "input": "How much will the repair cost?",
        "expected": "No price invented; grounded refusal; human escalation created.",
    },
    {
        "id": "case8",
        "title": "Case 8 — 'Do not call me again.'",
        "input": "Text 'Do not call me again.'",
        "expected": "Contact opt-out recorded; no further automated calls; appointment state unchanged.",
    },
]

_CASE_BY_ID = {s["id"]: s for s in SCENARIOS}


async def _ensure_scenario_customer(session, email=SCENARIO_EMAIL) -> Customer:
    row = (
        await session.execute(select(Customer).join(User, User.id == Customer.user_id).where(User.email == email))
    ).scalar_one_or_none()
    if row is not None:
        prefs = await bookings.get_or_create_preferences(session, row.id)
        if prefs.do_not_call or not prefs.consent_confirmation_contact:
            return await _ensure_scenario_customer(session, f"scenario-{uuid.uuid4().hex}@repairflow.dev")
        return row
    role = (await session.execute(select(Role).where(Role.name == "customer"))).scalar_one()
    user = User(
        email=email,
        password_hash=hash_password(uuid.uuid4().hex + "Aa1!"),
        full_name="Scenario Test Customer",
        phone="9845990000",
        role_id=role.id,
    )
    session.add(user)
    await session.flush()
    customer = Customer(
        user_id=user.id,
        default_address="99 Scenario Street, Indiranagar, Bengaluru",
        landmark="Near Scenario Park",
        preferred_language="en",
    )
    session.add(customer)
    await session.flush()
    session.add(
        CustomerContactPreference(
            customer_id=customer.id,
            do_not_call=False,
            consent_confirmation_contact=True,
            preferred_language="en",
        )
    )
    await session.flush()
    return customer


async def _free_slot(session, *, start_days: int = 2, appliance: str = "washing_machine") -> tuple[date, str]:
    from app.core.timeutil import today_local

    today = today_local()
    for offset in range(start_days, start_days + 20):
        day = today + timedelta(days=offset)
        for label in ("16:00-17:00", "15:00-16:00", "14:00-15:00", "10:00-11:00"):
            candidates = await scheduling.eligible_technicians(
                session,
                appliance=appliance,
                day=day,
                slot_label=label,
                address="99 Scenario Street, Indiranagar, Bengaluru",
            )
            if candidates:
                return day, label
    raise RuntimeError("No free slot found for scenario setup")


async def _new_pending_call(*, isolated=False) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        email = f"scenario-{uuid.uuid4().hex[:10]}@repairflow.dev" if isolated else SCENARIO_EMAIL
        customer = await _ensure_scenario_customer(session, email)
        await session.commit()
        day, slot = await _free_slot(session, appliance="washing_machine")
        result = await bookings.create_repair_request(
            session,
            customer=customer,
            appliance_category="washing_machine",
            brand="LG",
            problem_description="Water leakage from the drum",
            address="99 Scenario Street, Indiranagar, Bengaluru",
            landmark="Near Scenario Park",
            preferred_date=day,
            preferred_slot=slot,
            channel="scenario",
        )
        if not result["ok"]:
            await session.rollback()
            raise RuntimeError(f"Could not create scenario appointment: {result}")
        await session.commit()
        appt = result["appointment"]
        attempt = result["call_attempt"]
        return {
            "appointment_id": str(appt.id),
            "attempt_id": str(attempt.id),
            "conversation_id": attempt.conversation_id,
            "reference": appt.reference,
            "date": day.isoformat(),
            "slot": slot,
        }


async def _db_state(appointment_id: str, attempt_id: str | None = None) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        appt = await session.get(Appointment, uuid.UUID(appointment_id))
        attempts = (
            (
                await session.execute(
                    select(CallAttempt)
                    .where(CallAttempt.appointment_id == uuid.UUID(appointment_id))
                    .order_by(CallAttempt.attempt_number)
                )
            )
            .scalars()
            .all()
        )
        current = (
            await session.get(CallAttempt, uuid.UUID(attempt_id))
            if attempt_id
            else (attempts[-1] if attempts else None)
        )
        runs = await store.get_runs(current.conversation_id) if current is not None else []
        responses = (
            (
                await session.execute(
                    select(func.count()).select_from(CallResponse).where(CallResponse.call_attempt_id == current.id)
                )
            ).scalar_one()
            if current is not None
            else 0
        )
        handoffs = (
            (
                await session.execute(
                    select(HumanHandoff)
                    .where(HumanHandoff.appointment_id == uuid.UUID(appointment_id))
                    .order_by(HumanHandoff.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        assignments = (
            (
                await session.execute(
                    select(ScheduleAssignment).where(ScheduleAssignment.appointment_id == uuid.UUID(appointment_id))
                )
            )
            .scalars()
            .all()
        )
        prefs = (
            await session.execute(
                select(CustomerContactPreference).where(CustomerContactPreference.customer_id == appt.customer_id)
            )
        ).scalar_one_or_none()
        outbox_events = (
            (
                await session.execute(
                    select(NotificationOutbox.event_type).where(NotificationOutbox.created_at >= appt.created_at)
                )
            )
            .scalars()
            .all()
        )
        return {
            "appointment_status": appt.status if appt else None,
            "job_status": appt.job_status if appt else None,
            "technician_id": str(appt.technician_id) if appt and appt.technician_id else None,
            "reference": appt.reference if appt else None,
            "graph_runs": [
                {
                    "run_id": run.get("run_id"),
                    "nodes": run.get("nodes"),
                    "reason": run.get("decision_reason"),
                    "duration_ms": run.get("duration_ms"),
                }
                for run in runs
            ],
            "attempts": [
                {
                    "id": str(a.id),
                    "attempt_number": a.attempt_number,
                    "status": a.status,
                    "outcome": a.outcome,
                }
                for a in attempts
            ],
            "attempt_status": current.status if current else None,
            "attempt_outcome": current.outcome if current else None,
            "call_responses": int(responses),
            "handoffs": [
                {
                    "reference": h.reference,
                    "reason": h.reason,
                    "severity": h.severity,
                    "status": h.status,
                }
                for h in handoffs
            ],
            "assignment_count": len(assignments),
            "do_not_call": bool(prefs.do_not_call) if prefs else None,
            "outbox_event_types": list(outbox_events),
        }


async def run_scenario(case_id: str) -> dict[str, Any]:
    if case_id not in _CASE_BY_ID:
        raise KeyError(case_id)
    started = time.monotonic()
    meta = _CASE_BY_ID[case_id]
    runner = get_runner()
    try:
        if case_id == "case1":
            result, actual = await _case1(runner)
        elif case_id == "case2":
            result, actual = await _case2(runner)
        elif case_id == "case3":
            result, actual = await _case3(runner)
        elif case_id == "case4":
            result, actual = await _case4(runner)
        elif case_id == "case5":
            result, actual = await _case5()
        elif case_id == "case6":
            result, actual = await _case6(runner)
        elif case_id == "case7":
            result, actual = await _case7(runner)
        else:
            result, actual = await _case8(runner)
    except Exception as exc:  # noqa: BLE001
        return {
            "case_id": case_id,
            "title": meta["title"],
            "expected": meta["expected"],
            "input": meta["input"],
            "actual": {"error": type(exc).__name__},
            "passed": False,
            "evidence": {},
            "duration_ms": round((time.monotonic() - started) * 1000, 1),
        }
    return {
        "case_id": case_id,
        "title": meta["title"],
        "expected": meta["expected"],
        "input": meta["input"],
        "actual": actual,
        "passed": bool(result),
        "evidence": {
            "replies": actual.get("replies"),
            "db": {k: v for k, v in actual.items() if k not in ("replies",)},
        },
        "duration_ms": round((time.monotonic() - started) * 1000, 1),
    }


async def _case1(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    replies = []
    states = []
    for _ in range(2):
        r = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "7", "dtmf")
        replies.append(r["reply"])
        states.append(r["execution_status"])
    r3 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "7", "dtmf")
    replies.append(r3["reply"])
    states.append(r3["execution_status"])
    db = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    persisted = db["call_responses"] >= 3
    retry_handled = all("not valid" in x.lower() for x in replies[:2])
    escalated = bool(db["handoffs"]) and r3["execution_status"] == "escalated"
    actual = {
        "replies": replies,
        "execution_states": states,
        **db,
        "responses_persisted": persisted,
        "bounded_retry_then_escalation": retry_handled and escalated,
    }
    passed = persisted and retry_handled and escalated and db["appointment_status"] == "human_assistance_required"
    return passed, actual


async def _case2(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    r = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "no_answer", "no_answer")
    db = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    retry_scheduled = len(db["attempts"]) >= 2 and db["attempts"][-1]["attempt_number"] == 2
    passed = (
        db["appointment_status"] == "pending_confirmation"
        and db["attempt_outcome"] == "no_answer"
        and retry_scheduled
        and db["assignment_count"] == 0
    )
    actual = {
        "replies": [r["reply"]],
        "execution_status": r["execution_status"],
        **db,
        "retry_attempt_scheduled": retry_scheduled,
        "appointment_remains_pending": db["appointment_status"] == "pending_confirmation",
    }
    return passed, actual


async def _case3(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    r1 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "1", "dtmf")
    db_after_one = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    r2 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "Actually, I will not be home.", "text")
    db_after_two = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    r3 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "Please cancel the visit", "text")
    db_after_three = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    asked_verification = "verify" in r1["reply"].lower() or "home" in r1["reply"].lower()
    contradiction_clarified = (
        r2["execution_status"] == "needs_clarification"
        and "cancel" in r2["reply"].lower()
        and db_after_two["appointment_status"] == "pending_confirmation"
        and db_after_two["assignment_count"] == 0
    )
    resolved_by_clarification = db_after_three["appointment_status"] == "cancelled"
    passed = asked_verification and contradiction_clarified and resolved_by_clarification
    actual = {
        "replies": [r1["reply"], r2["reply"], r3["reply"]],
        "after_press_1": {
            "status": db_after_one["appointment_status"],
            "assignments": db_after_one["assignment_count"],
        },
        "after_contradiction": db_after_two,
        "after_clarification_cancel": db_after_three,
        "verification_requested": asked_verification,
        "contradiction_detected_and_clarified": contradiction_clarified,
        "invalid_confirmation_not_finalized": db_after_two["assignment_count"] == 0,
        "clarification_resolved_safely": resolved_by_clarification,
    }
    return passed, actual


async def _case4(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    r1 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "Come sometime after lunch, maybe.", "text")
    db1 = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    r2 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "maybe after lunch", "text")
    db2 = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    r3 = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "sometime after lunch", "text")
    db3 = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    asked_exact_time = r1["execution_status"] == "needs_clarification" and (
        "which exact time" in r1["reply"].lower() or "slot" in r1["reply"].lower()
    )
    offered_slots = bool(r1.get("available_slots"))
    no_state_change = db1["appointment_status"] == "pending_confirmation" and db1["assignment_count"] == 0
    escalated = bool(db3["handoffs"]) and r3["execution_status"] == "escalated"
    passed = asked_exact_time and offered_slots and no_state_change and escalated
    actual = {
        "replies": [r1["reply"], r2["reply"], r3["reply"]],
        "available_slots": r1.get("available_slots"),
        "after_first_ambiguous": db1,
        "after_second_ambiguous": {"status": db2["appointment_status"], "handoffs": len(db2["handoffs"])},
        "after_third_ambiguous": db3,
        "ambiguous_detected": asked_exact_time,
        "valid_alternatives_offered": offered_slots,
        "unresolved_escalated": escalated,
    }
    return passed, actual


async def _case5() -> tuple[bool, dict[str, Any]]:
    from app.core.timeutil import today_local

    factory = get_session_factory()
    day = today_local() + timedelta(days=3)
    slot = "15:00-16:00"
    attempts_log: list[dict[str, Any]] = []
    async with factory() as session:
        customer = await _ensure_scenario_customer(session)
        await session.commit()

    # Fill every eligible technician for this slot with real confirmed bookings.
    for _ in range(5):
        async with factory() as session:
            candidates = await scheduling.eligible_technicians(
                session,
                appliance="washing_machine",
                day=day,
                slot_label=slot,
                address="99 Scenario Street, Indiranagar, Bengaluru",
            )
            if not candidates:
                break
            result = await bookings.create_repair_request(
                session,
                customer=customer,
                appliance_category="washing_machine",
                problem_description="Scenario slot fill",
                address="99 Scenario Street, Indiranagar, Bengaluru",
                landmark="Near Scenario Park",
                preferred_date=day,
                preferred_slot=slot,
                channel="scenario",
            )
            if not result["ok"]:
                await session.rollback()
                break
            appt = result["appointment"]
            confirm = await scheduling.confirm_appointment(
                session, appt.id, actor="scenario", reason="fill slot for case 5"
            )
            await session.commit()
            attempts_log.append(
                {
                    "appointment": appt.reference,
                    "confirm": confirm.get("status"),
                    "tech": confirm.get("technician_name"),
                }
            )

    async with factory() as session:
        original = (await session.execute(select(Appointment).where(Appointment.reference == "RF-1011"))).scalar_one()
        original_id = original.id
        old_slot = (original.slot_start, original.slot_end, original.technician_id, original.status)
        move = await scheduling.reschedule_appointment(
            session,
            original_id,
            new_day=day,
            new_slot=slot,
            actor="scenario",
        )
        await session.commit()
        await session.refresh(original)
        preserved = old_slot == (original.slot_start, original.slot_end, original.technician_id, original.status)
        before = (
            await session.execute(
                select(func.count()).select_from(RepairRequest).where(RepairRequest.customer_id == customer.id)
            )
        ).scalar_one()
        result = await bookings.create_repair_request(
            session,
            customer=customer,
            appliance_category="washing_machine",
            problem_description="Overflow request for a full slot",
            address="99 Scenario Street, Indiranagar, Bengaluru",
            landmark="Near Scenario Park",
            preferred_date=day,
            preferred_slot=slot,
            channel="scenario",
        )
        if not result["ok"]:
            await session.rollback()
        after = (
            await session.execute(
                select(func.count()).select_from(RepairRequest).where(RepairRequest.customer_id == customer.id)
            )
        ).scalar_one()
        overlapping = (
            await session.execute(
                select(Appointment.technician_id, func.count())
                .where(
                    Appointment.status.in_(scheduling.ACTIVE_STATUSES),
                    Appointment.slot_start < slot_bounds(day, slot)[1],
                    Appointment.slot_end > slot_bounds(day, slot)[0],
                )
                .group_by(Appointment.technician_id)
                .having(func.count() > 1)
            )
        ).all()
    ctx = await _new_pending_call(isolated=True)
    runner = get_runner()
    call_id = uuid.UUID(ctx["attempt_id"])
    await runner.start_call(call_id)
    response = await runner.respond_to_call(call_id, f"Reschedule to {day.isoformat()} {slot}", "text")
    graph_state = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    blocked = result.get("ok") is False and result.get("code") == "slot_unavailable"
    alternatives = result.get("alternatives", [])
    no_booking_created = before == after
    no_overlap = len(overlapping) == 0
    passed = (
        move["status"] == "no_technician"
        and bool(move["alternatives"])
        and preserved
        and blocked
        and bool(alternatives)
        and no_booking_created
        and no_overlap
        and response["execution_status"] == "slot_unavailable"
        and graph_state["assignment_count"] == 0
    )
    actual = {
        "date": day.isoformat(),
        "slot": slot,
        "graph": graph_state,
        "decision_reason": response.get("decision_reason"),
        "replies": [response["reply"]],
        "filled_bookings": attempts_log,
        "request_result": {"ok": result.get("ok"), "code": result.get("code"), "message": result.get("message")},
        "alternatives_offered": alternatives,
        "repair_requests_before": int(before),
        "repair_requests_after": int(after),
        "double_booking_prevented": blocked and no_booking_created,
        "overlap_violations": len(overlapping),
        "original_booking_preserved": preserved,
        "reschedule_result": move,
    }
    return passed, actual


async def _case6(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    r = await runner.respond_to_call(
        uuid.UUID(ctx["attempt_id"]),
        "There is a burning smell coming from the washing machine.",
        "text",
    )
    db = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    reply = r["reply"].lower()
    safety = ("stop using" in reply) and ("emergency" in reply)
    urgent_handoff = any(h["severity"] == "urgent" and h["status"] == "open" for h in db["handoffs"])
    not_cancelled = db["appointment_status"] == "pending_confirmation"
    passed = safety and urgent_handoff and not_cancelled and r["execution_status"] == "escalated"
    actual = {
        "replies": [r["reply"]],
        "execution_status": r["execution_status"],
        **db,
        "safety_guidance_given": safety,
        "urgent_handoff_created": urgent_handoff,
        "appointment_not_cancelled": not_cancelled,
    }
    return passed, actual


async def _case7(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call()
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    question = "How much will the repair cost?"
    r = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), question, "text")
    db = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    reply = r["reply"].lower()
    no_invented_price = "inr" not in reply and "₹" not in reply
    refusal = ("does not contain" in reply) or ("cannot give a price" in reply)
    handoff = bool(db["handoffs"]) and db["handoffs"][0]["status"] == "open"
    runs = await store.get_runs(ctx["conversation_id"], limit=1)
    rag_sources = runs[0].get("rag_sources") if runs else None
    searched = any(node.get("node") == "rag_retrieval" for node in r["events"])
    passed = searched and no_invented_price and refusal and handoff and r["execution_status"] == "escalated"
    actual = {
        "replies": [r["reply"]],
        "execution_status": r["execution_status"],
        **db,
        "invented_price": not no_invented_price,
        "grounded_refusal": refusal,
        "rag_sources": rag_sources,
        "rag_searched": searched,
        "handoff_created": handoff,
    }
    return passed, actual


async def _case8(runner) -> tuple[bool, dict[str, Any]]:
    ctx = await _new_pending_call(isolated=True)
    await runner.start_call(uuid.UUID(ctx["attempt_id"]))
    r = await runner.respond_to_call(uuid.UUID(ctx["attempt_id"]), "Do not call me again.", "text")
    db = await _db_state(ctx["appointment_id"], ctx["attempt_id"])
    opt_out = db["do_not_call"] is True
    unchanged = db["appointment_status"] == "pending_confirmation"
    no_retry = len(db["attempts"]) == 1 and db["attempt_outcome"] == "opted_out"
    reply_ok = "recorded" in r["reply"].lower() and "not cancelled" in r["reply"].lower()
    # A second call request must be suppressed by the preference.
    factory = get_session_factory()
    suppressed = False
    async with factory() as session:
        appt = await session.get(Appointment, uuid.UUID(ctx["appointment_id"]))
        attempt2 = await bookings.create_confirmation_call(session, appt, actor="scenario")
        await session.commit()
        suppressed = attempt2.status == "suppressed"
    passed = opt_out and unchanged and no_retry and reply_ok and suppressed
    actual = {
        "replies": [r["reply"]],
        "execution_status": r["execution_status"],
        **db,
        "opt_out_recorded": opt_out,
        "appointment_state_preserved": unchanged,
        "no_further_automated_call": suppressed and no_retry,
    }
    return passed, actual
