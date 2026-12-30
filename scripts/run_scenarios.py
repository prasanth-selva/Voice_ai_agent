#!/usr/bin/env python3
"""Run the eight mandatory edge-case scenarios against the real backend stack."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import close_databases  # noqa: E402
from app.services import scenarios  # noqa: E402


async def main() -> None:
    results = []
    for scenario in scenarios.SCENARIOS:
        result = await scenarios.run_scenario(scenario["id"])
        results.append(result)
        status = "PASS" if result["passed"] else "FAIL"
        print(f"[{status}] {result['title']} ({result['duration_ms']} ms)")
        if not result["passed"]:
            print(json.dumps(result["actual"], indent=2, default=str)[:2000])
    await close_databases()
    passed = sum(1 for r in results if r["passed"])
    print(f"\n{passed}/{len(results)} scenarios passed")
    out_dir = ROOT / "docs" / "test-results"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "scenario-run.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
