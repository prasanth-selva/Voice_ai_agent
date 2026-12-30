"""Typed API request schemas."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    address: str | None = Field(default=None, max_length=400)
    landmark: str | None = Field(default=None, max_length=160)
    preferred_language: Literal["en", "hi", "mixed"] = "en"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RepairRequestCreate(BaseModel):
    appliance_category: Literal[
        "washing_machine", "refrigerator", "air_conditioner",
        "television", "microwave", "water_purifier", "other",
    ]
    brand: str | None = Field(default=None, max_length=80)
    problem_description: str = Field(min_length=4, max_length=1000)
    address: str = Field(min_length=5, max_length=400)
    landmark: str | None = Field(default=None, max_length=160)
    preferred_date: date
    preferred_slot: str = Field(min_length=5, max_length=20)
    urgency: Literal["normal", "urgent"] = "normal"
    language: Literal["en", "hi", "mixed"] = "en"


class ChatSessionCreate(BaseModel):
    channel: Literal["chat", "voice"] = "chat"
    initial_message: str | None = Field(default=None, max_length=2000)


class ChatMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class CallCreateRequest(BaseModel):
    appointment_id: str
    mode: Literal["text_simulation", "in_app_voice", "telephone"] | None = None


class CallRespondRequest(BaseModel):
    input: str = Field(min_length=1, max_length=2000)
    input_type: Literal["dtmf", "text", "speech"] = "text"


class RescheduleRequest(BaseModel):
    new_date: date
    new_slot: str = Field(min_length=5, max_length=20)
    reason: str | None = Field(default=None, max_length=200)


class CancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class FeedbackRequest(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class PreferencesUpdate(BaseModel):
    do_not_call: bool | None = None
    consent_confirmation_contact: bool | None = None
    preferred_language: Literal["en", "hi", "mixed"] | None = None

    @field_validator("preferred_language")
    @classmethod
    def normalize_lang(cls, value: str | None) -> str | None:
        return value


class JobStatusRequest(BaseModel):
    status: Literal[
        "acknowledged", "on_the_way", "arrived", "in_progress", "completed", "unable_to_complete"
    ]
    note: str | None = Field(default=None, max_length=1000)


class HandoffResolveRequest(BaseModel):
    resolution_note: str = Field(min_length=2, max_length=1000)


class OfferRespondRequest(BaseModel):
    action: Literal["accept", "decline"]


class DemoResetRequest(BaseModel):
    token: str = Field(min_length=4)


class KnowledgeReindexRequest(BaseModel):
    note: str | None = Field(default=None, max_length=200)
