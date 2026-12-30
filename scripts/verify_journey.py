"""Read-only evidence from the synthetic browser journey, with no customer contacts."""

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core.db import close_databases, get_mongo_db, get_session_factory


async def main(reference):
    async with get_session_factory()() as db:

        async def query(sql, **values):
            return [dict(r) for r in (await db.execute(text(sql), values)).mappings()]

        [visit] = await query(
            """
          SELECT a.id,a.reference,a.status,a.job_status,r.appliance_category,r.problem_description,
          t.display_name, f.rating,c.id AS call_id, c.conversation_id, c.outcome
          FROM appointments a JOIN repair_requests r ON r.id=a.repair_request_id
          JOIN technicians t ON t.id=a.technician_id
          JOIN feedback f ON f.appointment_id=a.id
          JOIN call_attempts c ON c.appointment_id=a.id WHERE a.reference=:ref AND c.outcome='confirmed'
        """,
            ref=reference,
        )
        assert (
            visit["status"] == "completed"
            and visit["rating"] == 5
            and visit["appliance_category"] == "washing_machine"
        )
        history = await query(
            """SELECT from_status,to_status,created_at FROM appointment_status_history
                             WHERE appointment_id=:id ORDER BY created_at""",
            id=visit["id"],
        )
        assert [x["to_status"] for x in history][-5:] == [
            "acknowledged",
            "on_the_way",
            "arrived",
            "in_progress",
            "completed",
        ]
        events = await query(
            """SELECT action, actor_role FROM audit_events WHERE entity_id=:id
                            ORDER BY created_at""",
            id=str(visit["id"]),
        )
        assert len(events) >= 6
        notifications = await query(
            """SELECT o.event_type,o.status,o.attempts,
          o.payload->'delivery_result' AS delivery, n.id IS NOT NULL AS in_app
          FROM notification_outbox o LEFT JOIN notifications n ON n.event_id=o.event_id
          WHERE o.payload->'data'->>'appointment_id'=:id ORDER BY o.created_at""",
            id=str(visit["id"]),
        )
        assert any(
            x["event_type"] == "TECHNICIAN_ASSIGNED" and x["in_app"]
            for x in notifications
        )
        schedule = await query("""SELECT t.display_name, json_agg(a.reference ORDER BY a.slot_start) AS visits
          FROM appointments a JOIN technicians t ON a.technician_id=t.id
          WHERE (a.slot_start AT TIME ZONE 'Asia/Kolkata')::date=(now() AT TIME ZONE 'Asia/Kolkata')::date+1
          AND a.status <> 'cancelled' GROUP BY t.id,t.display_name ORDER BY t.display_name""")
        [
            overlaps
        ] = await query("""SELECT count(*) AS active_overlaps FROM appointments a JOIN appointments b
          ON a.id<b.id AND a.technician_id=b.technician_id AND a.slot_start<b.slot_end AND b.slot_start<a.slot_end
          WHERE a.status NOT IN ('completed','cancelled','unable_to_complete')
          AND b.status NOT IN ('completed','cancelled','unable_to_complete')""")
        assert overlaps["active_overlaps"] == 0
        mongo = get_mongo_db()
        docs = await mongo.conversations.find(
            {"appointment_id": str(visit["id"])},
            {
                "_id": 0,
                "conversation_id": 1,
                "extracted": 1,
                "channel": 1,
                "status": 1,
                "messages.content": 1,
            },
        ).to_list()
        assert {"chat", "call"} == {d["channel"] for d in docs}
        runs = (
            await mongo.agent_runs.find(
                {"conversation_id": {"$in": [d["conversation_id"] for d in docs]}},
                {
                    "_id": 0,
                    "run_id": 1,
                    "duration_ms": 1,
                    "decision_reason": 1,
                    "nodes.node": 1,
                    "execution_status": 1,
                    "extracted": 1,
                    "ai_mode": 1,
                },
            )
            .sort("created_at", 1)
            .to_list()
        )
        assert any(r["execution_status"] == "confirmed" for r in runs)
        escalations = await mongo.conversations.find(
            {"escalated": True}, {"_id": 0, "conversation_id": 1, "status": 1}
        ).to_list()
        print(
            json.dumps(
                dict(
                    visit=visit,
                    history=history,
                    audit=events,
                    outbox=notifications,
                    schedule=schedule,
                    **overlaps,
                    conversations=docs,
                    runs=runs,
                    escalations=escalations,
                ),
                default=str,
                indent=2,
            )
        )
    await close_databases()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
