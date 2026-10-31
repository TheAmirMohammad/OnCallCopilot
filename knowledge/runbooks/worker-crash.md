---
id: rb-worker-crash
title: Worker crash loop
component: worker
cause: The worker process is crashing on an unhandled exception and restarting, so the queue backs up
log_signals:
  - {service: worker, pattern: "worker panic"}
  - {service: worker, pattern: "restarting"}
metric_signals:
  - {service: worker, metric: worker_restarts_total, expr: "worker_restarts_total>3"}
  - {service: worker, metric: queue_depth, expr: "queue_depth>100"}
  - {service: worker, metric: disk_used_percent, expr: "disk_used_percent<90"}
---
# Worker crash loop

## Symptoms
Queue depth grows, worker restart count increases, worker panic or unhandled exception logs,
liveness probe failing, alert QueueBacklogGrowing.

## Checks
Read the exception in worker logs. Check whether a deploy or a changed job payload schema precedes the crashes.
Disk usage should be normal; if the disk is full follow rb-disk-full.

## Suggested actions (human executes)
Roll back the worker or quarantine the poison job after approval. Do not restart blindly in a loop.

## Escalation
Page the worker owner.
