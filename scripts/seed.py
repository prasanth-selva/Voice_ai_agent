#!/usr/bin/env python3
"""Seed deterministic synthetic demo data (10 visits tomorrow, 3 technicians,
4 waiting-list customers, demo accounts, knowledge base index)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agents import store  # noqa: E402
from app.core.db import close_databases, get_session_factory  # noqa: E402
from app.seed import seed_all  # noqa: E402


async def main() -> None:
    factory = get_session_factory()
    try:
        await store.ensure_indexes()
    except Exception as exc:  # noqa: BLE001
        print(f"warning: mongo indexes skipped: {exc}", file=sys.stderr)
    summary = await seed_all(factory)
    print(json.dumps(summary, indent=2, default=str))
    await close_databases()


if __name__ == "__main__":
    asyncio.run(main())
