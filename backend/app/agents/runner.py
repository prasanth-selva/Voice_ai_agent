"""Workflow runner: invokes LangGraph graphs, persists transcripts and run logs."""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.agents import store
from app.agents.graph import build_confirmation_graph
from app.agents.inbound import build_inbound_graph
from app.core.config import settings
from app.core.db import get_session_factory
from app.core.timeutil import now_utc
from app.models import CallAttempt, CallResponse

logger = logging.getLogger("repairflow.runner")

TERMINAL_OUTCOMES = {
    "confirmed": ("completed", "confirmed"),
    "cancelled": ("completed", "cancelled"),
    "rescheduled": ("completed", "rescheduled"),
    "opted_out": ("completed", "opted_out"),
    "escalated": ("completed", "escalated"),
    "no_answer": ("no_answer", "no_answer"),
}


def configure_langsmith() -> None:
    if settings.langsmith_tracing:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGCHAIN_TRACING_V2"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key or ""
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    else:
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"


class WorkflowRunner:
    def __init__(self) -> None:
        self.checkpointer = InMemorySaver()
        self.confirmation = build_confirmation_graph(self.checkpointer)
        self.inbound = build_inbound_graph()

    def _config(self, thread_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
        return {
            "configurable": {"thread_id": thread_id},
            "metadata": {k: v for k, v in metadata.items() if v is not None},
            "run_name": metadata.get("scenario", "workflow"),
        }

    async def _save_run(
        self,
        *,
        conversation_id: str,
        scenario: str,
        state: dict[str, Any],
        duration_ms: float,
        metadata: dict[str, Any],
    ) -> None:
        rag = state.get("rag_result") or {}
        await store.save_agent_run(
            {
                "run_id": uuid.uuid4().hex,
                "conversation_id": conversation_id,
                "customer_id": state.get("customer_id"),
                "appointment_id": state.get("appointment_id") or (state.get("booking") or {}).get("appointment_id"),
                "scenario": scenario,
                "ai_mode": settings.ai_mode,
                "calling_mode": metadata.get("calling_mode"),
                "nodes": state.get("events") or [],
                "intent": state.get("intent"),
                "extracted": state.get("extracted") or {},
                "validated": state.get("validated") or {},
                "decision": state.get("decision"),
                "decision_reason": state.get("decision_reason"),
                "handoff_reason": state.get("handoff_reason"),
                "execution_status": state.get("execution_status"),
                "rag_sources": rag.get("sources") if isinstance(rag, dict) else None,
                "model_error": state.get("model_error"),
                "duration_ms": round(duration_ms, 1),
                "langsmith_tracing": settings.langsmith_tracing,
                "langsmith_project": settings.langsmith_project if settings.langsmith_tracing else None,
            }
        )

    # ── outbound confirmation call ────────────────────────────────────────────
    async def start_call(self, call_attempt_id) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            attempt = await session.get(CallAttempt, call_attempt_id)
            if attempt is None:
                return {"error": "not_found"}
            appointment_id = str(attempt.appointment_id)
            customer_id = str(attempt.customer_id)
            conversation_id = attempt.conversation_id
            mode = attempt.mode
            if attempt.status in ("initiated", "ringing"):
                attempt.status = "in_progress"
                await session.commit()

        started = time.monotonic()
        result = await self.confirmation.ainvoke(
            {
                "scenario": "confirmation",
                "conversation_id": conversation_id,
                "customer_id": customer_id,
                "appointment_id": appointment_id,
                "call_attempt_id": str(call_attempt_id),
                "calling_mode": mode,
                "attempt_number": 1,
                "input_type": "init",
                "raw_input": "",
                "is_first_turn": True,
                "clarification_count": 0,
                "language": "",
                "events": [],
            },
            self._config(
                conversation_id,
                {"scenario": "confirmation", "agent": "calling_agent", "calling_mode": mode},
            ),
        )
        duration = (time.monotonic() - started) * 1000
        await store.upsert_conversation(
            conversation_id=conversation_id,
            customer_id=customer_id,
            appointment_id=appointment_id,
            channel="call",
            calling_mode=mode,
            language=result.get("language", "en"),
            messages=[
                {
                    "role": "assistant",
                    "content": result.get("reply", ""),
                    "at": now_utc().isoformat(),
                    "meta": {"node": "calling_agent"},
                }
            ],
            extracted=result.get("extracted") or {},
            state={
                "clarification_count": result.get("clarification_count", 0),
                "pending_field": result.get("pending_field"),
                "collected": result.get("collected") or {},
                "last_intent": result.get("last_intent"),
            },
            scenario="confirmation",
        )
        await self._save_run(
            conversation_id=conversation_id,
            scenario="confirmation",
            state={**result, "customer_id": customer_id, "appointment_id": appointment_id},
            duration_ms=duration,
            metadata={"calling_mode": mode},
        )
        return {
            "conversation_id": conversation_id,
            "reply": result.get("reply", ""),
            "execution_status": result.get("execution_status", "call_started"),
            "suggested_actions": result.get("suggested_actions") or [],
            "events": result.get("events") or [],
            "language": result.get("language", "en"),
            "ai_mode": settings.ai_mode,
            "duration_ms": round(duration, 1),
        }

    async def respond_to_call(
        self, call_attempt_id, raw_input: str, input_type: str = "text"
    ) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            attempt = await session.get(CallAttempt, call_attempt_id)
            if attempt is None:
                return {"error": "not_found"}
            appointment_id = str(attempt.appointment_id)
            customer_id = str(attempt.customer_id)
            conversation_id = attempt.conversation_id
            mode = attempt.mode
            attempt_number = attempt.attempt_number
            response = CallResponse(
                call_attempt_id=call_attempt_id,
                input_type=input_type if input_type in ("dtmf", "speech", "text") else "text",
                raw_input=raw_input,
            )
            session.add(response)
            if attempt.status == "initiated":
                attempt.status = "in_progress"
            await session.commit()

        stored = await store.get_conversation(conversation_id)
        resume = (stored or {}).get("state") or {}
        started = time.monotonic()
        result = await self.confirmation.ainvoke(
            {
                **{key: resume[key] for key in ("pending_field", "clarification_count", "collected", "last_intent")
                   if key in resume},
                "scenario": "confirmation",
                "conversation_id": conversation_id,
                "customer_id": customer_id,
                "appointment_id": appointment_id,
                "call_attempt_id": str(call_attempt_id),
                "calling_mode": mode,
                "attempt_number": attempt_number,
                "input_type": input_type,
                "raw_input": raw_input,
                "is_first_turn": False,
                "events": [],
            },
            self._config(
                conversation_id,
                {"scenario": "confirmation", "agent": "decision_agent", "calling_mode": mode},
            ),
        )
        duration = (time.monotonic() - started) * 1000
        status = result.get("execution_status", "completed")

        async with factory() as session:
            attempt = await session.get(CallAttempt, call_attempt_id)
            if attempt is not None:
                parsed = (result.get("validated") or {}).get("intent") or result.get("intent")
                saved = await session.get(CallResponse, response.id)
                if saved:
                    saved.parsed_intent = parsed
                if status in TERMINAL_OUTCOMES:
                    terminal_status, terminal_outcome = TERMINAL_OUTCOMES[status]
                    attempt.status = terminal_status
                    attempt.outcome = terminal_outcome
                    attempt.ended_at = now_utc()
                    attempt.next_attempt_at = None
                attempt.transcript_summary = (result.get("decision_reason") or "")[:2000]
                await session.commit()

        await store.upsert_conversation(
            conversation_id=conversation_id,
            customer_id=customer_id,
            appointment_id=appointment_id,
            channel="call",
            calling_mode=mode,
            language=result.get("language", "en"),
            messages=[
                {
                    "role": "user",
                    "content": raw_input,
                    "at": now_utc().isoformat(),
                    "meta": {"input_type": input_type},
                },
                {
                    "role": "assistant",
                    "content": result.get("reply", ""),
                    "at": now_utc().isoformat(),
                    "meta": {"status": status},
                },
            ],
            extracted=result.get("extracted") or {},
            state={
                "clarification_count": result.get("clarification_count", 0),
                "pending_field": result.get("pending_field"),
                "collected": result.get("collected") or {},
                "last_intent": result.get("last_intent"),
            },
            scenario="confirmation",
            escalated=status == "escalated",
            status="active" if status in ("needs_clarification", "slot_unavailable", "call_started") else status,
        )
        await self._save_run(
            conversation_id=conversation_id,
            scenario="confirmation",
            state={**result, "customer_id": customer_id, "appointment_id": appointment_id},
            duration_ms=duration,
            metadata={"calling_mode": mode},
        )
        return self._public_result(result, duration)

    # ── inbound chat / voice assistant ────────────────────────────────────────
    async def chat_message(
        self,
        *,
        conversation_id: str,
        customer_id: str,
        raw_input: str,
        channel: str = "chat",
    ) -> dict[str, Any]:
        stored = await store.get_conversation(conversation_id)
        session_state = (stored or {}).get("state") or {}
        if session_state.get("stage") == "submitted":
            return {"stage": "submitted", "reply": "Already submitted. Open Bookings to manage your visit."}
        started = time.monotonic()
        result = await self.inbound.ainvoke(
            {
                "scenario": "inbound_chat",
                "conversation_id": conversation_id,
                "customer_id": customer_id,
                "channel": channel,
                "raw_input": raw_input,
                "session_state": session_state,
                "events": [],
            },
            self._config(conversation_id, {"scenario": "inbound_chat", "agent": "detail_agent", "channel": channel}),
        )
        duration = (time.monotonic() - started) * 1000
        await store.upsert_conversation(
            conversation_id=conversation_id,
            customer_id=customer_id,
            appointment_id=(result.get("booking") or {}).get("appointment_id"),
            channel=channel,
            language=result.get("language", "en"),
            messages=[
                {"role": "user", "content": raw_input, "at": now_utc().isoformat()},
                {
                    "role": "assistant",
                    "content": result.get("reply", ""),
                    "at": now_utc().isoformat(),
                    "meta": {"status": result.get("execution_status")},
                },
            ],
            extracted=result.get("extracted") or {},
            state={
                "collected": result.get("collected") or {},
                "stage": result.get("stage", "collecting"),
                "expected_field": result.get("expected_field"),
                "language": result.get("language", "en"),
            },
            scenario="inbound_chat",
            escalated=result.get("execution_status") == "escalated",
            status=result.get("execution_status"),
        )
        await self._save_run(
            conversation_id=conversation_id,
            scenario="inbound_chat",
            state={**result, "customer_id": customer_id},
            duration_ms=duration,
            metadata={"channel": channel},
        )
        public = self._public_result(result, duration)
        public["collected"] = result.get("collected") or {}
        public["stage"] = result.get("stage")
        public["expected_field"] = result.get("expected_field")
        public["available_slots"] = result.get("available_slots") or []
        if result.get("booking"):
            public["booking"] = result["booking"]
        return public

    @staticmethod
    def _public_result(result: dict[str, Any], duration: float) -> dict[str, Any]:
        return {
            "reply": result.get("reply", ""),
            "execution_status": result.get("execution_status"),
            "intent": result.get("intent"),
            "decision_reason": result.get("decision_reason"),
            "handoff_reason": result.get("handoff_reason"),
            "handoff_id": result.get("handoff_id"),
            "suggested_actions": result.get("suggested_actions") or [],
            "events": result.get("events") or [],
            "validated": result.get("validated") or {},
            "rag_sources": (result.get("rag_result") or {}).get("sources")
            if isinstance(result.get("rag_result"), dict)
            else None,
            "waitlist_offer": result.get("waitlist_offer"),
            "language": result.get("language", "en"),
            "ai_mode": settings.ai_mode,
            "model_error": result.get("model_error"),
            "clarification_count": result.get("clarification_count", 0),
            "available_slots": result.get("available_slots") or [],
            "duration_ms": round(duration, 1),
        }


_runner: WorkflowRunner | None = None


def get_runner() -> WorkflowRunner:
    global _runner
    if _runner is None:
        configure_langsmith()
        _runner = WorkflowRunner()
    return _runner
