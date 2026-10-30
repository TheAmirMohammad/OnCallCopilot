# 0003: BM25 in process instead of pgvector (for now)

## Status
Accepted

## Context
The proposal suggests PostgreSQL + pgvector. The corpus is 5 runbooks, 3 postmortems, 1 architecture note plus
human-resolved incidents: a few dozen chunks. Alerts and log lines are keyword-heavy (`QueuePool`, `ENOSPC`).

## Decision
Chunk Markdown by `##` section and rank with BM25 in process (`oncall/retrieval.py`). Past incidents live in a
relational table (PostgreSQL in compose, SQLite in tests) and are re-indexed on each triage run.

## Consequences
No embedding model, no API key, deterministic results. Paraphrased alerts with no shared words will miss; swap in
pgvector with hybrid ranking once the corpus or vocabulary grows.
