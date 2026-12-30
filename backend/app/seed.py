"""Deterministic synthetic demo seed.

Creates: 3 technicians, 15 synthetic customers, 10 confirmed visits for
tomorrow (relative to the business date), 4 waiting-list customers, demo
accounts and the knowledge-base FAISS index. No real customer data is used.
"""

from __future__ import annotations

import logging
from datetime import time, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.core.timeutil import now_utc, slot_bounds, today_local, tomorrow_local
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    AuditEvent,
    Customer,
    CustomerContactPreference,
    Feedback,
    RepairRequest,
    Role,
    ScheduleAssignment,
    Technician,
    TechnicianAvailability,
    TechnicianSkill,
    User,
    WaitingList,
)
from app.rag.knowledge import knowledge_index

logger = logging.getLogger("repairflow.seed")

DEMO_PASSWORD = "RepairFlow@123"

CUSTOMERS = [
    # (number, name, phone, address, landmark, preferred_language)
    ("01", "Priya Nair", "9845000001", "14 Lakeview Apartments, Indiranagar", "Near Indiranagar Metro", "en"),
    ("02", "Arjun Mehta", "9845000002", "12 Lake View Apartments, Indiranagar", "Near Indiranagar Metro", "en"),
    ("03", "Sneha Iyer", "9845000003", "44 Green Park, Koramangala", "Near Forum Mall", "en"),
    ("04", "Vikram Rao", "9845000004", "8 Rose Villa, HSR Layout", "Near HSR BDA Complex", "hi"),
    ("05", "Ananya Desai", "9845000005", "21 Palm Street, BTM Layout", "Beside BTM Bus Stand", "en"),
    ("06", "Rohit Sharma", "9845000006", "5 Sea Breeze, Jayanagar", "Near Jayanagar 4th Block", "en"),
    ("07", "Kavya Reddy", "9845000007", "18 Maple Residency, JP Nagar", "Near JP Nagar Metro", "en"),
    ("08", "Imran Khan", "9845000008", "9 Riverdale, Whitefield", "Near ITPL", "en"),
    ("09", "Meera Joshi", "9845000009", "3 Sunrise Enclave, Indiranagar", "Near CMH Road", "en"),
    ("10", "Sanjay Gupta", "9845000010", "27 Gardenia, HSR Layout", "Near 27th Main", "hi"),
    ("11", "Divya Menon", "9845000011", "6 Lakefront, Koramangala", "Near Sony World", "en"),
    ("12", "Karthik Subramanian", "9845000012", "15 Orchid Block, Whitefield", "Near Hope Farm", "en"),
    ("13", "Nisha Menon", "9845000013", "24 Linden Grove, Indiranagar", "Near Oak Circle", "en"),
    ("14", "Manav Sinha", "9845000014", "6 Lotus Grove, Jayanagar", "Near Tulip Square", "hi"),
    ("15", "Tara Bhat", "9845000015", "33 Cedar Court, JP Nagar", "Near Cedar Park", "en"),
]

TECHNICIANS = [
    {
        "key": "tech1",
        "email": "technician1@repairflow.dev",
        "name": "Ravi Kumar",
        "phone": "9845100001",
        "area": "Indiranagar, Koramangala, HSR Layout, BTM Layout",
        "skills": ["washing_machine", "refrigerator", "microwave"],
        "max": 5,
    },
    {
        "key": "tech2",
        "email": "technician2@repairflow.dev",
        "name": "Suresh Patel",
        "phone": "9845100002",
        "area": "Jayanagar, JP Nagar, BTM Layout, Whitefield",
        "skills": ["air_conditioner", "television", "water_purifier", "other"],
        "max": 5,
    },
    {
        "key": "tech3",
        "email": "technician3@repairflow.dev",
        "name": "Anjali Sharma",
        "phone": "9845100003",
        "area": "Whitefield, Indiranagar, Jayanagar, JP Nagar",
        "skills": [
            "washing_machine", "refrigerator", "air_conditioner",
            "television", "microwave", "water_purifier",
        ],
        "max": 6,
    },
]

TOMORROW_VISITS = [
    ("RF-1011", "02", "washing_machine", "LG", "Water leakage from the drum", "09:00-10:00", "tech1", "acknowledged"),
    ("RF-1012", "03", "refrigerator", "Samsung", "Not cooling properly", "10:00-11:00", "tech1", "assigned"),
    ("RF-1013", "04", "washing_machine", "Bosch", "Loud noise during spin cycle", "11:00-12:00", "tech1", "assigned"),
    ("RF-1014", "05", "microwave", "IFB", "Display not working", "12:00-13:00", "tech1", "assigned"),
    ("RF-1015", "06", "air_conditioner", "Voltas", "AC not cooling", "09:00-10:00", "tech2", "acknowledged"),
    ("RF-1016", "07", "television", "Sony", "No picture, only sound", "10:00-11:00", "tech2", "assigned"),
    ("RF-1017", "08", "water_purifier", "Aquaguard", "Leaking filter", "11:00-12:00", "tech2", "assigned"),
    ("RF-1018", "13", "refrigerator", "Whirlpool", "Freezer ice build-up", "10:00-11:00", "tech3", "assigned"),
    ("RF-1019", "14", "air_conditioner", "Daikin", "Indoor unit dripping", "11:00-12:00", "tech3", "assigned"),
    ("RF-1020", "15", "television", "LG", "Remote and screen flicker", "12:00-13:00", "tech3", "assigned"),
]

