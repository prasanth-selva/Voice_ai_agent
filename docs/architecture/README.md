# Architecture and data model

```mermaid
flowchart LR
  UI[React workspaces and browser speech] --> API[FastAPI role scoped endpoints]
  API --> GRAPH[LangGraph confirmation and inbound graphs]
  GRAPH --> EX[LangChain Gemini or explicit deterministic extraction]
  GRAPH --> RAG[Markdown chunks and FAISS]
  GRAPH --> SQL[(PostgreSQL appointment transactions)]
  GRAPH --> MONGO[(MongoDB transcripts and runs)]
  SQL --> OUT[Notification outbox worker]
  GRAPH -. configured tracing .-> LS[LangSmith]
```

```mermaid
flowchart LR
  Context -->|start| Calling[Calling Agent]
  Context -->|reply| Parse[Parse response]
  Parse -->|danger| Handoff
  Parse -->|FAQ| RAG
  Parse -->|appointment intent| Validate[Validate intent]
  Validate -->|confirm or reschedule| Detail[Detail Collection Agent]
  Validate -->|cancel or no answer| Decision[Decision Agent]
  Detail -->|valid| Decision
  Detail -->|missing or contradictory| Clarify
  Clarify --> Reply
  Decision --> Transaction
  Transaction -->|cancelled| Waitlist
  Transaction -->|conflict| Clarify
  Transaction --> Reply
  Waitlist --> Reply
  RAG -->|unsupported| Handoff
  RAG -->|grounded answer| Reply
  Calling --> Reply
  Handoff --> Reply
```

The confirmation diagram summarizes the user-visible routes. To export the exact compiled topology, run from the backend with its environment installed:

```sh
uv run python -c 'from app.agents.runner import WorkflowRunner; print(WorkflowRunner().confirmation.get_graph().draw_mermaid())'
```

```mermaid
erDiagram
  USERS ||--o| CUSTOMERS : identifies
  USERS ||--o| TECHNICIANS : identifies
  CUSTOMERS ||--o{ REPAIR_REQUESTS : submits
  TECHNICIANS ||--o{ TECHNICIAN_AVAILABILITY : has
  TECHNICIANS ||--o{ TECHNICIAN_SKILLS : has
  REPAIR_REQUESTS ||--o{ APPOINTMENTS : schedules
  TECHNICIANS o|--o{ APPOINTMENTS : assigned
  APPOINTMENTS ||--o{ APPOINTMENT_STATUS_HISTORY : changes
  APPOINTMENTS ||--o{ CALL_ATTEMPTS : has
  CALL_ATTEMPTS ||--o{ CALL_RESPONSES : collects
  CUSTOMERS ||--o{ WAITING_LIST : joins
  WAITING_LIST ||--o{ WAITING_LIST_OFFERS : receives
  APPOINTMENTS o|--o{ HUMAN_HANDOFFS : escalates
```

MongoDB `conversations` and `agent_runs` share a conversation ID. Scheduling authority stays with the active PostgreSQL appointment range.
