"""MongoDB storage for flexible AI records (transcripts, extractions, agent runs).

PostgreSQL remains the operational source of truth. Mongo is best-effort and
its failure never blocks or reverses a committed booking.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from app.core.db import get_mongo_db
from app.core.timeutil import now_utc

logger = logging.getLogger("repairflow.mongo")

COLL_CONVERSATIONS = "conversations"
COLL_AGENT_RUNS = "agent_runs"


async def ensure_indexes() -> None:
    db = get_mongo_db()
    await db[COLL_CONVERSATIONS].create_index("conversation_id", unique=True)
    await db[COLL_CONVERSATIONS].create_index("customer_id")
    await db[COLL_CONVERSATIONS].create_index("appointment_id")
    await db[COLL_CONVERSATIONS].create_index("escalated")
    await db[COLL_AGENT_RUNS].create_index("run_id", unique=True)
    await db[COLL_AGENT_RUNS].create_index("conversation_id")
    await db[COLL_AGENT_RUNS].create_index("created_at")
    await db[COLL_AGENT_RUNS].create_index([("conversation_id", 1), ("created_at", -1)])
    await db[COLL_CONVERSATIONS].create_index([("customer_id", 1), ("updated_at", -1)])


async def get_conversation(conversation_id: str) -> dict[str, Any] | None:
    try:
        doc = await get_mongo_db()[COLL_CONVERSATIONS].find_one({"conversation_id": conversation_id})
        if doc:
            doc.pop("_id", None)
        return doc
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo read failed: %s", exc)
        return None


async def upsert_conversation(
    *,
    conversation_id: str,
    customer_id: str | None,
    appointment_id: str | None = None,
    channel: str = "chat",
    calling_mode: str | None = None,
    language: str = "en",
    messages: list[dict[str, Any]] | None = None,
    extracted: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    scenario: str = "inbound_chat",
    escalated: bool = False,
    status: str | None = None,
) -> None:
    now = datetime.fromisoformat(now_utc().isoformat())
    update: dict[str, Any] = {
        "$set": {
            "customer_id": customer_id,
            "appointment_id": appointment_id,
            "channel": channel,
            "scenario": scenario,
            "language": language,
            "updated_at": now,
        },
        "$setOnInsert": {"created_at": now},
    }
    if calling_mode:
        update["$set"]["calling_mode"] = calling_mode
    if extracted is not None:
        update["$set"]["extracted"] = extracted
    if state is not None:
        update["$set"]["state"] = state
    if status:
        update["$set"]["status"] = status
    if escalated:
        update["$set"]["escalated"] = True
    ops: dict[str, Any] = {"$set": update["$set"], "$setOnInsert": update["$setOnInsert"]}
    if messages:
        ops["$push"] = {"messages": {"$each": messages}}
    try:
        await get_mongo_db()[COLL_CONVERSATIONS].update_one(
            {"conversation_id": conversation_id}, ops, upsert=True
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo conversation write failed: %s", type(exc).__name__)
        if scenario == "inbound_chat" and not appointment_id:
            from app.core.errors import ApiError
            raise ApiError(503, "chat_unavailable", "Chat storage unavailable. Please retry.") from exc


async def save_agent_run(doc: dict[str, Any]) -> None:
    payload = dict(doc)
    payload.setdefault("run_id", uuid.uuid4().hex)
    payload.setdefault("created_at", datetime.fromisoformat(now_utc().isoformat()))
    try:
        await get_mongo_db()[COLL_AGENT_RUNS].insert_one(payload)
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo agent run write failed: %s", exc)


async def list_conversations(
    limit: int = 50, escalated: bool | None = None, customer_id: str | None = None
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if escalated is not None:
        query["escalated"] = escalated
    if customer_id is not None:
        query["customer_id"] = customer_id
    try:
        cursor = (
            get_mongo_db()[COLL_CONVERSATIONS]
            .find(query, {"_id": 0})
            .sort("updated_at", -1)
            .limit(limit)
        )
        return [doc async for doc in cursor]
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo list failed: %s", exc)
        return []


async def get_runs(conversation_id: str, limit: int = 20) -> list[dict[str, Any]]:
    try:
        cursor = (
            get_mongo_db()[COLL_AGENT_RUNS]
            .find({"conversation_id": conversation_id}, {"_id": 0})
            .sort("created_at", -1)
            .limit(limit)
        )
        return [doc async for doc in cursor]
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo runs read failed: %s", exc)
        return []
