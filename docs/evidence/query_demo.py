"""Export synthetic local database results for the recording."""

import asyncio
import html
import json
from pathlib import Path

from sqlalchemy import text

from app.core.db import close_databases, get_mongo_db, get_session_factory

SQL = """SELECT t.display_name,
       json_agg(a.reference ORDER BY a.slot_start) AS visits
FROM appointments a JOIN technicians t ON a.technician_id = t.id
WHERE (a.slot_start AT TIME ZONE 'Asia/Kolkata')::date =
      (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
  AND a.status <> 'cancelled'
GROUP BY t.id, t.display_name ORDER BY t.display_name"""
FIELDS = {
    "_id": 0,
    "conversation_id": 1,
    "status": 1,
    "channel": 1,
    "messages": {"$slice": -2},
}


def render(name, title, label, query, results):
    page = """<!doctype html><meta charset=utf-8><style>
    body{margin:38px 90px;background:#f2f6fc;color:#101c34;font:24px sans-serif}
    b{color:#204fc8;font-size:19px;letter-spacing:2px}
    h1{margin:18px 0 34px;font-size:46px}
    pre{padding:26px 32px;background:white;border-radius:14px;font:21px/1.33 monospace;white-space:pre-wrap}
    pre:first-of-type{background:#101c34;color:#edf4ff}
    </style><b>REPAIRFLOW AI &nbsp; / &nbsp; LOCAL DEMO DATA</b>"""
    page += f"<h1>{title}</h1><pre>{html.escape(query)}</pre>{label}<pre>{html.escape(results)}</pre>"
    Path(__file__).with_name(name + ".html").write_text(page)


async def main():
    async with get_session_factory()() as session:
        visits = await session.execute(text(SQL))
        result = "\n".join(f"{name:20} {'   '.join(refs)}" for name, refs in visits)
        schema = await session.scalar(
            text("""SELECT string_agg(column_name, ', ' ORDER BY ordinal_position)
          FROM information_schema.columns WHERE table_name='appointments' AND table_schema='public'""")
        )
        render(
            "schedule",
            "PostgreSQL   /   Tomorrow’s schedule",
            "Visits grouped by technician",
            SQL,
            result + "\n\nappointments (" + schema + ")",
        )
    doc = await get_mongo_db().conversations.find_one({"escalated": True}, FIELDS)
    for m in doc["messages"]:
        m_keys = list(m)
        for k in m_keys:
            if k != "content":
                del m[k]
    render(
        "handoff",
        "MongoDB   /   Human handoff",
        "Saved conversation · last two messages, content only",
        "db.conversations.findOne({escalated: true},\n  {_id: 0, conversation_id: 1, status: 1, channel: 1, messages: {$slice: -2}})",
        json.dumps(doc, indent=2, ensure_ascii=False),
    )
    await close_databases()


asyncio.run(main())
