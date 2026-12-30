"""Shared test fixtures: every test starts from the deterministic demo seed."""

from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.db import close_databases, get_session_factory
from app.seed import reset_demo


@pytest.fixture(autouse=True)
async def seeded_demo_state():
    if (
        settings.app_env != "test"
        or make_url(settings.database_url).database != "repairflow_test"
        or settings.mongodb_database != "repairflow_test"
    ):
        pytest.fail("Integration tests require APP_ENV=test and dedicated repairflow_test databases")
    await close_databases()
    await reset_demo(get_session_factory())
    yield
    await close_databases()
