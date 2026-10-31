---
id: arch-demo-system
title: Demo system architecture
---
# Demo system (simulated)

Three services. `web` is the HTTP API; it talks to `db` (PostgreSQL) through a SQLAlchemy connection pool of
size 10. `worker` consumes jobs from a queue and spools job results to local disk at `/var/spool/jobs`.

## Dependencies
Latency on `web` is usually caused by something it depends on: `db` query time or the local connection pool.
`worker` is independent of `web` at request time.

## Observability
Logs for each service are queryable per service. Metrics: `web_latency_p95_ms`, `web_error_ratio`,
`db_pool_in_use_ratio` (web), `db_query_p95_ms` (db), `queue_depth`, `disk_used_percent`,
`worker_restarts_total` (worker).
