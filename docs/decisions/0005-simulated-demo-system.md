# 0005: Simulated demo system instead of live containers

## Status
Accepted

## Context
The proposal asks for a multi-service Docker Compose app with injectable faults. Scenario runs must be fast and
reproducible in CI.

## Decision
`oncall/demo.py` generates deterministic, seeded logs, metrics, deployments and health for a web -> db + worker
system, with four faults (slow queries, worker crash, pool exhausted, disk full), an optional red-herring deploy and
planted secrets. All data is synthetic.

## Consequences
60 scenario runs take well under a second. The trade-off is honesty: this tests the triage pipeline on data written
by the same author as the runbooks, not on real incidents or real Prometheus/Loki backends.