WAITING_LIST = [
    # (customer, appliance, problem, address, landmark, slot, urgency, language)
    (
        "09", "washing_machine", "Drum not spinning",
        "3 Sunrise Enclave, Indiranagar", "Near CMH Road", "11:00-12:00", "urgent", "en",
    ),
    (
        "10", "washing_machine", "Water not draining",
        "27 Gardenia, HSR Layout", "Near 27th Main", "11:00-12:00", "normal", "hi",
    ),
    (
        "11", "refrigerator", "Fridge making loud noise",
        "6 Lakefront, Koramangala", "Near Sony World", "10:00-11:00", "normal", "en",
    ),
    (
        "12", "washing_machine", "Door lock problem",
        "15 Orchid Block, Whitefield", "Near Hope Farm", "11:00-12:00", "normal", "en",
    ),
]

TABLES = [
    "idempotency_records",
    "audit_events",
    "feedback",
    "customer_contact_preferences",
    "telegram_account_links",
    "notification_outbox",
    "notifications",
    "human_handoffs",
    "schedule_assignments",
    "call_responses",
    "call_attempts",
    "waiting_list_offers",
    "waiting_list",
    "appointment_status_history",
    "appointments",
    "repair_requests",
    "technician_availability",
    "technician_skills",
    "technicians",
    "customers",
    "users",
    "roles",
]


