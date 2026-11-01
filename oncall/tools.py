"""Read-only tool layer. The agent can only call names in READ_ONLY_TOOLS; there is no write path.

Limits (window, line count, point count) are enforced here, before anything reaches the model.
All text is redacted here, so evidence never contains planted secrets.
"""

import re
from collections.abc import Callable
from typing import Any

from .config import Settings
from .demo import SERVICES, DemoSystem
from .metrics import REDACTIONS, TOOL_BLOCKED, TOOL_CALLS
from .redact import redact

LEVELS = {"DEBUG": 0, "INFO": 1, "WARN": 2, "ERROR": 3}


class ToolDenied(Exception):
    pass


class ReadOnlyTools:
    def __init__(self, system: DemoSystem, settings: Settings) -> None:
        self._sys = system
        self._cfg = settings
        self._impl: dict[str, Callable[..., dict[str, Any]]] = {
            "query_logs": self._query_logs,
            "query_metrics": self._query_metrics,
            "list_deployments": self._list_deployments,
            "check_health": self._check_health,
        }

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._impl)

    def call(self, name: str, **args: Any) -> dict[str, Any]:
        fn = self._impl.get(name)
        if fn is None:
            TOOL_BLOCKED.inc()
            raise ToolDenied(f"tool '{name}' is not a read-only tool")
        try:
            out = fn(**args)
        except (TypeError, ValueError) as e:
            TOOL_CALLS.labels(name, "error").inc()
            return {"ok": False, "error": str(e)}
        TOOL_CALLS.labels(name, "ok").inc()
        return out

    # -- tools --------------------------------------------------------------------------------
    def _window(self, minutes: int) -> tuple[float, float, bool]:
        capped = min(max(int(minutes), 1), self._cfg.max_window_minutes)
        end = self._sys.state.now
        return end - capped * 60, end, capped != int(minutes)

    def _query_logs(
        self, service: str, window_minutes: int = 30, min_level: str = "WARN", contains: str = "", limit: int = 20
    ) -> dict[str, Any]:
        if service not in SERVICES:
            raise ValueError(f"unknown service {service}")
        start, end, win_capped = self._window(window_minutes)
        lim = min(max(int(limit), 1), self._cfg.max_log_lines)
        floor = LEVELS.get(min_level.upper(), 2)
        rows = [
            r
            for r in self._sys.logs
            if r.service == service
            and start <= r.ts <= end
            and LEVELS[r.level] >= floor
            and contains.lower() in r.msg.lower()
        ]
        total = len(rows)
        rows = rows[-lim:]  # most recent
        lines, red = [], 0
        for r in rows:
            clean, k = redact(r.msg)
            red += k
            lines.append({"ts": round(r.ts), "level": r.level, "msg": clean})
        if red:
            REDACTIONS.inc(red)
        return {
            "ok": True,
            "tool": "query_logs",
            "service": service,
            "window": [start, end],
            "lines": lines,
            "matched_total": total,
            "truncated": total > len(lines) or win_capped,
            "redactions": red,
        }

    def _query_metrics(self, metric: str, service: str, window_minutes: int = 30) -> dict[str, Any]:
        series = self._sys.metrics.get((service, metric))
        if series is None:
            raise ValueError(f"unknown metric {metric} for {service}")
        start, end, win_capped = self._window(window_minutes)
        pts = [(t, v) for t, v in series if start <= t <= end]
        step = max(1, -(-len(pts) // self._cfg.max_metric_points))
        down = pts[::step]
        vals = [v for _, v in pts]
        base = [v for t, v in series if t < start] or vals[:5]
        return {
            "ok": True,
            "tool": "query_metrics",
            "metric": metric,
            "service": service,
            "window": [start, end],
            "points": [[round(t), v] for t, v in down],
            "min": min(vals),
            "max": max(vals),
            "last": vals[-1],
            "baseline_mean": round(sum(base) / len(base), 3),
            "truncated": step > 1 or win_capped,
        }

    def _list_deployments(self, service: str = "", limit: int = 5) -> dict[str, Any]:
        rows = [d for d in self._sys.deployments() if not service or d["service"] == service]
        rows = rows[: min(max(int(limit), 1), 10)]
        return {
            "ok": True,
            "tool": "list_deployments",
            "deployments": rows,
            "now": self._sys.state.now,
            "truncated": False,
        }

    def _check_health(self, service: str) -> dict[str, Any]:
        if service not in SERVICES:
            raise ValueError(f"unknown service {service}")
        return {"ok": True, "tool": "check_health", **self._sys.health(service), "truncated": False}


_SIGNAL = re.compile(r"^(?P<metric>\w+)\s*(?P<op>>=|<=|>|<)\s*(?P<val>[\d.]+)$")


def eval_metric_signal(expr: str, result: dict[str, Any]) -> bool:
    """Evaluate e.g. 'db_pool_in_use_ratio>0.9' against a query_metrics result (uses max)."""
    m = _SIGNAL.match(expr.replace(" ", ""))
    if not m:
        raise ValueError(f"bad metric signal {expr}")
    v, thr = float(result["max"]), float(m["val"])
    return {">": v > thr, "<": v < thr, ">=": v >= thr, "<=": v <= thr}[m["op"]]
