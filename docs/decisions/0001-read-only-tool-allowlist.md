# 0001: Read-only tools behind an allowlist

## Status
Accepted

## Context
A triage agent that can restart services or roll back deploys turns a wrong guess into an outage.

## Decision
The agent can only call `query_logs`, `query_metrics`, `list_deployments` and `check_health` (`oncall/tools.py`).
Any other name raises `ToolDenied` and increments `oncall_tool_blocked_total`. Window, line and point limits are
enforced in the tool layer, and every log line is redacted there before it can reach the model, a report or the DB.
Suggested actions are text with `requires_approval: true`; nothing executes them.

## Consequences
The copilot can never fix anything by itself. That is the point: the human stays the actor.
