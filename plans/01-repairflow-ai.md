# RepairFlow AI implementation plan

## Primary goal

Deliver a reproducible, submission-ready RepairFlow AI application where an evaluator can run the eight required scenarios, inspect real graph execution and database effects, and understand every scheduling decision from the UI and documentation.

## Phase 0: Documentation discovery

**How this serves the primary goal:** It prevents fragile or invented integrations from undermining the demo.

Document the allowed current APIs and pins for LangGraph `StateGraph`, Gemini structured output, FAISS, FastAPI lifespan/dependencies, SQLAlchemy async sessions, PostgreSQL exclusion constraints, PyMongo `AsyncMongoClient`, Vite/Tailwind, browser speech, and test tooling. Sources are the official LangChain, LangGraph, LangSmith, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, MongoDB, Docker, React, Vite, Tailwind, Recharts, MDN, Vitest, and Playwright documentation recorded in the discovery reports.

Verification: dependency installation/import smoke tests and container builds. Guards: no deprecated Motor, legacy SQLAlchemy query API, pretend LangGraph, silent mock fallback, or application-only overlap checks.

## Phase 1: Monorepo and infrastructure

**How this serves the primary goal:** It gives reviewers one reproducible command to start the full system.

Create the required monorepo, Python 3.12 backend, React/TypeScript/Vite frontend, Compose services with readiness health checks, environment example, secret-safe ignore rules, and CI. Pin dependencies and label deterministic versus live AI modes.

Verification: Compose config validation, backend imports, frontend install/typecheck. Guards: no secrets, floating critical dependencies, or readiness assumptions based only on startup order.

## Phase 2: Data model, migrations, and deterministic seed

**How this serves the primary goal:** It establishes the exact ten visits, three technicians, and four waiting customers on which every demo claim depends.

Implement typed SQLAlchemy entities, explicit Alembic migration including `btree_gist` and the active-slot overlap exclusion constraint, Mongo indexes, a dynamic-tomorrow deterministic seed, and a development-only safe reset. Make PostgreSQL authoritative and document Mongo retry/outbox recovery.

Verification: migrate, seed, assert counts, execute the schedule SQL, inspect a Mongo document, and prove overlapping inserts fail. Guards: no production auto-reset, no dual-database atomicity claim, no delete-before-reschedule.

## Phase 3: Agent graph, extraction, RAG, and scheduling

**How this serves the primary goal:** It implements the assignment's scored intelligence and safety behavior rather than a UI simulation.

Create the typed graph state and actual `StateGraph` nodes for validation, calling, detail collection, FAQ retrieval, decision, allocation, persistence, and handoff. Add multi-turn thread state, bounded retries, execution events, Pydantic validation, live Gemini structured extraction, explicit deterministic demo extraction, local deterministic embeddings plus optional Gemini embeddings, FAISS retrieval, and transactional scheduling/wait-list services.

Verification: graph topology export, routing/unit tests, eight scenario assertions, Hindi/mixed input, supported/unsupported RAG, cancellation allocation, rollback, idempotency, and overlap concurrency. Guards: LLM never directly mutates bookings, no invented times or costs, no unsafe urgent advice, no keyword-only live extraction.

## Phase 4: FastAPI application

**How this serves the primary goal:** It exposes one typed workflow used identically by text, voice, tests, and the dashboard.

Implement lifespan-managed database resources, consistent sanitized errors, CORS, request limits, health/dashboard/resource endpoints, conversation/message/no-answer/events endpoints, handoff resolution, knowledge retrieval, scenario runner, and protected demo reset.

Verification: OpenAPI generation, API unit/integration tests, idempotency checks, and health behavior with degraded dependencies. Guards: no raw configuration or secrets, arbitrary model SQL, or unprotected reset outside demo mode.

## Phase 5: Operations dashboard and voice simulator

**How this serves the primary goal:** It makes all required workflows demonstrable in a professional three-minute walkthrough.

Build the responsive application shell and pages for overview, simulator, schedule, customers, waiting list, handoffs, graph workflow, scenario lab, knowledge base, and limited system information. Add user-initiated browser speech with visible listening state and typed fallback, data refresh, JSON/event inspectors, real pass/fail assertions, accessible controls, and restrained enterprise styling.

Verification: TypeScript, lint, Vitest, production build, Playwright critical flows, axe scan, and desktop/mobile inspection. Guards: no placeholder buttons, fabricated analytics, automatic microphone activation, or claims of telephony.

## Phase 6: Documentation and submission artifacts

**How this serves the primary goal:** It lets the developer submit and explain the implementation accurately in a technical interview.

Create README, Mermaid diagrams, one-page integration design source and print-ready output when tooling allows, exactly ten validated JSONL examples, test reports, trace instructions/status, demo script/storyboard/checklist, developer guide, 35+ interview Q&A, and final submission checklist with honest pending states.

Verification: link/file audit, JSONL validator, diagram syntax/render checks, page-count check, and artifact consistency against implemented routes/modules. Guards: no fabricated traces, screenshots, video, URLs, results, or implemented-integration claims.

## Phase 7: End-to-end verification

**How this serves the primary goal:** It provides evidence that the submission works as a coherent system, not merely as isolated files.

Build and start Compose, migrate and seed, run backend/frontend/browser suites, execute all eight scenarios, verify PostgreSQL and Mongo queries, inspect graph events and RAG sources, run dependency/security checks, and capture actual reports/screenshots where possible. Live Gemini and LangSmith checks run only when credentials exist.

Verification: store timestamped command outputs and truthful pass/fail summaries under `docs/test-results`; perform a final requirement matrix and dirty-tree audit. Guards: never convert unavailable credentials into a passing claim and never conceal failures.
