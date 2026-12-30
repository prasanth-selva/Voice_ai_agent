# Reproduce the checks

Use the [root setup and disposable test database commands](../../README.md#manual-runtime-and-tests). The API tests reset both test databases. Run the browser and scenario suites on a separate, seeded development instance with deterministic AI, simulated calls and external delivery disabled.

| Run | Evidence |
|---|---|
| Python, 39 passed | [pytest](../evidence/backend.txt) and [runtime checks](../evidence/runtime.txt) |
| Eight mandatory cases, all passed | [runner](../evidence/scenarios.txt) and [inputs, expectations, decisions, graph paths and database results](scenario-run.json) |
| TypeScript, lint, 1 Vitest test and production build | [frontend](../evidence/frontend.txt) |
| Three Chromium tests, all passed | [Playwright](../evidence/browser.txt) and [SQL and MongoDB retest](../evidence/retest.json) |
| Screens and accessibility | [capture index](../evidence/README.md) and [width checks](../evidence/viewports.txt) |

With the development database URLs exported in a separate terminal and the backend virtual environment active, run from the repository root.

```sh
python scripts/run_scenarios.py
cd frontend
export REPAIRFLOW_BROWSER_URL=http://localhost:5173
npx playwright install chromium
npx playwright test
# Optional capture on the same dedicated demo instance
NODE_PATH="$PWD/node_modules" node ../docs/evidence/capture.cjs after
cd ..
# Use the reference printed by the journey test
python scripts/verify_journey.py RF-XXXXXXXX
```

Set `REPAIRFLOW_EVIDENCE=1` for Playwright to overwrite the eight journey stills. The screenshot sweep also replaces files. Use a fresh seed to reproduce the initial counts. The scenario runner adds synthetic records. Run after business midnight only with a new seed if you need tomorrow's original schedule.

For the API benchmark, run Uvicorn at 127.0.0.1 port 18141 and execute `python docs/evidence/rfbench.py`. For retrieval and extraction run `PYTHONPATH=backend python docs/evidence/local_ai.py` in deterministic mode. For the production preview run `REPAIRFLOW_API_TARGET=http://127.0.0.1:18141 npx vite preview --host 127.0.0.1 --port 15142` from frontend after building. In another frontend terminal run `NODE_PATH="$PWD/node_modules" node ../docs/evidence/routes.cjs`. The capture tools support a custom Chromium executable through `REPAIRFLOW_CHROMIUM`.

[Engineering report and limitations](../ENGINEERING_REPORT.md)
