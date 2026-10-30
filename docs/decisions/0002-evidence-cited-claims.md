# 0002: Every claim must cite evidence, or it is dropped

## Status
Accepted

## Context
LLM triage summaries sound confident whether or not the logs back them up.

## Decision
Every tool result and runbook section the worker reads becomes an evidence item with an id (`E1`, `E2`, ...).
Facts, hypotheses and next steps from the model must cite those ids. `oncall/triage.py` drops any item whose
citations are missing or unknown, records it under `rejected_claims`, and counts it in
`oncall_claims_rejected_total`. If no fact survives, the verdict is forced to `inconclusive`.

## Consequences
Reports are shorter and sometimes say "inconclusive". Citation validity is checked, citation *relevance* is not.
