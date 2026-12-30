"""The eight mandatory edge-case scenarios, run against PostgreSQL + MongoDB."""

from __future__ import annotations

import pytest

from app.services import scenarios

pytestmark = pytest.mark.asyncio

EXPECTED_CASES = [f"case{i}" for i in range(1, 9)]


@pytest.mark.parametrize("case_id", EXPECTED_CASES)
async def test_mandatory_scenario_passes(case_id: str) -> None:
    result = await scenarios.run_scenario(case_id)
    actual = {k: v for k, v in result["actual"].items() if k != "replies"}
    assert result["passed"], f"{case_id} failed: {actual}"
    assert result["evidence"]["db"], "scenario must capture database evidence"
    replies = result["evidence"].get("replies")
    if replies is not None:
        assert replies, "scenario must persist at least one reply"


async def test_scenario_catalogue_has_all_eight_cases() -> None:
    ids = [item["id"] for item in scenarios.SCENARIOS]
    assert ids == EXPECTED_CASES
    for item in scenarios.SCENARIOS:
        assert item["title"] and item["expected"] and item["input"]
