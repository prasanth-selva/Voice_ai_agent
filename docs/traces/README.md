# Trace evidence

Status: pending owner LangSmith credentials.

Use a dedicated fictional demo database. Set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT=repairflow-ai` in the backend environment and restart the API. Deterministic mode can trace graph execution without Gemini. Use `AI_MODE=live` only with authorized Gemini access.

For the success trace, use an unmodified demo appointment, answer the confirmation call and complete its required details. In LangSmith, find the confirmation run matching the simulator conversation ID. For a real model failure trace use a deliberately unavailable model identifier in a disposable live-mode instance, submit an extraction request, and inspect the failed model span and controlled application response. Restore the configured model afterward. Save the two actual run links here after verification.

