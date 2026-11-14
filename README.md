# OnCall Copilot

An incident triage assistant that receives Alertmanager alerts, retrieves the matching runbook and similar past
incidents, gathers evidence through **read-only** tools (logs, metrics, deployments, health) and writes a structured
report: likely cause, the exact log lines and metric windows it relied on, confirmed facts kept apart from
hypotheses, what it could not check, and suggested next steps that a human must approve. It never acts.

## Problem

During an incident the first 15 minutes go to the same loop: open the runbook, grep the logs, check the dashboard,
ask "did someone deploy?". An LLM can speed that up, but only if it cannot touch production and cannot make claims
it has no evidence for. This project is the engineering around that: tool allowlist, limits, redaction, citation
validation, a learning loop and a scenario gate.

## Architecture

```mermaid
flowchart LR
    AM[Alertmanager] -->|POST /v1/alerts<br/>bearer token| API[FastAPI webhook]
    API -->|dedupe by group key| Q[(triage_jobs<br/>PostgreSQL / SQLite)]
    Q --> W[Triage worker<br/>step + time budget]
    W --> R[BM25 retrieval<br/>runbooks, postmortems,<br/>resolved incidents]
    W --> T[Read-only tools<br/>logs / metrics / deploys / health<br/>limits + redaction]
    T --> D[Demo system<br/>synthetic, seeded faults]
    W --> L[LLM protocol<br/>StubLLM offline]
    L --> V[Citation validator<br/>drop uncited claims]
    V --> REP[Report JSON<br/>file + optional chat webhook]
    H[On-call human] -->|POST /v1/triage/id/resolve| Q
    Q -.->|resolved incidents| R
    API --> M[/metrics/] --> P[Prometheus] --> G[Grafana]
```

Key modules: `oncall/api.py` (HTTP), `oncall/service.py` (intake, queue, worker, notify, resolve),
`oncall/triage.py` (retrieve -> gather -> draft -> validate), `oncall/tools.py` (allowlist + limits),
`oncall/redact.py`, `oncall/retrieval.py`, `oncall/llm.py`, `oncall/demo.py`, `oncall/scenarios.py`.
Decisions are in [`docs/decisions`](docs/decisions).

## Quickstart

```bash
cp .env.example .env
docker compose up --build        # API :8000, Prometheus :9090, Grafana :3000 (dashboard "OnCall Copilot")
```

Without Docker:

```bash
uv sync
uv run oncall serve              # SQLite, embedded worker

curl -XPOST localhost:8000/v1/demo/fault -H 'Authorization: Bearer change-me-admin' \
     -H 'content-type: application/json' -d '{"fault":"worker_crash"}'
curl -XPOST localhost:8000/v1/alerts -H 'Authorization: Bearer change-me-webhook' \
     -H 'content-type: application/json' \
     -d '{"alerts":[{"labels":{"alertname":"WorkerNotReady","service":"worker","env":"prod"}}]}'
curl localhost:8000/v1/triage/1          # report with verdict rb-worker-crash, evidence, next steps
curl -XPOST localhost:8000/v1/triage/1/resolve -H 'Authorization: Bearer change-me-admin' \
     -H 'content-type: application/json' -d '{"component":"worker","cause":"bad payload schema after producer change"}'
```

Faults: `slow_queries`, `worker_crash`, `pool_exhausted`, `disk_full` (plus `red_herring_deploy: true`).
The OpenAPI spec is committed at [`docs/openapi.json`](docs/openapi.json); CI fails if it drifts.

## Tests and evals

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy oncall
uv run pytest -q                                   # 23 tests
uv run oncall openapi --check
uv run oncall eval --seeds 10 --gate --out evals/results.json
```

Measured locally (Apple M2 Pro, Python 3.14): 23 tests pass; scenario suite **60/60** (6 scenarios x 10 seeds),
median 5.9-6.6 ms per triage. Details in [`evals/README.md`](evals/README.md). The same commands run in GitHub
Actions on Python 3.12.

## Honest limitations

- **All incident data is synthetic.** The "demo system" is a seeded simulator, not live containers; logs, metrics
  and the postmortems in `knowledge/` were written for this repo.
- The 100% scenario score is a **regression gate**: runbooks, simulator and the stub's scoring were tuned together.
  It says nothing about real incidents.
- The only LLM is `StubLLM`, a deterministic signal-matching rules engine behind the `LLM` protocol. It cannot
  diagnose a fault no runbook describes; it says "inconclusive" instead.
- Retrieval is in-process BM25, not pgvector (ADR 0003). Paraphrased alerts with no shared vocabulary will miss.
- Citations are checked for existence, not relevance.
- Tools read the simulator, not Loki/Prometheus/Kubernetes. Docker Compose files are included but were not run in
  the environment where this was built.
- One in-process worker thread; no distributed queue.

## What I would do next

1. Real backends for the tools (Prometheus HTTP API, Loki, a deploy log) behind the same allowlist.
2. A hosted LLM behind `LLM`, scored on a held-out scenario set written by someone else.
3. pgvector + BM25 hybrid retrieval once the runbook corpus grows.
4. Run the faults against a real Compose app (toxiproxy, `fallocate`, killed containers) instead of the simulator.

## License

MIT
