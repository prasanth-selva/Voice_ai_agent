# Demo artifacts

The final storyboard, narration script, checklist, and verified media status are stored here.

# Demo walkthrough

- [Narration script](demo-script.md)
- [Three-minute storyboard](demo-storyboard.md)
- [Recording checklist](demo-checklist.md)

[Play the 3:00 silent browser recording](refined/repairflow-demo.mp4). It shows the dashboard, simulator, schedule, four scenarios, human handoffs, and a saved conversation with graph runs.

To record again, start a dedicated fresh development seed, install Playwright Chromium, then run `node browser-tests/record-demo.mjs` from `frontend`. It changes demo records and replaces the files under `refined/`. The older root-level recording and stills are historical.

The MP4 fits the browser footage into 160 seconds and adds [SQL](../evidence/schedule.html) and [MongoDB](../evidence/handoff.html) results from the synthetic database. The recording script produces the source WebM only. To refresh the two data views, run `PYTHONPATH=backend python docs/evidence/query_demo.py` from the root with the backend environment active against a synthetic seed after running the scenarios.
