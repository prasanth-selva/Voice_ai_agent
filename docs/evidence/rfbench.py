import asyncio
import statistics
import time

import httpx


async def run():
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:18141/api/", timeout=30
    ) as c:
        c.headers["Authorization"] = (
            "Bearer "
            + (
                await c.post(
                    "auth/login",
                    json=dict(email="admin@repairflow.dev", password="RepairFlow@123"),
                )
            ).json()["access_token"]
        )

        async def request(path):
            t = time.perf_counter()
            r = await c.get(path)
            r.raise_for_status()
            return (time.perf_counter() - t) * 1000

        for path in ["admin/overview", "admin/schedule", "admin/appointments"]:
            await request(path)
            times = []
            for i in range(5):
                times.extend(await asyncio.gather(*(request(path) for j in range(4))))
            print(path, round(statistics.median(times), 1), round(sorted(times)[18], 1))


asyncio.run(run())
