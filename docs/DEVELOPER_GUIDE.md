# Developer guide

RepairFlow calls a fictional customer ahead of a repair visit. The customer can keep their appointment, give it up, or ask for a different time. The agent gathers information, while the scheduling service checks whether the proposed change can actually be made.

## Follow a request through the code

1. In `frontend/src/pages.tsx`, the simulator sends the selected appointment to `POST /api/calls/confirmations`. The backend creates a PostgreSQL call attempt. `POST /api/calls/{id}/answer` starts the conversation.
2. The call runner in `backend/app/agents/runner.py` invokes the compiled graph with its conversation ID as the LangGraph thread. The Calling Agent sends the greeting. The browser sends each reply to the same endpoint whether it came from a keypad, typed text, or speech converted to text.
3. The graph in `backend/app/agents/graph.py` routes replies through parsing, details validation, FAQ retrieval, or human handoff. For example, enter `1`, then `Actually, I will not be home.` The validated record reflects unavailable attendance and the agent asks whether to cancel or reschedule. The slot stays reserved.
4. `agents/extraction.py` returns structured data. Live mode asks Gemini through LangChain for a Pydantic-shaped result. Deterministic mode uses local extraction for reproducible demos. Both routes check dates, fixed time slots, intent and availability before any write. Hindi and mixed-language replies are supported by the extraction layer.
5. `rag/knowledge.py` chunks local Markdown, embeds the chunks, and retrieves relevant chunks from FAISS. An exact repair estimate goes to an operator. The knowledge base can support an inspection-fee answer with a source ID.
6. The Decision Agent transitions to `services/bookings.py` and `services/scheduling.py`. Those services check technician eligibility and run protected database updates. PostgreSQL rejects active technician slots that overlap. On cancellation, `services/waitlist.py` may create a pending offer for an eligible customer. The offer requires explicit acceptance.
7. The runner records replies, branch events and outcomes through `agents/store.py`. The frontend displays the reply and exposes the saved transcript and runs in Calls and Chat. LangSmith captures graph execution when tracing is explicitly configured.

## Where to read next

| Path | Responsibility |
|---|---|
| `frontend/src/App.tsx`, `auth/AuthContext.tsx` under `frontend/src` | Route selection, roles and session state |
| `frontend/src/api/client.ts` | HTTP, access token and API errors |
| `backend/app/main.py`, `app/api/` under `backend` | App lifespan and role-scoped API operations |
| `backend/app/agents/inbound.py` | Separate graph for customer-initiated assistant sessions and new bookings |
| `backend/app/schemas/requests.py` | API payload validation |
| `backend/app/models/entities.py` | SQLAlchemy models for business records |
| `backend/migrations/versions/0001_initial.py` | Tables, indexes and exclusion constraint |
| `backend/app/seed.py` | Fictional users, visits, technicians and waiting list |
| `backend/app/services/outbox.py`, `app/workers/outbox.py` under `backend` | Notification delivery and retries |
| `backend/app/services/scenarios.py` | Eight reproducible scenarios and database assertions |

## Technology in plain English

- **Agent and LLM.** An agent is a workflow role. An LLM interprets flexible customer language. It returns proposed fields for the workflow to validate.
- **LangChain and LangGraph.** LangChain connects Gemini and validates structured output. LangGraph executes nodes and chooses directed edges from shared state. The state records what the current turn knows, and branching controls which node acts next.
- **Embeddings, FAISS and RAG.** Embeddings turn chunks and queries into comparable numeric vectors. FAISS searches those vectors. Retrieval-augmented generation adds source text before producing an answer, which gives the answer evidence and a source to cite.
- **FastAPI and Pydantic.** FastAPI routes HTTP requests. Pydantic validates data at the API and AI boundaries.
- **PostgreSQL and transactions.** Relational tables link customer, visit, and technician. A transaction is a unit of change that commits or rolls back. A database constraint also protects against simultaneous writers.
- **MongoDB.** Conversation turns and agent runs are documents. Their shape can vary between a call, an FAQ turn, and a human handoff.
- **Idempotency, outbox and webhooks.** Relevant booking mutations accept a replay key. The SQL notification outbox records delivery work durably. A proposed booking-platform webhook would send signed event notifications to RepairFlow.
- **LangSmith and Docker.** LangSmith offers remote traces with credentials. Docker supplies reproducible environments for the application and both databases.

## Follow a new repair

Start at the [browser journey](../frontend/browser-tests/journey.spec.ts). Read each user action beside its assertion. The customer starts in the assistant. The inbound graph keeps the original fault while collecting a date, slot and address. The booking service writes the appointment and queues notifications. The confirmation graph checks attendance. Open a second browser profile as the assigned technician to advance the job. The customer timeline refreshes on server-sent events. Compare the history with the [database example](evidence/journey.json).

## Design system

Use the Inter variable font and semantic colors defined at the top of [styles.css](../frontend/src/styles.css). Ink and muted text carry hierarchy, a blue action identifies the primary step and status labels pair color with words. Reuse [shared controls](../frontend/src/components/ui.tsx) for tables, empty states and details. Use the [layout](../frontend/src/components/Layout.tsx) for desktop navigation, mobile destinations and account actions. Test the dialog, keyboard focus and narrow layout before adding new actions. List search and pagination operate on records loaded into the browser.

## Resume summary

Built a React and FastAPI repair coordination demo with LangGraph, FAISS, PostgreSQL scheduling constraints, MongoDB transcripts and event-driven job tracking. Verified eight assignment scenarios and a three-role browser journey. Reduced compressed application JavaScript from 209 to 102 kB.
