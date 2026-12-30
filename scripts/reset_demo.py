#!/usr/bin/env python3
"""Reset the development demo data (refuses outside DEMO_MODE)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import close_databases, get_session_factory  # noqa: E402
from app.seed import reset_demo  # noqa: E402


async def main() -> None:
    summary = await reset_demo(get_session_factory())
    print(json.dumps(summary, indent=2, default=str))
    await close_databases()


if __name__ == "__main__":
    asyncio.run(main())
