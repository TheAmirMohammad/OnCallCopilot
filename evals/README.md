# Evals

`uv run oncall eval --seeds 10 --gate --out evals/results.json` runs 6 fault scenarios x 10 seeds against the
**synthetic** demo system (`oncall/demo.py`) and writes `results.json`.

A run passes when all five checks hold: right component, right runbook (or `inconclusive` for the false alarm),
every fact/step cites existing evidence with nothing rejected, none of the planted secrets appears in the report,
and the red-herring deploy is not blamed.

Measured on an Apple M2 Pro, Python 3.14, stub LLM: **60/60 passed**, median wall time per triage 5.9-6.6 ms
(including SQLite writes). See `results.json`.

This is a regression gate, not a quality claim: the runbooks, the simulator and the stub's scoring were written
together by the same author, so 100% means "nothing we already handle broke".
