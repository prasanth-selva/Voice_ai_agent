"""SQLAlchemy entities — PostgreSQL is the source of truth for business state."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32))
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = _now()
    role: Mapped[Role] = relationship(lazy="joined")


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    default_address: Mapped[str | None] = mapped_column(Text)
    landmark: Mapped[str | None] = mapped_column(String(160))
    preferred_language: Mapped[str] = mapped_column(String(12), default="en", nullable=False)
    created_at: Mapped[datetime] = _now()
    user: Mapped[User] = relationship(lazy="joined")


class Technician(Base):
    __tablename__ = "technicians"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32))
    service_area: Mapped[str] = mapped_column(String(80), nullable=False)
    work_start: Mapped[time] = mapped_column(Time, default=time(9, 0), nullable=False)
    work_end: Mapped[time] = mapped_column(Time, default=time(18, 0), nullable=False)
    max_daily_jobs: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = _now()
    user: Mapped[User] = relationship(lazy="joined")
    skills: Mapped[list[TechnicianSkill]] = relationship(
        back_populates="technician", lazy="selectin", cascade="all, delete-orphan"
    )


class TechnicianSkill(Base):
    __tablename__ = "technician_skills"
    __table_args__ = (UniqueConstraint("technician_id", "category", name="uq_technician_skill"),)
    id: Mapped[uuid.UUID] = _pk()
    technician_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("technicians.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    technician: Mapped[Technician] = relationship(back_populates="skills")


class TechnicianAvailability(Base):
    __tablename__ = "technician_availability"
    __table_args__ = (
        UniqueConstraint("technician_id", "day_of_week", name="uq_technician_availability_day"),
    )
    id: Mapped[uuid.UUID] = _pk()
    technician_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("technicians.id", ondelete="CASCADE"), nullable=False, index=True
    )
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)  # 0 = Monday
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)


class RepairRequest(Base):
    __tablename__ = "repair_requests"
    __table_args__ = (
        CheckConstraint(
            "urgency IN ('normal','urgent')", name="ck_repair_request_urgency"
        ),
    )
    id: Mapped[uuid.UUID] = _pk()
    reference: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    appliance_category: Mapped[str] = mapped_column(String(40), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(80))
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    landmark: Mapped[str | None] = mapped_column(String(160))
    preferred_date: Mapped[date] = mapped_column(Date, nullable=False)
    preferred_slot: Mapped[str] = mapped_column(String(20), nullable=False)
    urgency: Mapped[str] = mapped_column(String(16), default="normal", nullable=False)
    language: Mapped[str] = mapped_column(String(12), default="en", nullable=False)
    channel: Mapped[str] = mapped_column(String(20), default="chat", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="submitted", nullable=False)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_confirmation','confirmed','cancelled','rescheduling_required',"
            "'human_assistance_required','unable_to_complete','completed')",
            name="ck_appointment_status",
        ),
        CheckConstraint("slot_end > slot_start", name="ck_appointment_slot_range"),
        CheckConstraint(
            "job_status IS NULL OR job_status IN ('assigned','acknowledged','on_the_way',"
            "'arrived','in_progress','completed','unable_to_complete')",
            name="ck_appointment_job_status",
        ),
        Index("ix_appointments_technician_slot", "technician_id", "slot_start"),
        Index("ix_appointments_customer_slot", "customer_id", "slot_start"),
    )
    id: Mapped[uuid.UUID] = _pk()
    reference: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    repair_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repair_requests.id"), nullable=False, unique=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    technician_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("technicians.id"), nullable=True, index=True
    )
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending_confirmation", nullable=False)
    job_status: Mapped[str | None] = mapped_column(String(24))
    availability_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    repair_request: Mapped[RepairRequest] = relationship(lazy="joined")


class AppointmentStatusHistory(Base):
    __tablename__ = "appointment_status_history"
    id: Mapped[uuid.UUID] = _pk()
    appointment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    reason: Mapped[str | None] = mapped_column(String(240))
    created_at: Mapped[datetime] = _now()


class WaitingList(Base):
    __tablename__ = "waiting_list"
    __table_args__ = (Index("ix_waiting_list_status_date", "status", "preferred_date"),)
    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    appliance_category: Mapped[str] = mapped_column(String(40), nullable=False)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    landmark: Mapped[str | None] = mapped_column(String(160))
    preferred_date: Mapped[date] = mapped_column(Date, nullable=False)
    preferred_slot: Mapped[str | None] = mapped_column(String(20))
    urgency: Mapped[str] = mapped_column(String(16), default="normal", nullable=False)
    language: Mapped[str] = mapped_column(String(12), default="en", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = _now()


class WaitingListOffer(Base):
    __tablename__ = "waiting_list_offers"
    __table_args__ = (
        Index(
            "uq_active_offer_per_waiting_list",
            "waiting_list_id",
            unique=True,
            postgresql_where=text("status = 'offered'"),
        ),
        Index(
            "uq_active_offer_per_cancelled_appointment",
            "cancelled_appointment_id",
            unique=True,
            postgresql_where=text("status = 'offered'"),
        ),
    )
    id: Mapped[uuid.UUID] = _pk()
    waiting_list_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("waiting_list.id"), nullable=False)
    cancelled_appointment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("appointments.id"), nullable=False
    )
    technician_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("technicians.id"))
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="offered", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(240))
    created_at: Mapped[datetime] = _now()
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    new_appointment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointments.id"))


class CallAttempt(Base):
    __tablename__ = "call_attempts"
    __table_args__ = (Index("ix_call_attempts_appointment", "appointment_id", "created_at"),)
    id: Mapped[uuid.UUID] = _pk()
    appointment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("appointments.id"), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(24), default="text_simulation", nullable=False)
    provider: Mapped[str] = mapped_column(String(24), default="simulation", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="initiated", nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(32))
    provider_call_id: Mapped[str | None] = mapped_column(String(80))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transcript_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responses: Mapped[list[CallResponse]] = relationship(
        back_populates="call_attempt", lazy="selectin", order_by="CallResponse.created_at"
    )


class CallResponse(Base):
    __tablename__ = "call_responses"
    id: Mapped[uuid.UUID] = _pk()
    call_attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("call_attempts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    input_type: Mapped[str] = mapped_column(String(16), nullable=False)  # dtmf | speech | text
    raw_input: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_intent: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
    call_attempt: Mapped[CallAttempt] = relationship(back_populates="responses")


class ScheduleAssignment(Base):
    __tablename__ = "schedule_assignments"
    id: Mapped[uuid.UUID] = _pk()
    appointment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("appointments.id"), nullable=False)
    technician_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("technicians.id"), nullable=False)
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    created_at: Mapped[datetime] = _now()
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_assignments_active", "technician_id", "slot_start", "released_at"),)


class HumanHandoff(Base):
    __tablename__ = "human_handoffs"
    id: Mapped[uuid.UUID] = _pk()
    reference: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), index=True)
    appointment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointments.id"))
    conversation_id: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="normal", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_handoffs_status_severity", "status", "severity"),)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (Index("ix_outbox_status_next", "status", "next_attempt_at"),)
    id: Mapped[uuid.UUID] = _pk()
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramAccountLink(Base):
    __tablename__ = "telegram_account_links"
    id: Mapped[uuid.UUID] = _pk()
    technician_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("technicians.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    link_token_hash: Mapped[str | None] = mapped_column(String(128))
    link_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = _now()


class CustomerContactPreference(Base):
    __tablename__ = "customer_contact_preferences"
    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    do_not_call: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consent_confirmation_contact: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    preferred_language: Mapped[str] = mapped_column(String(12), default="en", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("appointment_id", "customer_id", name="uq_feedback_appointment_customer"),
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_feedback_rating"),
    )
    id: Mapped[uuid.UUID] = _pk()
    appointment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("appointments.id"), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_created", "created_at"),)
    id: Mapped[uuid.UUID] = _pk()
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_role: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(80))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    id: Mapped[uuid.UUID] = _pk()
    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    endpoint: Mapped[str] = mapped_column(String(160), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()
