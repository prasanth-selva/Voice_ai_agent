# RepairFlow AI engineering report

**29 December 2026 · Local review with fictional records**

The assignment's permitted text simulation completed all eight required cases. A customer created a repair, the assigned technician finished it, and the customer rated it in a second browser session. The current build is suitable for a guided local portfolio demo. **Submission remains blocked by two missing LangSmith links.** External delivery and production operation have separate requirements.

[Before and after](evidence/README.md) · [Three-minute video](demo/refined/repairflow-demo.mp4) · [Test reproduction](test-results/README.md) · [Developer walkthrough](DEVELOPER_GUIDE.md) · [Interview preparation](INTERVIEW_PREPARATION.md)

## Acceptance gates

| Gate | Status | Evidence and limits |
|---|---|---|
| 1 Startup | VERIFIED | Fresh database containers, Alembic through 0002, host API and Vite, [readiness](evidence/runtime.txt). Redis disabled for inline mode. |
| 2 Consistency | VERIFIED | [50 baseline captures and 224 revised screens](evidence/README.md). Visual review sampled desktop and mobile states. |
| 3 Customer through technician | VERIFIED | [Playwright](evidence/browser.txt) and [persisted results](evidence/retest.json). |
| 4 Assignment | BLOCKED BY EXTERNAL REQUIREMENTS | [8/8 local cases](evidence/scenarios.txt), outstanding [LangSmith traces](traces/README.md). |
| 5 Persistence and concurrency | VERIFIED | [API tests](../backend/tests/test_api.py) cover overlapping appointments, simultaneous confirmation and offer acceptance, expiry and replay. Scope limited to tested races. |
| 6 Authentication and authorization | VERIFIED | Normal role, ownership and login regression checks in the API suite. See defensive review below. |
| 7 AI and retrieval | VERIFIED | Deterministic graphs, local FAISS and [controlled provider responses](../backend/tests/test_integrations.py). Live quality unmeasured. |
| 8 Notification processing | VERIFIED | In-app notifications persisted, simulated Telegram retries and [local Redis worker restart](evidence/worker.txt). |
| 9 Responsive layout and accessibility | VERIFIED | [216 width checks](evidence/viewports.txt) and 54 automated axe route checks plus journey states. Limited to tested Chromium views. |
| 10 Regression | VERIFIED | [39 Python](evidence/backend.txt), [1 Vitest](evidence/frontend.txt) and [3 Playwright](evidence/browser.txt) passed. Scenario runner reported separately. |
| 11 Production frontend build | VERIFIED | TypeScript, ESLint, Vite and local [production preview](evidence/routes.txt). [All three browser tests](evidence/preview-tests.txt) passed again on the built application with [database verification](evidence/preview-journey.json). Full production infrastructure remains unverified. |
| 12 Documentation and demo | VERIFIED | [Setup](../README.md), [diagram](architecture/README.md), [one-page design](integration/one-page.pdf), [script](demo/demo-script.md), [media checks](evidence/media.txt). |

## What changed

The earlier interface split related decisions across screens. The new operations overview separates date-based work from overall outcomes. The schedule groups technician availability, day and week views, and appointment actions. Tables have search, status filters where applicable, sorting and local pagination. Shared details panels keep the current list visible. Escalations support ownership, notes, resolution and reopening. Operators can inspect saved messages, graph runs and notification outcomes.

