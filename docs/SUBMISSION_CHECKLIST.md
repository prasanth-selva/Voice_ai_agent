# Submission checklist

| Item | Status |
|---|---|
| Backend, migrations, seed, and local dashboard | Implemented |
| Eight official scenarios using deterministic extraction | Verified against PostgreSQL and MongoDB |
| Database queries | Verified with ten tomorrow visits and persisted escalation documents |
| Node build and unit test | Verified |
| Playwright operator workflow and mobile axe scan | Verified |
| Fictional JSONL examples | Ten validated examples |
| Architecture, one-page integration design and study guide | Included |
| Live Gemini and LangSmith traces | Pending owner credentials |
| Local silent demo recording | Included, 3:00 at 1440 × 900 |
| Narration and submission upload | Script included, upload pending owner action |

See the [engineering report](ENGINEERING_REPORT.md) for verified scope. Two real LangSmith links remain required before submission.

Known limitations include process-local LangGraph checkpoints, best-effort MongoDB transcript delivery, browser-dependent speech, and fixed one-hour scheduling windows. The operator data views expose detailed JSON for inspection. Telephony and the external booking platform require their own integration testing before operational use.
