---
id: rb-slow-queries
title: Slow database queries
component: db
cause: Slow database queries (likely a missing index or a sequential scan) are inflating request latency
log_signals:
  - {service: db, pattern: "slow query duration=\\d+ms"}
  - {service: web, pattern: "upstream timeout calling db"}
metric_signals:
  - {service: db, metric: db_query_p95_ms, expr: "db_query_p95_ms>500"}
  - {service: web, metric: web_latency_p95_ms, expr: "web_latency_p95_ms>1000"}
---
# Slow database queries

## Symptoms
High request latency on web, upstream timeout errors calling db, slow query warnings in db logs,
db query p95 latency far above baseline, latency alert HighLatencyP95.

## Checks
Look for `slow query duration` in db logs and the statement shown. Compare db_query_p95_ms to its baseline.
Pool saturation may rise as a side effect while queries are slow; that does not make the pool the root cause.

## Suggested actions (human executes)
Run EXPLAIN on the logged statement. Consider adding the missing index. Cancel long running queries only
after approval from the db owner.

## Escalation
Page the db owner if p95 query latency stays above 1s for 10 minutes.
