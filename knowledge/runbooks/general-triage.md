---
id: rb-general-triage
title: General triage entry point
---
# General triage

## Principles
Establish what is confirmed before proposing causes. A recent deploy is a hypothesis, not a finding, until logs
or metrics link it to the symptom. Check dependencies of the alerting service first.

## High latency alerts
For HighLatencyP95 on `web`, compare db query latency against pool saturation. They look alike from the outside
but have different owners and different fixes. See rb-slow-queries and rb-pool-exhausted.

## Queue and job alerts
For QueueBacklogGrowing or JobsFailing on `worker`, check restart count and disk usage. See rb-worker-crash
and rb-disk-full.
