"""API authentication, role authorization, customer isolation and booking rules."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.db import get_session_factory
from app.core.timeutil import tomorrow_local
from app.main import app
from app.models import Appointment, Customer, RepairRequest, User

pytestmark = pytest.mark.asyncio

PASSWORD = "RepairFlow@123"


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> str:
    res = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient, label: str) -> tuple[str, str]:
    email = f"{label}-{uuid.uuid4().hex[:8]}@repairflow.dev"
    res = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "full_name": f"Test {label}",
            "phone": "9800000001",
            "address": "10 Test Street, Indiranagar, Bengaluru",
            "preferred_language": "en",
        },
    )
    assert res.status_code == 201, res.text
    token = await _login(client, email)
    return token, email


async def test_login_rejects_wrong_password_and_missing_token() -> None:
    async with _client() as client:
        bad = await client.post(
            "/api/auth/login",
            json={"email": "admin@repairflow.dev", "password": "WrongPassword1"},
        )
        assert bad.status_code == 401
        assert (await client.get("/api/auth/me")).status_code == 401
        assert (await client.get("/api/auth/me", headers=_auth("not-a-token"))).status_code == 401


async def test_postgres_exclusion_rejects_overlapping_active_appointments() -> None:
    factory = get_session_factory()
    async with factory() as session:
        with pytest.raises(IntegrityError) as error:
            async with session.begin():
                await session.execute(
                    text("""
                    UPDATE appointments AS target
                    SET slot_start = source.slot_start, slot_end = source.slot_end
                    FROM appointments AS source
                    WHERE target.reference = 'RF-1012' AND source.reference = 'RF-1011'
                """)
                )
        assert error.value.orig.sqlstate == "23P01"
        appointments = (
            (
                await session.execute(
                    select(Appointment)
                    .where(Appointment.reference.in_(("RF-1011", "RF-1012")))
                    .order_by(Appointment.slot_start)
                )
            )
            .scalars()
            .all()
        )
        assert len(appointments) == 2
        assert appointments[0].slot_end == appointments[1].slot_start


async def test_role_authorization_blocks_cross_role_access() -> None:
    async with _client() as client:
        customer = await _login(client, "customer01@repairflow.dev")
        tech = await _login(client, "technician1@repairflow.dev")
        admin = await _login(client, "admin@repairflow.dev")

        assert (await client.get("/api/admin/overview", headers=_auth(customer))).status_code == 403
        assert (await client.get("/api/admin/overview", headers=_auth(tech))).status_code == 403
        assert (await client.get("/api/admin/overview", headers=_auth(admin))).status_code == 200
        assert (await client.get("/api/customer/home", headers=_auth(tech))).status_code == 403
        assert (await client.get("/api/technicians/me", headers=_auth(customer))).status_code == 403


async def test_customer_cannot_read_another_customers_appointment() -> None:
    factory = get_session_factory()
    async with factory() as session:
        appt = (await session.execute(select(Appointment).where(Appointment.reference == "RF-1011"))).scalar_one()

    async with _client() as client:
        owner = await _login(client, "customer02@repairflow.dev")
        other = await _login(client, "customer03@repairflow.dev")

        own = await client.get(f"/api/appointments/{appt.id}", headers=_auth(owner))
        assert own.status_code == 200
        assert own.json()["reference"] == "RF-1011"

        stolen = await client.get(f"/api/appointments/{appt.id}", headers=_auth(other))
        assert stolen.status_code == 404

        listed = await client.get("/api/appointments", headers=_auth(other))
        references = {item["reference"] for item in listed.json()["items"]}
        assert "RF-1011" not in references


async def test_cancellation_replay_and_waitlist_acceptance():
    async with _client() as client:
        owner = await _login(client, "customer04@repairflow.dev")
        candidate = await _login(client, "customer09@repairflow.dev")
        visits = await client.get("/api/appointments", headers=_auth(owner))
        visit = next(row for row in visits.json()["items"] if row["reference"] == "RF-1013")
        request_headers = {**_auth(owner), "Idempotency-Key": f"cancel-{uuid.uuid4().hex}"}
        path = f"/api/appointments/{visit['id']}/cancel"
        first = await client.post(path, headers=request_headers, json={})
        replay = await client.post(path, headers=request_headers, json={})
        assert first.status_code == replay.status_code == 200
        assert first.json() == replay.json()
        assert first.json()["appointment"]["status"] == "cancelled"
        assert first.json()["waitlist_offer_created"] is True

        offers = await client.get("/api/waitlist/offers", headers=_auth(candidate))
        assert offers.status_code == 200
        [offer] = offers.json()["offers"]
        assert offer["status"] == "offered"
        assert offer["new_appointment_id"] is None
        accepted = await client.post(f"/api/waitlist/offers/{offer['id']}/accept", headers=_auth(candidate))
        assert accepted.status_code == 200, accepted.text
        updated = await client.get("/api/waitlist/offers", headers=_auth(candidate))
        [offer] = updated.json()["offers"]
        assert offer["status"] == "accepted"
        assert offer["new_appointment_id"]
        from app.services.notifications import process_outbox_once

        await process_outbox_once(get_session_factory(), limit=100)
        async with get_session_factory()() as db:
            events = await db.scalars(
                text("""
                SELECT o.event_type FROM notification_outbox o
                JOIN notifications n ON o.event_id = n.event_id
                WHERE o.payload->'data'->>'offer_id' = :offer
            """),
                {"offer": offer["id"]},
            )
            assert set(events) == {"WAITLIST_OFFER_CREATED", "WAITLIST_CUSTOMER_ASSIGNED"}
            booked = await db.get(Appointment, uuid.UUID(offer["new_appointment_id"]))
            released = await db.get(Appointment, uuid.UUID(visit["id"]))
            assert released.status == "cancelled" and booked.status == "confirmed"
            assert booked.slot_start == released.slot_start and booked.slot_end == released.slot_end
            assert booked.technician_id is not None


async def test_chat_booking_flow_creates_confirmed_appointment() -> None:
    booking_day = (tomorrow_local() + timedelta(days=2)).isoformat()
    async with _client() as client:
        token, _ = await _register(client, "chatbook")
        session_res = await client.post(
            "/api/chat/sessions",
            headers={**_auth(token), "Idempotency-Key": f"session-{uuid.uuid4().hex}"},
            json={},
        )
        assert session_res.status_code in (200, 201), session_res.text
        conversation_id = session_res.json()["conversation_id"]

        messages = [
            "My washing machine is leaking water",
            "Samsung front load",
            f"{booking_day} 15:00-16:00",
            "yes",
            "yes",
        ]
        for message in messages:
            res = await client.post(
                f"/api/chat/sessions/{conversation_id}/messages",
                headers=_auth(token),
                json={"message": message},
            )
            assert res.status_code == 200, res.text
            assert res.json()["reply"]

        async with get_session_factory()() as session:
            appt = (
                (
                    await session.execute(
                        select(Appointment)
                        .join(Customer, Customer.id == Appointment.customer_id)
                        .join(User, User.id == Customer.user_id)
                        .where(User.email.like("chatbook-%"))
                        .order_by(Appointment.created_at.desc())
                    )
                )
                .scalars()
                .first()
            )
            assert appt is not None, "chat flow must create an appointment"
            assert appt.slot_start.isoformat().startswith(booking_day)
            # Chat bookings start as pending_confirmation; the calling agent assigns
            # the technician when the customer confirms the visit.
            assert appt.status in ("pending_confirmation", "confirmed")


async def test_concurrent_confirmation_never_double_books_a_technician() -> None:
    slot_day = (tomorrow_local() + timedelta(days=4)).isoformat()
    async with _client() as client:
        tokens = []
        appointment_ids = []
        for index in range(4):
            token, _ = await _register(client, f"race{index}")
            tokens.append(token)
            created = await client.post(
                "/api/repair-requests",
                headers={**_auth(token), "Idempotency-Key": f"req-{uuid.uuid4().hex}"},
                json={
                    "appliance_category": "washing_machine",
                    "brand": "Samsung",
                    "problem_description": "Drum not spinning at all",
                    "address": "10 Test Street, Indiranagar, Bengaluru",
                    "landmark": "Near Metro",
                    "preferred_date": slot_day,
                    "preferred_slot": "15:00-16:00",
                    "urgency": "normal",
                    "language": "en",
                },
            )
            assert created.status_code in (200, 201), created.text
            body = created.json()
            appointment_ids.append(body["appointment"]["id"])

        results = await asyncio.gather(
            *[
                client.post(f"/api/appointments/{aid}/confirm", headers=_auth(token), json={})
                for token, aid in zip(tokens, appointment_ids, strict=True)
            ]
        )
        codes = sorted(res.status_code for res in results)
        assert codes.count(200) >= 1
        # Only 3 technicians exist, so at most 3 confirmations can hold the slot.
        assert codes.count(200) <= 3

    async with get_session_factory()() as session:
        rows = (
            (
                await session.execute(
                    select(Appointment).where(
                        Appointment.reference.in_(
                            [r.json()["appointment"]["reference"] for r in results if r.status_code == 200]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        ranges = sorted((a.slot_start, a.slot_end, a.technician_id) for a in rows)
        assert len(rows) == codes.count(200)
        by_tech: dict = {}
        for start, end, tech in ranges:
            for other_start, other_end in by_tech.get(tech, []):
                assert end <= other_start or start >= other_end, "technician double-booked"
            by_tech.setdefault(tech, []).append((start, end))

    async with get_session_factory()() as session:
        stored = (
            (await session.execute(select(RepairRequest).where(RepairRequest.id.isnot(None)).limit(100)))
            .scalars()
            .all()
        )
        assert stored


async def test_offer_expiration_and_reason(monkeypatch):
    from app.core.timeutil import now_utc
    from app.services import waitlist

    async with _client() as c:
        owner = _auth(await _login(c, "customer04@repairflow.dev"))
        candidate = _auth(await _login(c, "customer09@repairflow.dev"))
        visit = next(
            v for v in (await c.get("/api/appointments", headers=owner)).json()["items"] if v["reference"] == "RF-1013"
        )
        path = "/api/appointments/" + visit["id"]
        result = await c.post(path + "/cancel", headers=owner, json={"reason": "Travel plans"})
        assert result.json()["appointment"]["cancel_reason"] == "Travel plans"
        [offer] = (await c.get("/api/waitlist/offers", headers=candidate)).json()["offers"]
        assert offer["status"] == "offered" and not offer["new_appointment_id"]
        clock = now_utc() + timedelta(hours=1)
        monkeypatch.setattr(waitlist, "now_utc", lambda: clock)
        async with get_session_factory()() as db:
            assert await waitlist.expire_offers(db) == 1
        response = await c.post("/api/waitlist/offers/" + offer["id"] + "/accept", headers=candidate)
        assert response.status_code == 409
        [expired] = (await c.get("/api/waitlist/offers", headers=candidate)).json()["offers"]
        assert expired["status"] == "expired" and not expired["new_appointment_id"]


async def test_concurrent_offer_acceptance():
    async with _client() as c:
        owner = _auth(await _login(c, "customer04@repairflow.dev"))
        candidate = _auth(await _login(c, "customer09@repairflow.dev"))
        visit = next(
            v for v in (await c.get("/api/appointments", headers=owner)).json()["items"] if v["reference"] == "RF-1013"
        )
        cancelled = await c.post("/api/appointments/" + visit["id"] + "/cancel", headers=owner, json={})
        assert cancelled.json()["waitlist_offer_created"]
        [offer] = (await c.get("/api/waitlist/offers", headers=candidate)).json()["offers"]
        path = "/api/waitlist/offers/" + offer["id"] + "/accept"
        responses = await asyncio.gather(*(c.post(path, headers=candidate) for _ in range(2)))
        assert sorted(r.status_code for r in responses) == [200, 409]
        assigned = next(r.json()["appointment"] for r in responses if r.status_code == 200)
        assert assigned["technician"] and assigned["status"] == "confirmed"
        assert assigned["slot_label"] == visit["slot_label"]


async def test_admin_reschedule_and_handoff():
    from app.models import AuditEvent
    from app.services.scenarios import run_scenario

    assert (await run_scenario("case6"))["passed"]
    async with _client() as c:
        admin = _auth(await _login(c, "admin@repairflow.dev"))
        visits = (await c.get("/api/admin/appointments", headers=admin)).json()["items"]
        visit = next(v for v in visits if v["reference"] == "RF-1011")
        path = "/api/admin/appointments/" + visit["id"]
        day = (tomorrow_local() + timedelta(days=6)).isoformat()
        moved = await c.post(path + "/reschedule", headers=admin, json={"new_date": day, "new_slot": "14:00-15:00"})
        assert moved.status_code == 200, moved.text
        assert (await c.get(path, headers=admin)).json()["date"] == day
        case = (await c.get("/api/admin/handoffs", headers=admin)).json()["items"][0]
        assert case["severity"] == "urgent"
        for action in ["claim", "notes", "resolve", "notes?reopen=true"]:
            reply = await c.post(
                "/api/admin/handoffs/" + case["id"] + "/" + action,
                headers=admin,
                json={"resolution_note": "Test coordinator note"},
            )
            assert reply.status_code == 200, reply.text
        updated = (await c.get("/api/admin/handoffs", headers=admin)).json()["items"][0]
        assert updated["status"] == "open" and len(updated["context"]["notes"]) == 2
        async with get_session_factory()() as db:
            events = set(await db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == case["id"])))
            assert {"handoff_claimed", "handoff_note", "handoff_resolved", "handoff_reopened"} <= events


async def test_opted_out_chat_preserves_details_and_suppresses_call():
    from app.agents import store

    async with _client() as c:
        token, _ = await _register(c, "optout")
        headers = _auth(token)
        await c.put("/api/customer/preferences", headers=headers, json={"do_not_call": True})
        conversation = (await c.post("/api/chat/sessions", headers=headers, json={})).json()["conversation_id"]
        path = "/api/chat/sessions/" + conversation + "/messages"
        fault = "My washing machine is leaking water"
        for message in [fault, "near Metro station", (tomorrow_local() + timedelta(days=5)).isoformat(), "14:00-15:00"]:
            result = (await c.post(path, headers=headers, json={"message": message})).json()
        assert result["stage"] == "review"
        assert result["collected"]["problem"] == fault
        assert result["collected"]["appliance"] == "washing_machine"
        assert result["collected"]["landmark"] == "Metro station"
        booking = (await c.post(path, headers=headers, json={"message": "yes"})).json()["booking"]
        details = (await c.get("/api/appointments/" + booking["appointment_id"], headers=headers)).json()
        assert details["call_attempts"][0]["status"] == "suppressed"
        assert details["problem"] == fault
        doc = await store.get_conversation(conversation)
        assert doc["appointment_id"] == booking["appointment_id"] and len(doc["messages"]) == 10
        assert len(await store.get_runs(conversation)) == 5
