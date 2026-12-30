# Interview preparation

## Twenty-minute walkthrough

Spend two minutes on the wasted visit problem, three on system architecture, four on the graph and extraction, three on RAG, three on PostgreSQL and scheduling, three on the live scenario, and two on limits and future work.

## Practice questions

| # | Question | Answer |
|---|---|---|
| 1 | What problem does it solve? | It confirms repair visits ahead of time and makes released slots useful. |
| 2 | What is simulated? | Customer calls and demo identities. The browser sends simulated replies. |
| 3 | Why LangGraph? | It makes routing, per-turn state, and the actual execution path observable. |
| 4 | How is it different from LangChain? | LangGraph runs the workflow. LangChain connects the model and its structured output. |
| 5 | Why three agents? | Greeting and intent, detail collection, and business decisions have different responsibilities. |
| 6 | What is graph state? | The shared typed data passed between workflow nodes. |
| 7 | How does conditional routing work? | A route function reads the state and selects one of the defined outgoing nodes. |
| 8 | Is every turn a new conversation? | A turn has its own run. Related turns reuse the conversation ID as the thread. |
| 9 | How do workflows terminate? | Each run reaches an end node. Further clarification is a new customer turn with a bounded counter. |
| 10 | Why structured output? | Dates, appliance types and intent can be validated before acting on them. |
| 11 | How are Hindi replies handled? | Mode-specific extraction reads the customer text and stores the validated language and fields. |
| 12 | What can deterministic mode demonstrate? | Reproducible known inputs, real routing and database writes without Gemini credentials. |
| 13 | What if the model fails? | The workflow uses its controlled error handling, and unresolved issues can go to an operator. |
| 14 | How is contradiction handled? | Unavailable attendance changes the validation path and requests a clear choice. |
| 15 | How is ambiguous time handled? | It asks for a supported precise slot before booking. |
| 16 | What happens on no answer? | The attempt is logged and the original appointment is preserved. |
| 17 | What happens when the customer opts out? | The preference blocks automatic contact. The existing slot remains booked. |
| 18 | Why use RAG? | It supplies service-policy evidence for an answer and makes missing evidence visible. |
| 19 | What does FAISS do? | It finds document vectors closest to the question vector. |
| 20 | What if the best match is irrelevant? | A relevance threshold can reject it and the workflow can hand the question off. |
| 21 | Why is exact repair price escalated? | The fictional documents have inspection prices and illustrative fees. A specific repair quote requires an operator. |
| 22 | Why PostgreSQL? | It provides ACID updates, relational constraints and booking concurrency controls. |
| 23 | Why MongoDB? | Flexible documents fit variable transcripts, extraction and graph run metadata. |
| 24 | How do you prevent a double booking? | PostgreSQL excludes overlaps for active appointment ranges of a technician. |
| 25 | What happens under simultaneous requests? | The constraint protects the database if two transactions race for the same technician and time. |
| 26 | How does reschedule failure behave? | The previous booking is retained when the proposed move fails. |
| 27 | How is a waitlist candidate ranked? | Eligibility comes first, then configured priority, preferences, and registration ordering. |
| 28 | Can an offer mark the customer confirmed? | The customer must explicitly accept the offer to book. |
| 29 | What is idempotency? | Replay of a protected operation with the same key yields the prior effect or result. |
| 30 | How is human handoff stored? | A PostgreSQL case records reason and status, and MongoDB can hold the related dialogue. |
| 31 | Is there a distributed transaction? | Each database commits separately. PostgreSQL is authoritative for scheduling. |
| 32 | What happens if MongoDB is down after scheduling? | The committed appointment stays valid. Transcript history can be incomplete. |
| 33 | What does LangSmith provide? | A remote trace of model or graph work when configuration and credentials allow it. |
| 34 | Was the model fine-tuned? | The JSONL contains ten fictional examples for a potential future training dataset. |
| 35 | How could a phone provider connect? | Adapt provider callbacks to the simulator’s validated response workflow and verify their signatures. |
| 36 | How would you scale the system? | Move conversation coordination to durable storage, run dedicated workers and monitor retries and contention. |
| 37 | What is the main limitation? | Simulated inputs and single-process graph checkpoints do not establish production speech or delivery reliability. |
| 38 | What would you show live? | First a valid reply, then a conflict or urgent report with saved decision and database evidence. |
