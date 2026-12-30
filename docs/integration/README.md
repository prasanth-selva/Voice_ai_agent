# RepairFlow AI and an existing booking platform

This proposed integration uses the implemented RepairFlow workflow and databases. The external booking platform and its scheduling APIs are design-only.

```mermaid
flowchart LR
  B[Existing booking platform] <--> R[RepairFlow API]
  R --> T[Telephony provider]
  T -->|signed webhook| R
  R --> G[LangGraph calling, detail and decision]
  G --> K[FAISS RAG and Gemini]
  G --> P[(PostgreSQL)]
  G --> M[(MongoDB)]
  G --> H[Human operator]
  R <--> S[Existing technician scheduler]
```

| Proposed operation | Interface |
|---|---|
| Fetch bookings | Platform `GET /bookings?date=…` with stable booking ID and version |
| Start contact | RepairFlow `POST /calls` with booking ID and an idempotency key |
| Process response | Provider `POST /webhooks/call-events` with signed event ID |
| Check availability | Scheduler `GET /availability` for time, duration and appliance |
| Update booking | Platform `PATCH /bookings/{id}` with the expected version |
| Cancel booking | Platform `POST /bookings/{id}/cancel` with customer intent and idempotency key |
| Notify operator | RepairFlow sends a case ID, reason, priority and conversation reference |

Reject invalid signatures before accepting webhooks. Persist each provider event ID once and acknowledge only after durable acceptance. An unanswered call creates a follow-up and preserves the appointment. Retry transient provider or database errors with bounded backoff. Route persistent failures, urgent reports, and model output that fails validation to the operator. Preserve the original appointment if the scheduler reports a conflict or the platform rejects a stale booking version. PostgreSQL records decisions. MongoDB conversation history can be reconciled separately when a write fails.

[One-page PDF](one-page.pdf) · [Print-ready HTML](one-page.html)