Customers choose an appliance, review details and available times, confirm through a keypad or reply, follow status history and submit feedback. The technician view emphasizes the next job action, notes and exceptions. Compact navigation, mobile destinations, focusable conversation history, labeled tables and text status cues use the same [design system](DEVELOPER_GUIDE.md#design-system).

| Initial problem | Change and verification |
|---|---|
| A date could overwrite the original fault. “Metro station” could match the abbreviation RO. | Preserve collected details across turns and narrow appliance matching. The [saved visit](evidence/journey.json) retains the washing machine leak. |
| Chat creation and consent differed from the normal booking path. | Share booking logic and audit writes. Opt-out suppresses pending invitations. Test chat opt-out and case 8. |
| Ambiguous attendance and invalid model responses could mislead routing. | Check contradictions, urgency and consent, bound fallback attempts and surface provider errors. Test invalid schema, timeout, connection error and simulated 429. |
| Hash similarity selected the wrong hours and matched unrelated science questions. | Require lexical evidence in deterministic retrieval and rerank headings. Test inspection fee, hours, unsupported model quote and unrelated input. |
| Slot changes, stale job actions and duplicate offer claims needed stronger coordination. | Lock contested records, reject closed transitions and keep the database exclusion constraint. Test rescheduling, cancellation replay, expiry and two competing accepts. |
| Delivery failures risked losing local alerts or repeating them. | Preserve the in-app row, persist bounded retry state, scope link commands to private chats and handle callbacks. Test link reuse, expiry, actions and five unsuccessful sends. |
| Large client bundle and repeated appointment lookups. | Remove chart imports from the render path, batch related rows and constrain date queries. Measurements below. |

## Assignment and data evidence

Reviewed the original three-page Shramii assignment PDF. It permits text simulation and requires mock data. The [graph and schema](architecture/README.md), [ten examples](../data/training/detail_extraction.jsonl), [schema test](../backend/tests/test_training_data.py), [schedule](evidence/schedule.html), [handoff query](evidence/handoff.html) and [integration design](integration/README.md) cover the supporting material. The seed has ten visits tomorrow, three technicians and four waiting customers.

The [scenario JSON](test-results/scenario-run.json) contains each input, expectation, replies, executed nodes, decision summaries and database snapshots. The following decisions passed against the expected outcome.

| Input | Observed outcome and reason |
|---|---|
| 7 repeated | Two clarifications then handoff for invalid input. Responses retained. |
| No answer | Pending visit preserved and a later retry scheduled because attendance was unknown. |
| 1 then “Actually, I will not be home.” | Contradiction raised a clarification. Only a subsequent explicit cancellation released the booking. |
| “Come sometime after lunch, maybe.” | Offered valid slots and escalated repeated ambiguity. No precise time was inferred. |
| Full slot | Graph and booking service rejected unavailable capacity, preserved the original and offered alternatives. Zero overlaps. |
| Burning smell | Safety guidance and urgent handoff. Visit preserved. |
| Exact repair cost | Searched the FAQ and escalated because no quote was supported. |
| “Do not call me again.” | Recorded opt-out and suppressed further automated calls while retaining the visit. |

The [first journey](evidence/journey.json) and [repeat](evidence/retest.json) link two MongoDB conversation documents and nine runs per booking to the confirmed call. The repeat, RF-D7FA8668, shows acknowledgement, travel, arrival, work and completion by Ravi Kumar. Six audit entries, five-star feedback, eight outbox records and seven linked in-app rows were present. The confirmation invitation was already inactive. The browser observed updates without a manual refresh. Tomorrow's schedule grouped 3, 4 and 3 visits with zero active overlaps.

In the separate API suite, cancelling RF-1013 twice with the same key returned the same result. The candidate initially had no new appointment. Acceptance persisted the released interval, a technician and both offer and acceptance notifications. Concurrent claims returned 200 and 409. A clock-controlled expiry rejected late acceptance. A separate check retained the cancellation reason. These checks use real disposable databases.

## Performance

Intel Core i3-1115G4, 15 GiB RAM, shared Linux host, Uvicorn loopback, comparable fresh seeds, deterministic AI. The [HTTPX script](evidence/rfbench.py) warms each endpoint then measures five batches of four concurrent requests. Values are median / nearest-rank p95 milliseconds from [before](evidence/prebench) and [after](evidence/final-benchmark.txt).

| Endpoint | Before | After |
|---|---:|---:|
| Overview | 202.1 / 249.2 | 102.7 / 267.5 |
| Schedule | 72.9 / 200.1 | 38.3 / 104.1 |
| Appointments | 149.1 / 233.8 | 33.8 / 45.0 |

The overview median improved, but p95 increased 18.3 ms. The sample is too small for a capacity prediction. [Initial JS](evidence/rfbase) fell from 703.66 to 324.41 kB, gzip 208.63 to 101.84 kB. [Final CSS](evidence/frontend.txt) was 27.43 kB plus a 49.08 kB font. One headless preview navigation each showed first contentful paint at 532, 168 and 152 ms for landing, overview and schedule. Two-second observation windows showed layout shift sums below 0.011 and no repeated initial API paths. These are local samples. React render counts, pool saturation and individual SQL plans were not profiled.

[100 warm local iterations](evidence/local_ai.txt) measured median extraction 0.141 ms and retrieval 0.826 ms with zero remote model calls. [Worker results](evidence/worker.txt) show an empty warm task in 0.162 s and a queued task completing after restart in 5.45 s. This measures queue wait including startup. Actual provider latency, tokens, microphone turn times and sustained populated queue throughput remain unknown.

## Defensive controls and operational limits

The [auth endpoints](../backend/app/api/auth.py) use Argon2 password verification, expiring tokens, a login limiter and an HTTP-only cookie. API dependencies enforce role and resource ownership. Development services bind to loopback. Production settings reject demo defaults. Private Telegram linking now uses an expiring single-use code. Call preferences are applied when booking and suppress pending call invitations. The local tests cover ordinary role boundaries and synthetic records. No vulnerability discovery, penetration testing or dependency vulnerability scanning was performed. The [package check](evidence/runtime.txt) verifies Python dependency compatibility only.

Before shared use, address browser bearer-token storage, server-side revocation, process-local rate limiting, secret rotation, TLS, CORS and data retention. Provider callback validation still needs provider-backed testing. PostgreSQL owns appointment transactions and the outbox. MongoDB keeps flexible turn history and run documents. Separate commits can diverge during outages. Chat storage failure is tested, but cross-store reconciliation and durable distributed checkpoints remain open. Process-local graph checkpoints can lose transient state. Persisted fields support partial recovery. Delivery retries cannot guarantee exactly once after an external send. Worker restart used an orderly stop with an empty outbox. Abrupt failures, multi-worker scale and every daily capacity race remain unverified.

Other limits include fixed appointment windows, client-side filtering of loaded pages, a large shared pages module and a single main JS bundle. Tracking displays job states without GPS. Automated checks do not establish full accessibility conformance. Physical devices, assistive technology, all browsers and every control combination were outside the verified sample.

## Startup and integrations

From a clean checkout with Docker Compose and the default local settings, run the following at the repository root. Use free host ports. Compose loads an existing .env, so keep provider keys empty for this simulation and verify database targets before starting. The [environment template](../.env.example) lists supported settings.

```sh
POSTGRES_PORT=55432 docker compose up --build -d --wait
curl -fsS http://localhost:8000/api/health/ready
```

Open [localhost](http://localhost:5173). Use admin@repairflow.dev for dispatch, customer02@repairflow.dev for a seeded booking or technician1@repairflow.dev for field work. The fictional seed password is `RepairFlow@123`. For a fresh customer, register and choose Request repair. Use a second profile for the assigned technician. See [host setup](../README.md#manual-runtime-and-tests) for the locally exercised split runtime.

No real customers, paid API calls or live provider connections were used. Configure only an approved test tenant with synthetic data. Restart the backend after environment changes. Keep secrets out of client variables, screenshots and logs.

| Service | Status | Local evidence and enablement |
|---|---|---|
| Gemini and embeddings | BLOCKED BY EXTERNAL REQUIREMENTS | No key or live connection. LangChain structured output exercised via mocks. Supply GOOGLE_API_KEY, AI_MODE=live and AI_MODEL. For embeddings set EMBEDDING_MODE=gemini and EMBEDDING_MODEL, then rebuild the knowledge index. |
| LangSmith | BLOCKED BY EXTERNAL REQUIREMENTS | Tracing disabled. Set LANGSMITH_TRACING=true, LANGSMITH_API_KEY and LANGSMITH_PROJECT. Follow [trace instructions](traces/README.md) for one successful and one failed run. Local run IDs cannot satisfy this requirement. |
| Telegram | BLOCKED BY EXTERNAL REQUIREMENTS | No live bot. Test doubles exercised private linking, callbacks and bounded failures. Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET. Configure the test bot webhook at the approved HTTPS origin plus /api/telegram/webhook with that secret token. Generate a link in the technician profile and send its /start command in a private chat. Verify assignment and acknowledgement. |
| Browser speech recognition | IMPLEMENTED BUT UNVERIFIED | Text flow passed. On localhost or HTTPS select English or Hindi, grant microphone access and try a synthetic response in a supported browser. Browser speech may use remote processing. |
| Browser speech synthesis | IMPLEMENTED BUT UNVERIFIED | Select playback in the simulator with an installed language voice and an audio output device. No audible playback assertion. |
| LiveKit | NOT IMPLEMENTED | LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET expose configuration status only. The app still needs a room, token and audio pipeline. |
| Twilio | BLOCKED BY EXTERNAL REQUIREMENTS | No live call. In an authorized isolated environment set DEMO_MODE=false, CALLING_MODE=telephone, BACKEND_PUBLIC_URL to the HTTPS origin, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_PHONE_NUMBER. The adapter uses /api/calls/twilio/voice, /respond and /status under the same Twilio prefix. Use a consented test number only. |
| Exotel | BLOCKED BY EXTERNAL REQUIREMENTS | Outbound and status adapter only. Use the telephone settings above with EXOTEL_ACCOUNT_SID, EXOTEL_API_KEY and EXOTEL_API_TOKEN in place of Twilio settings. Configure the tenant voice flow and caller ID and validate /api/calls/exotel/status with the provider before use. No complete interactive Exotel flow was verified. |

## Change inventory and handoff

The checkout had no tracked comparison baseline. This inventory groups the edited source and evidence by directory.

- Frontend — package files, public/washer.svg, src/App.tsx, pages.tsx, styles.css, api/client.ts, auth and events contexts and hooks, components/Layout.tsx, ui.tsx and status.ts. Browser tests cover the journey, workflows and recording.
- Backend app — agents/extraction, graph, inbound, runner and store, api/admin, calls, customer, deps, serializers and technician, integrations/telegram, rag/knowledge, services/jobs, notifications, scenarios, scheduling and waitlist, workers/celery_app. Tests include test_api.py and test_integrations.py.
- Verification and docs — scripts/verify_journey.py, .env.example, README, developer guide, submission checklist, demo, test-results, evidence and this report.

The portfolio demo is ready for local presentation with the documented limits. The assignment still needs the two authorized traces. The recording is silent, with a separate narration script. No public deployment, repository push or submission occurred.
