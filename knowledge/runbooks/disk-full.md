---
id: rb-disk-full
title: Worker disk full
component: worker
cause: The worker spool disk is full, so job results cannot be written and jobs fail
log_signals:
  - {service: worker, pattern: "No space left on device"}
  - {service: worker, pattern: "result not persisted"}
metric_signals:
  - {service: worker, metric: disk_used_percent, expr: "disk_used_percent>90"}
  - {service: worker, metric: worker_restarts_total, expr: "worker_restarts_total<2"}
---
# Worker disk full

## Symptoms
Jobs failing, No space left on device errors, disk used percent near 100, queue depth growing,
alert JobsFailing. The process is up and not restarting.

## Checks
Check disk_used_percent on worker and which path is full (/var/spool/jobs). Confirm there is no restart loop;
if there is, follow rb-worker-crash.

## Suggested actions (human executes)
Free space by pruning old spool files after approval. Add spool rotation and a disk usage alert at 80 percent.

## Escalation
Page the worker owner.
