"""Validated environment configuration with no secret values exposed by the API."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_version: str = "0.2.0"
    app_secret: str = "local-dev-secret-change-me-0123456789abcdef"
    demo_mode: bool = True
    demo_reset_token: str = "replace-with-a-local-development-token"
    business_timezone: str = "Asia/Kolkata"
    backend_public_url: str = "http://localhost:8000"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )
    access_token_expire_minutes: int = Field(default=720, ge=5, le=10080)

    database_url: str = "postgresql+asyncpg://repairflow:repairflow-local-only@localhost:5432/repairflow"
    mongodb_url: str = "mongodb://repairflow:repairflow-local-only@localhost:27017/?authSource=admin"
    mongodb_database: str = "repairflow_ai"
    redis_url: str = "redis://localhost:6379/0"

    ai_mode: Literal["deterministic", "live"] = "deterministic"
    ai_model: str = "gemini-2.5-flash"
    ai_timeout_seconds: int = Field(default=20, ge=1, le=120)
    google_api_key: str | None = None
    embedding_mode: Literal["deterministic", "gemini"] = "deterministic"
    embedding_model: str = "models/gemini-embedding-001"
    langsmith_tracing: bool = False
    langsmith_api_key: str | None = None
    langsmith_project: str = "repairflow-ai"

    calling_mode: Literal["text_simulation", "in_app_voice", "telephone"] = "text_simulation"
    reservation_expiry_minutes: int = Field(default=30, ge=1, le=1440)
    max_call_attempts: int = Field(default=3, ge=1, le=10)
    max_clarifications: int = Field(default=2, ge=1, le=5)
    worker_inline: bool = True
    worker_poll_seconds: float = Field(default=2.0, ge=0.2, le=60)

    livekit_url: str | None = None
    livekit_api_key: str | None = None
    livekit_api_secret: str | None = None

    telegram_bot_token: str | None = None
    telegram_webhook_secret: str | None = None
    telegram_polling: bool = False

    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_phone_number: str | None = None
    exotel_account_sid: str | None = None
    exotel_api_key: str | None = None
    exotel_api_token: str | None = None

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def validate_runtime_safety(self) -> "Settings":
        """Fail closed when credential-dependent or production modes are unsafe."""
        if self.ai_mode == "live" and not self.google_api_key:
            raise ValueError("GOOGLE_API_KEY is required when AI_MODE=live")
        if self.embedding_mode == "gemini" and not self.google_api_key:
            raise ValueError("GOOGLE_API_KEY is required when EMBEDDING_MODE=gemini")
        if self.langsmith_tracing and not self.langsmith_api_key:
            raise ValueError("LANGSMITH_API_KEY is required when LANGSMITH_TRACING=true")
        if self.calling_mode == "telephone" and not (
            (self.twilio_account_sid and self.twilio_auth_token and self.twilio_phone_number)
            or (self.exotel_account_sid and self.exotel_api_key and self.exotel_api_token)
        ):
            raise ValueError(
                "CALLING_MODE=telephone requires Twilio or Exotel credentials"
            )

        if self.app_env == "production":
            if self.demo_mode:
                raise ValueError("DEMO_MODE must be false in production")
            if self.demo_reset_token.startswith("replace-with-"):
                raise ValueError("DEMO_RESET_TOKEN must not use the placeholder in production")
            if self.app_secret.startswith(("local-dev-", "change-me")):
                raise ValueError("APP_SECRET must not use the local development placeholder in production")
            placeholder_markers = ("repairflow-local-only", "localhost")
            if any(marker in self.database_url for marker in placeholder_markers):
                raise ValueError(
                    "DATABASE_URL must not use local placeholder credentials in production"
                )
            if any(marker in self.mongodb_url for marker in placeholder_markers):
                raise ValueError(
                    "MONGODB_URL must not use local placeholder credentials in production"
                )
        return self

    def public_runtime(self) -> dict[str, object]:
        """Configuration that is safe to show in the admin UI (no secrets)."""
        return {
            "app_env": self.app_env,
            "app_version": self.app_version,
            "demo_mode": self.demo_mode,
            "business_timezone": self.business_timezone,
            "backend_public_url": self.backend_public_url,
            "ai_mode": self.ai_mode,
            "ai_model": self.ai_model,
            "embedding_mode": self.embedding_mode,
            "langsmith_tracing": self.langsmith_tracing,
            "langsmith_project": self.langsmith_project,
            "calling_mode": self.calling_mode,
            "reservation_expiry_minutes": self.reservation_expiry_minutes,
            "max_call_attempts": self.max_call_attempts,
            "max_clarifications": self.max_clarifications,
            "supported_languages": ["en", "hi", "mixed"],
            "integrations": {
                "gemini_llm": bool(self.google_api_key),
                "langsmith": bool(self.langsmith_api_key),
                "livekit": bool(self.livekit_url and self.livekit_api_key and self.livekit_api_secret),
                "telegram": bool(self.telegram_bot_token),
                "twilio": bool(self.twilio_account_sid and self.twilio_auth_token),
                "exotel": bool(self.exotel_account_sid and self.exotel_api_key),
            },
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
