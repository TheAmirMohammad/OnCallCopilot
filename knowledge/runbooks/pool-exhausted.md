---
id: rb-pool-exhausted
title: Connection pool exhausted
component: web
cause: The web application's database connection pool is exhausted while the database itself is fast
log_signals:
  - {service: web, pattern: "QueuePool limit"}
  - {service: web, pattern: "db_pool_in_use=\\d+/\\d+"}
metric_signals:
  - {service: web, metric: db_pool_in_use_ratio, expr: "db_pool_in_use_ratio>0.9"}
  - {service: db, metric: db_query_p95_ms, expr: "db_query_p95_ms<100"}
---
# Connection pool exhausted

## Symptoms
High request latency and errors on web, connection timed out while waiting for a free connection,
QueuePool limit reached, pool in use ratio near 1.0, db query latency still normal.

## Checks
Confirm db_pool_in_use_ratio is saturated while db_query_p95_ms is normal. If db queries are slow the pool is
a side effect; follow rb-slow-queries instead. Look for leaked connections or a traffic spike.

## Suggested actions (human executes)
Raise the pool size cautiously, find code paths holding connections open, or restart web after approval.

## Escalation
Page the web service owner.
