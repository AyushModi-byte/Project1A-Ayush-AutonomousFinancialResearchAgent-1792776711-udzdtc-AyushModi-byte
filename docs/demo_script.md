# Demo script - 10-minute Loom of Challenge 4 (USER ACTION: record and submit)

Prepare (before recording): `.env` has the keys; `python scripts/verify_quotas.py` is green; run `make check` is not needed on camera. Open `results/challenge_4.md` and `results/dashboard.html` in tabs. Use a live run for the take; a run costs about 5 minutes and uses free-tier calls, so rehearse with `--offline-replay`.

| min | do | say |
|---|---|---|
| 0:00-1:00 | Show the repo tree and `ARCHITECTURE_BLUEPRINT.md` diagram | Twelve tools, three memory layers, LangGraph with a verifier and a corrector; nothing in a report is untagged or unsourced |
| 1:00-2:00 | `python scripts/run_challenge.py --challenge 4 --live --output-dir results/demo` | The query is the AWS/Azure/GCP comparison; analysis, disambiguation and memory recall run first |
| 2:00-4:30 | While it runs: show the progress lines and open the trace as it grows | Planner picks `peer_comparison` in segment mode; the executor is a bounded ReAct loop; every call goes through the budget governor and cache |
| 4:30-6:30 | Open `report.md`: segment table, fiscal-alignment note, market-share quotes | Azure is not separately reported and the report says so; growth and margin are calculation-engine records; market share is quoted from a source, with its disagreement |
| 6:30-7:30 | Show a claim, its tag (FACT / CALCULATION / INTERPRETATION / UNCERTAINTY) and its evidence id in `state.json` | The verifier removed or downgraded what it could not support (Confidence & Verification Notes) |
| 7:30-8:30 | `python -m scripts.evaluate_run results/demo --challenge 4 --judge`; show the metrics table | Report which targets were missed (CO-2, AD-2, AB-5) rather than hiding them |
| 8:30-9:30 | Show `docs/DECISIONS.md` ADR-132 and `ERROR_LOG.md` | The seven deliberate errors in the spec and how each was verified |
| 9:30-10:00 | Show `results/dashboard.html` | Eight challenges, one table; limits are in `docs/TECHNICAL_DEBT.md` |

If a provider is rate-limited during the take, say so and show the degradation note in the run summary; do not re-record to hide it.
