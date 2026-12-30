"""Small offline-only benchmark. Run from root with PYTHONPATH=backend."""

import statistics
import time

from app.agents.extraction import parse_deterministic
from app.core.config import settings
from app.rag.knowledge import knowledge_index

assert settings.embedding_mode == settings.ai_mode == "deterministic"
knowledge_index.build(persist=False)
for fn, message in (
    (parse_deterministic, "Actually, I will not be home."),
    (knowledge_index.search, "What are your working hours?"),
):
    fn(message)
    times = []
    for _ in range(100):
        start = time.perf_counter()
        fn(message)
        times.append((time.perf_counter() - start) * 1000)
    print(
        fn.__name__,
        "ms median/p95",
        round(statistics.median(times), 3),
        round(sorted(times)[94], 3),
    )