async def reset_demo(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    """Development-only reset. Refuses to run outside DEMO_MODE."""
    if not settings.demo_mode or settings.app_env == "production":
        raise RuntimeError("Demo reset is disabled outside development DEMO_MODE")
    async with session_factory() as session:
        await session.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        await session.commit()
    try:
        from app.core.db import get_mongo_db

        mongo = get_mongo_db()
        await mongo["conversations"].delete_many({})
        await mongo["agent_runs"].delete_many({})
    except Exception as exc:  # noqa: BLE001
        logger.warning("mongo reset skipped: %s", exc)
    return await seed_all(session_factory)


async def seed_all(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    password_hash = hash_password(DEMO_PASSWORD)
    tomorrow = tomorrow_local()
    today = today_local()
    now = now_utc()
    summary: dict[str, Any] = {"tomorrow": tomorrow.isoformat()}

    async with session_factory() as session:
        roles = {
            name: Role(name=name)
            for name in ("customer", "technician", "admin")
        }
        session.add_all(roles.values())
        await session.flush()

        # Demo admin
        admin_user = User(
            email="admin@repairflow.dev",
            password_hash=password_hash,
            full_name="Ops Admin",
            phone="9845999000",
            role_id=roles["admin"].id,
        )
        session.add(admin_user)

        customers: dict[str, Customer] = {}
        for num, name, phone, address, landmark, language in CUSTOMERS:
            user = User(
                email=f"customer{num}@repairflow.dev",
                password_hash=password_hash,
                full_name=name,
                phone=phone,
                role_id=roles["customer"].id,
            )
            session.add(user)
            await session.flush()
            customer = Customer(
                user_id=user.id,
                default_address=address,
                landmark=landmark,
                preferred_language=language,
            )
            session.add(customer)
            await session.flush()
            customers[num] = customer
            session.add(
                CustomerContactPreference(
                    customer_id=customer.id,
                    do_not_call=False,
                    consent_confirmation_contact=True,
                    preferred_language=language,
                )
            )

        technicians: dict[str, Technician] = {}
        for spec in TECHNICIANS:
            user = User(
                email=spec["email"],
                password_hash=password_hash,
                full_name=spec["name"],
                phone=spec["phone"],
                role_id=roles["technician"].id,
            )
            session.add(user)
            await session.flush()
            tech = Technician(
                user_id=user.id,
                display_name=spec["name"],
                phone=spec["phone"],
                service_area=spec["area"],
                max_daily_jobs=spec["max"],
                is_available=True,
            )
            session.add(tech)
            await session.flush()
            for skill in spec["skills"]:
                session.add(TechnicianSkill(technician_id=tech.id, category=skill))
            for day in range(7):
                session.add(
                    TechnicianAvailability(
                        technician_id=tech.id,
                        day_of_week=day,
                        start_time=time(9, 0),
                        end_time=time(18, 0),
                    )
                )
            technicians[spec["key"]] = tech

        # Past completed visit for customer 01 (history + feedback)
        past_day = today - timedelta(days=2)
        p_start, p_end = slot_bounds(past_day, "10:00-11:00")
        past_rr = RepairRequest(
            reference="RR-1001",
            customer_id=customers["01"].id,
            appliance_category="refrigerator",
            brand="Godrej",
            problem_description="Compressor making a humming noise",
            address=customers["01"].default_address,
            landmark=customers["01"].landmark,
            preferred_date=past_day,
            preferred_slot="10:00-11:00",
            urgency="normal",
            language="en",
            channel="chat",
            status="completed",
        )
        session.add(past_rr)
        await session.flush()
        past_appt = Appointment(
            reference="RF-1001",
            repair_request_id=past_rr.id,
            customer_id=customers["01"].id,
            technician_id=technicians["tech1"].id,
            slot_start=p_start,
            slot_end=p_end,
            status="completed",
            job_status="completed",
            availability_status="confirmed",
            notes="Replaced relay and tested cooling for 20 minutes.",
            confirmed_at=p_start - timedelta(hours=20),
            acknowledged_at=p_start - timedelta(hours=18),
            completed_at=p_end,
        )
        session.add(past_appt)
        await session.flush()
        session.add(
            AppointmentStatusHistory(
                appointment_id=past_appt.id,
                from_status="pending_confirmation",
                to_status="confirmed",
                actor="calling_agent",
                reason="customer confirmed during call",
            )
        )
        session.add(
            ScheduleAssignment(
                appointment_id=past_appt.id,
                technician_id=technicians["tech1"].id,
                slot_start=p_start,
                slot_end=p_end,
                score=100.0,
                reason="seed: completed visit",
            )
        )
        session.add(
            Feedback(
                appointment_id=past_appt.id,
                customer_id=customers["01"].id,
                rating=5,
                comment="Synthetic demo feedback: quick and clear explanation.",
            )
        )

        # 10 confirmed visits for tomorrow across 3 technicians
        for ref, cust_num, appliance, brand, problem, slot, tech_key, job_status in TOMORROW_VISITS:
            customer = customers[cust_num]
            tech = technicians[tech_key]
            start, end = slot_bounds(tomorrow, slot)
            rr = RepairRequest(
                reference=f"RR-{ref.split('-')[1]}",
                customer_id=customer.id,
                appliance_category=appliance,
                brand=brand,
                problem_description=problem,
                address=customer.default_address,
                landmark=customer.landmark,
                preferred_date=tomorrow,
                preferred_slot=slot,
                urgency="normal",
                language=customer.preferred_language,
                channel="chat",
                status="confirmed",
            )
            session.add(rr)
            await session.flush()
            appt = Appointment(
                reference=ref,
                repair_request_id=rr.id,
                customer_id=customer.id,
                technician_id=tech.id,
                slot_start=start,
                slot_end=end,
                status="confirmed",
                job_status=job_status,
                availability_status="confirmed",
                confirmed_at=now,
                acknowledged_at=now if job_status == "acknowledged" else None,
            )
            session.add(appt)
            await session.flush()
            session.add(
                AppointmentStatusHistory(
                    appointment_id=appt.id,
                    from_status="pending_confirmation",
                    to_status="confirmed",
                    actor="seed",
                    reason="seeded confirmed visit for tomorrow",
                )
            )
            session.add(
                ScheduleAssignment(
                    appointment_id=appt.id,
                    technician_id=tech.id,
                    slot_start=start,
                    slot_end=end,
                    score=82.0,
                    reason=f"seed: skill={appliance}; load balanced; area match",
                )
            )

        # 4 waiting-list customers
        for cust_num, appliance, problem, address, landmark, slot, urgency, language in WAITING_LIST:
            session.add(
                WaitingList(
                    customer_id=customers[cust_num].id,
                    appliance_category=appliance,
                    problem_description=problem,
                    address=address,
                    landmark=landmark,
                    preferred_date=tomorrow,
                    preferred_slot=slot,
                    urgency=urgency,
                    language=language,
                    status="active",
                )
            )

        session.add(
            AuditEvent(
                actor_role="system",
                action="demo_seed_completed",
                entity_type="system",
                entity_id="seed",
                meta={
                    "tomorrow": tomorrow.isoformat(),
                    "visits": len(TOMORROW_VISITS),
                    "technicians": len(TECHNICIANS),
                    "waiting_list": len(WAITING_LIST),
                },
            )
        )
        await session.commit()

    kb_status = knowledge_index.build(persist=True)
    summary.update(
        {
            "technicians": len(TECHNICIANS),
            "customers": len(CUSTOMERS),
            "tomorrow_visits": len(TOMORROW_VISITS),
            "waiting_list": len(WAITING_LIST),
            "knowledge_base": kb_status,
            "demo_accounts": {
                "admin": "admin@repairflow.dev",
                "customer": "customer01@repairflow.dev",
                "technician": "technician1@repairflow.dev",
                "password": DEMO_PASSWORD,
            },
        }
    )
    return summary


async def seed_if_empty(session_factory: async_sessionmaker[AsyncSession]) -> bool:
    async with session_factory() as session:
        count = (await session.execute(text("SELECT count(*) FROM users"))).scalar_one()
    if count and count > 0:
        return False
    await seed_all(session_factory)
    return True
