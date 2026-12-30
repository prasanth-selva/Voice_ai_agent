import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import app


def test_health_reports_explicit_demo_mode() -> None:
    response = TestClient(app).get("/api/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["check"] == "liveness"
    assert response.json()["ai_mode"] == "deterministic"


def test_readiness_probes_real_dependencies() -> None:
    # Without lifespan the database may be unreachable; the endpoint must still
    # report real probe states, never a fabricated "ready".
    response = TestClient(app).get("/api/health/ready")

    body = response.json()
    assert body["check"] == "readiness"
    assert set(body["dependencies"].keys()) >= {"postgresql", "mongodb"}
    assert body["dependencies"]["postgresql"]["status"] in ("ok", "error")
    if response.status_code == 200:
        assert body["status"] == "ready"
    else:
        assert response.status_code == 503
        assert body["status"] == "not_ready"


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"ai_mode": "live"}, "GOOGLE_API_KEY"),
        ({"embedding_mode": "gemini"}, "GOOGLE_API_KEY"),
        ({"langsmith_tracing": True}, "LANGSMITH_API_KEY"),
        ({"calling_mode": "telephone"}, "Twilio or Exotel"),
    ],
)
def test_credential_dependent_modes_require_keys(
    override: dict[str, str | bool], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **override)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({}, "DEMO_MODE"),
        ({"demo_mode": False}, "DEMO_RESET_TOKEN"),
        (
            {
                "demo_mode": False,
                "demo_reset_token": "configured-production-token",
            },
            "APP_SECRET",
        ),
        (
            {
                "demo_mode": False,
                "demo_reset_token": "configured-production-token",
                "app_secret": "production-secret-value-0123456789abcdef",
            },
            "DATABASE_URL",
        ),
        (
            {
                "demo_mode": False,
                "demo_reset_token": "configured-production-token",
                "app_secret": "production-secret-value-0123456789abcdef",
                "database_url": "postgresql+asyncpg://user:secret@db.example/repairflow",
            },
            "MONGODB_URL",
        ),
    ],
)
def test_production_rejects_unsafe_defaults(
    override: dict[str, str | bool], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, app_env="production", **override)


def test_production_accepts_explicit_safe_configuration() -> None:
    configured = Settings(
        _env_file=None,
        app_env="production",
        demo_mode=False,
        demo_reset_token="configured-production-token",
        app_secret="production-secret-value-0123456789abcdef",
        database_url="postgresql+asyncpg://user:secret@db.example/repairflow",
        mongodb_url="mongodb://user:secret@mongo.example/repairflow",
    )

    assert configured.app_env == "production"
    assert configured.demo_mode is False


def test_cors_origins_accept_comma_separated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://ops.example,https://admin.example")

    configured = Settings(_env_file=None)

    assert configured.cors_origins == ["https://ops.example", "https://admin.example"]
