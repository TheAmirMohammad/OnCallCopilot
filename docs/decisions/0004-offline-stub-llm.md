# 0004: Deterministic stub LLM behind a protocol

## Status
Accepted

## Context
The repo must run, test and pass CI without an API key or network access.

## Decision
`oncall/llm.py` defines an `LLM` protocol (`draft(ctx) -> dict`). The only implementation, `StubLLM`, scores each
candidate runbook by how many of its declared log and metric signals matched the gathered evidence and writes the
report from that. The citation validator treats it exactly as it would a real model.

## Consequences
Results are reproducible and the eval is a real regression gate. The stub is a rules engine, not a language model:
it cannot reason about a fault no runbook describes. A hosted model would plug in behind the same protocol.
