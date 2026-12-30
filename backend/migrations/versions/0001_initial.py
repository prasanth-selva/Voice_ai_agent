"""RepairFlow AI initial relational schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "roles",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("name", sa.String(32), nullable=False, unique=True),
    )
    op.create_table(
        "users",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(32)),
        sa.Column("role_id", UUID, sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "customers",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("default_address", sa.Text),
        sa.Column("landmark", sa.String(160)),
        sa.Column("preferred_language", sa.String(12), nullable=False, server_default="en"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "technicians",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(32)),
        sa.Column("service_area", sa.String(80), nullable=False),
        sa.Column("work_start", sa.Time, nullable=False, server_default="09:00"),
        sa.Column("work_end", sa.Time, nullable=False, server_default="18:00"),
        sa.Column("max_daily_jobs", sa.Integer, nullable=False, server_default="5"),
        sa.Column("is_available", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "technician_skills",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        sa.UniqueConstraint("technician_id", "category", name="uq_technician_skill"),
    )
    op.create_index("ix_technician_skills_technician_id", "technician_skills", ["technician_id"])
    op.create_table(
        "technician_availability",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_of_week", sa.Integer, nullable=False),
        sa.Column("start_time", sa.Time, nullable=False),
        sa.Column("end_time", sa.Time, nullable=False),
        sa.UniqueConstraint("technician_id", "day_of_week", name="uq_technician_availability_day"),
    )

    op.create_table(
        "repair_requests",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("reference", sa.String(20), nullable=False, unique=True),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("appliance_category", sa.String(40), nullable=False),
        sa.Column("brand", sa.String(80)),
        sa.Column("problem_description", sa.Text, nullable=False),
        sa.Column("address", sa.Text, nullable=False),
        sa.Column("landmark", sa.String(160)),
        sa.Column("preferred_date", sa.Date, nullable=False),
        sa.Column("preferred_slot", sa.String(20), nullable=False),
        sa.Column("urgency", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("language", sa.String(12), nullable=False, server_default="en"),
        sa.Column("channel", sa.String(20), nullable=False, server_default="chat"),
        sa.Column("status", sa.String(24), nullable=False, server_default="submitted"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("urgency IN ('normal','urgent')", name="ck_repair_request_urgency"),
    )
    op.create_index("ix_repair_requests_reference", "repair_requests", ["reference"], unique=True)
    op.create_index("ix_repair_requests_customer_id", "repair_requests", ["customer_id"])

    op.create_table(
        "appointments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("reference", sa.String(20), nullable=False, unique=True),
        sa.Column("repair_request_id", UUID, sa.ForeignKey("repair_requests.id"), nullable=False, unique=True),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id")),
        sa.Column("slot_start", TS, nullable=False),
        sa.Column("slot_end", TS, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending_confirmation"),
        sa.Column("job_status", sa.String(24)),
        sa.Column("availability_status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("notes", sa.Text),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("confirmed_at", TS),
        sa.Column("acknowledged_at", TS),
        sa.Column("completed_at", TS),
        sa.Column("cancel_reason", sa.String(200)),
        sa.CheckConstraint(
            "status IN ('pending_confirmation','confirmed','cancelled','rescheduling_required',"
            "'human_assistance_required','unable_to_complete','completed')",
            name="ck_appointment_status",
        ),
        sa.CheckConstraint("slot_end > slot_start", name="ck_appointment_slot_range"),
        sa.CheckConstraint(
            "job_status IS NULL OR job_status IN ('assigned','acknowledged','on_the_way',"
            "'arrived','in_progress','completed','unable_to_complete')",
            name="ck_appointment_job_status",
        ),
    )
    op.create_index("ix_appointments_reference", "appointments", ["reference"], unique=True)
    op.create_index("ix_appointments_customer_id", "appointments", ["customer_id"])
    op.create_index("ix_appointments_technician_id", "appointments", ["technician_id"])
    op.create_index("ix_appointments_technician_slot", "appointments", ["technician_id", "slot_start"])
    op.create_index("ix_appointments_customer_slot", "appointments", ["customer_id", "slot_start"])
    op.execute(
        "ALTER TABLE appointments ADD COLUMN time_range tstzrange "
        "GENERATED ALWAYS AS (tstzrange(slot_start, slot_end, '[)')) STORED"
    )
    op.execute(
        "ALTER TABLE appointments ADD CONSTRAINT ex_appointments_technician_overlap "
        "EXCLUDE USING gist (technician_id WITH =, time_range WITH &&) "
        "WHERE (technician_id IS NOT NULL AND status IN "
        "('pending_confirmation','confirmed','rescheduling_required'))"
    )

    op.create_table(
        "appointment_status_history",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("appointment_id", UUID, sa.ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(32)),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("reason", sa.String(240)),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_appointment_status_history_appointment_id", "appointment_status_history", ["appointment_id"])

    op.create_table(
        "waiting_list",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("appliance_category", sa.String(40), nullable=False),
        sa.Column("problem_description", sa.Text, nullable=False),
        sa.Column("address", sa.Text, nullable=False),
        sa.Column("landmark", sa.String(160)),
        sa.Column("preferred_date", sa.Date, nullable=False),
        sa.Column("preferred_slot", sa.String(20)),
        sa.Column("urgency", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("language", sa.String(12), nullable=False, server_default="en"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_waiting_list_customer_id", "waiting_list", ["customer_id"])
    op.create_index("ix_waiting_list_status_date", "waiting_list", ["status", "preferred_date"])

    op.create_table(
        "waiting_list_offers",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("waiting_list_id", UUID, sa.ForeignKey("waiting_list.id"), nullable=False),
        sa.Column("cancelled_appointment_id", UUID, sa.ForeignKey("appointments.id"), nullable=False),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id")),
        sa.Column("slot_start", TS, nullable=False),
        sa.Column("slot_end", TS, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="offered"),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("reason", sa.String(240)),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("responded_at", TS),
        sa.Column("new_appointment_id", UUID, sa.ForeignKey("appointments.id")),
    )
    op.create_index(
        "uq_active_offer_per_waiting_list",
        "waiting_list_offers",
        ["waiting_list_id"],
        unique=True,
        postgresql_where=sa.text("status = 'offered'"),
    )
    op.create_index(
        "uq_active_offer_per_cancelled_appointment",
        "waiting_list_offers",
        ["cancelled_appointment_id"],
        unique=True,
        postgresql_where=sa.text("status = 'offered'"),
    )

    op.create_table(
        "call_attempts",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("appointment_id", UUID, sa.ForeignKey("appointments.id"), nullable=False),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("conversation_id", sa.String(64), nullable=False, unique=True),
        sa.Column("mode", sa.String(24), nullable=False, server_default="text_simulation"),
        sa.Column("provider", sa.String(24), nullable=False, server_default="simulation"),
        sa.Column("status", sa.String(20), nullable=False, server_default="initiated"),
        sa.Column("attempt_number", sa.Integer, nullable=False, server_default="1"),
        sa.Column("outcome", sa.String(32)),
        sa.Column("provider_call_id", sa.String(80)),
        sa.Column("next_attempt_at", TS),
        sa.Column("transcript_summary", sa.Text),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", TS),
    )
    op.create_index("ix_call_attempts_appointment", "call_attempts", ["appointment_id", "created_at"])

    op.create_table(
        "call_responses",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("call_attempt_id", UUID, sa.ForeignKey("call_attempts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_type", sa.String(16), nullable=False),
        sa.Column("raw_input", sa.Text, nullable=False),
        sa.Column("parsed_intent", sa.String(32)),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_call_responses_call_attempt_id", "call_responses", ["call_attempt_id"])

    op.create_table(
        "schedule_assignments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("appointment_id", UUID, sa.ForeignKey("appointments.id"), nullable=False),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id"), nullable=False),
        sa.Column("slot_start", TS, nullable=False),
        sa.Column("slot_end", TS, nullable=False),
        sa.Column("score", sa.Float, nullable=False, server_default="0"),
        sa.Column("reason", sa.String(240), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("released_at", TS),
    )
    op.create_index("ix_assignments_active", "schedule_assignments", ["technician_id", "slot_start", "released_at"])

    op.create_table(
        "human_handoffs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("reference", sa.String(20), nullable=False, unique=True),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id")),
        sa.Column("appointment_id", UUID, sa.ForeignKey("appointments.id")),
        sa.Column("conversation_id", sa.String(64)),
        sa.Column("reason", sa.String(240), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("claimed_by", UUID, sa.ForeignKey("users.id")),
        sa.Column("resolution_note", sa.Text),
        sa.Column("context", JSONB),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("claimed_at", TS),
        sa.Column("resolved_at", TS),
    )
    op.create_index("ix_human_handoffs_customer_id", "human_handoffs", ["customer_id"])
    op.create_index("ix_handoffs_status_severity", "human_handoffs", ["status", "severity"])

    op.create_table(
        "notifications",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", UUID),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("data", JSONB),
        sa.Column("read_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])

    op.create_table(
        "notification_outbox",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("event_id", UUID, nullable=False, unique=True),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", TS),
    )
    op.create_index("ix_outbox_status_next", "notification_outbox", ["status", "next_attempt_at"])

    op.create_table(
        "telegram_account_links",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("technician_id", UUID, sa.ForeignKey("technicians.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("telegram_chat_id", sa.BigInteger, unique=True),
        sa.Column("link_token_hash", sa.String(128)),
        sa.Column("link_token_expires_at", TS),
        sa.Column("linked_at", TS),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "customer_contact_preferences",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("do_not_call", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("consent_confirmation_contact", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("preferred_language", sa.String(12), nullable=False, server_default="en"),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "feedback",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("appointment_id", UUID, sa.ForeignKey("appointments.id"), nullable=False),
        sa.Column("customer_id", UUID, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("rating", sa.Integer, nullable=False),
        sa.Column("comment", sa.Text),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("appointment_id", "customer_id", name="uq_feedback_appointment_customer"),
        sa.CheckConstraint("rating >= 1 AND rating <= 5", name="ck_feedback_rating"),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("actor_user_id", UUID),
        sa.Column("actor_role", sa.String(32)),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("entity_type", sa.String(48), nullable=False),
        sa.Column("entity_id", sa.String(80)),
        sa.Column("correlation_id", sa.String(64)),
        sa.Column("meta", JSONB),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_created", "audit_events", ["created_at"])

    op.create_table(
        "idempotency_records",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("key", sa.String(160), nullable=False, unique=True),
        sa.Column("user_id", UUID),
        sa.Column("endpoint", sa.String(160), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer, nullable=False),
        sa.Column("response_body", JSONB),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    for table in (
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
    ):
        op.drop_table(table)
