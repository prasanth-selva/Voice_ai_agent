# RepairFlow AI

RepairFlow coordinates fictional appliance repair visits. Its text and browser voice simulator collects customer replies, records the choices the agent made, and checks technician availability before changing an appointment. Cancellation can open a waitlist offer that the next customer must explicitly accept.

[Engineering report and acceptance gates](docs/ENGINEERING_REPORT.md) · [Before and after](docs/evidence/README.md) · [Three-minute demo](docs/demo/refined/repairflow-demo.mp4)

## Run locally

Requirements are Docker and Docker Compose. Work from the repository root. For a fresh checkout, Compose supplies development defaults. If port 5432 is already occupied, select another host port as shown below. For custom configuration, copy `.env.example` to `.env` if you do not already have one.

```sh
POSTGRES_PORT=55432 docker compose up --build -d --wait
docker compose logs backend
```

Use a free host port if 55432 is also occupied. Open <http://localhost:5173>. Backend OpenAPI is at <http://localhost:8000/api/docs>. Compose runs Alembic before starting the backend. An empty development database is seeded automatically, including ten appointments for tomorrow in the business timezone, three technicians, and four waitlist entries.

The fictional accounts use `RepairFlow@123` in the development seed:

| Workspace | Account |
|---|---|
| Operations | `admin@repairflow.dev` |
| Customer with a tomorrow appointment | `customer02@repairflow.dev` |
| Technician | `technician1@repairflow.dev` |

Sign in as a customer, open **Bookings**, select an appointment and start the simulator. The keypad accepts 1, 2, or 3. Typed responses use the same backend. For speech, choose English or Hindi and explicitly enable the microphone. Browser recognition may send audio to a browser-managed service and availability varies. The demo runs simulated calls.

Sign in as the operator for the schedule, escalation queue, knowledge base, saved MongoDB transcripts, and scenario lab. Scenario runs add synthetic records. To reset a dedicated demo database, send the configured reset token as JSON `{"token":"…"}` to `POST /api/admin/demo/reset` with the operator’s bearer token. Reset deletes the demo records in both configured databases.

[Operations screenshot](docs/evidence/after/admin-1440.png) · [Simulator screenshot](docs/evidence/after/voice.png) · [Schedule screenshot](docs/evidence/after/admin-appointments-1440.png)

## Architecture

React, TypeScript, Vite, Tailwind, Lucide and locally bundled Inter provide the UI. FastAPI handles role-scoped requests. LangGraph runs the confirmation and inbound-assistant workflows. LangChain provides Gemini structured extraction in live mode, Pydantic validates it, and FAISS indexes fictional service documents. PostgreSQL is the authoritative store for appointments, scheduling, responses and human cases. MongoDB stores variable-shape transcripts and graph run documents. Alembic manages the relational schema.

The appointment exclusion constraint prevents concurrent overlapping bookings for a technician. The service also checks skills, availability, and slot compatibility. The waitlist ranks eligible entries deterministically and requires offer acceptance. No route optimization is claimed.

PostgreSQL and MongoDB have separate commits. A successful booking remains valid if the transcript write fails. Compare PostgreSQL audit, call-response, and handoff records when diagnosing missing MongoDB history. The notification outbox retries notification delivery; MongoDB transcript writes are best-effort.

```sql
SELECT t.display_name AS technician, a.reference, a.status,
       a.slot_start AT TIME ZONE 'Asia/Kolkata' AS local_start,
       a.slot_end AT TIME ZONE 'Asia/Kolkata' AS local_end
FROM appointments AS a
JOIN technicians AS t ON t.id = a.technician_id
WHERE (a.slot_start AT TIME ZONE 'Asia/Kolkata')::date =
      (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
  AND a.status <> 'cancelled'
ORDER BY t.display_name, a.slot_start;
```

Run the SQL with `docker compose exec postgres psql -U repairflow -d repairflow`. Use the configured timezone in both expressions if you changed it. In MongoDB use `db.conversations.find({escalated: true}, {conversation_id: 1, status: 1, messages: 1})` in the configured database.

## Manual runtime and tests

Use Python 3.12 with uv, and Node 22 or newer. Start the databases, then set `DATABASE_URL` and `MONGODB_URL` to their published loopback ports for the host backend. Keep Redis disabled using `REDIS_URL=` if running the inline notification worker.

```sh
cd backend
uv sync --frozen --extra dev
uv run alembic upgrade head
uv run python ../scripts/seed.py
uv run uvicorn app.main:app --port 8000
```

In another terminal run `cd frontend && npm ci && npm run dev`. Vite proxies `/api` to localhost:8000.

Use disposable databases for integration tests. Both database names must be `repairflow_test`; PostgreSQL and MongoDB are reset by the test fixture.

```sh
# At the repository root
POSTGRES_DB=repairflow_test POSTGRES_PORT=55480 MONGODB_PORT=27080 \
  docker compose --env-file /dev/null -p repairflow-test up -d --wait postgres mongodb
export APP_ENV=test DEMO_MODE=true AI_MODE=deterministic REDIS_URL=
export DATABASE_URL=postgresql+asyncpg://repairflow:repairflow-local-only@127.0.0.1:55480/repairflow_test
export MONGODB_URL='mongodb://repairflow:repairflow-local-only@127.0.0.1:27080/?authSource=admin'
export MONGODB_DATABASE=repairflow_test
cd backend
uv run alembic upgrade head
uv run ruff check app tests
uv run pytest -q
cd ../frontend
npm ci
npm run typecheck && npm run lint && npm test && npm run build
```

With a seeded deterministic development stack running, install Chromium using `npx playwright install chromium` and run `npx playwright test` from `frontend`. Set `REPAIRFLOW_BROWSER_URL` if the frontend uses a different port. Use a disposable development seed. Browser tests create a customer, book and complete a job, submit feedback and add simulated calls. See the [reproduction guide](docs/test-results/README.md).

## AI configuration and submission evidence

`AI_MODE=deterministic` is the default local simulation. Set `AI_MODE=live`, `GOOGLE_API_KEY`, and `AI_MODEL` to enable Gemini. `EMBEDDING_MODE=gemini` is a separate opt-in. An exact appliance repair quote is outside the fictional service knowledge base and goes to an operator. The ten schema-aligned JSONL examples in [data/training](data/training/detail_extraction.jsonl) are fictional samples for possible future use.

- [Scenario evidence](docs/test-results/scenario-run.json) and [verification notes](docs/test-results/README.md)
- [Architecture](docs/architecture/README.md) and [external integration design](docs/integration/README.md)
- [Developer guide](docs/DEVELOPER_GUIDE.md) and [interview preparation](docs/INTERVIEW_PREPARATION.md)
- [Silent demo recording](docs/demo/refined/repairflow-demo.mp4), [demo instructions](docs/demo/README.md), and [LangSmith status](docs/traces/README.md)
- [Submission checklist](docs/SUBMISSION_CHECKLIST.md)
