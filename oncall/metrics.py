from prometheus_client import Counter, Gauge, Histogram

ALERTS = Counter("oncall_alerts_received_total", "Alerts received", ["status"])
DEDUPED = Counter("oncall_alerts_deduplicated_total", "Alerts merged into an existing triage job")
JOBS = Counter("oncall_triage_jobs_total", "Triage jobs finished", ["status"])
DURATION = Histogram(
    "oncall_triage_duration_seconds", "Triage wall time", buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
)
TOOL_CALLS = Counter("oncall_tool_calls_total", "Read-only tool calls", ["tool", "outcome"])
TOOL_BLOCKED = Counter("oncall_tool_blocked_total", "Calls to non-read-only tools that were refused")
REDACTIONS = Counter("oncall_redactions_total", "Secret/PII substitutions made")
CLAIMS_REJECTED = Counter("oncall_claims_rejected_total", "Report claims dropped for missing evidence")
QUEUE_DEPTH = Gauge("oncall_queue_depth", "Triage jobs waiting")
