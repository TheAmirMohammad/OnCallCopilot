"""Deterministic SIMULATED demo system (web -> db, worker) with injectable faults.

This is not a live multi-service app: logs, metrics, deployments and health are pure functions of
(fault, seed, now, fault_start). The agent only ever sees it through `oncall.tools`.
The simulator is authored together with the runbooks, so scenario scores are NOT independent.
"""

import random
from dataclasses import dataclass, field

SERVICES = ("web", "db", "worker")
FAULTS = ("slow_queries", "worker_crash", "pool_exhausted", "disk_full")
HISTORY_MIN = 60
EPOCH = 1_800_000_000.0  # fixed virtual clock origin; keeps runs reproducible


@dataclass
class DemoState:
    fault: str | None = None
    seed: int = 0
    now: float = EPOCH
    fault_start: float = EPOCH - 15 * 60
    red_herring_deploy: bool = False


@dataclass
class LogLine:
    ts: float
    service: str
    level: str
    msg: str


@dataclass
class DemoSystem:
    state: DemoState
    logs: list[LogLine] = field(default_factory=list)
    metrics: dict[tuple[str, str], list[tuple[float, float]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._build()

    # -- generation ---------------------------------------------------------------------------
    def _build(self) -> None:
        s = self.state
        rnd = random.Random(s.seed)
        minutes = [s.now - 60 * i for i in range(HISTORY_MIN, -1, -1)]
        active = lambda t: s.fault is not None and t >= s.fault_start  # noqa: E731

        def ramp(t: float) -> float:  # 0 -> 1 over 3 minutes after fault start
            return min(1.0, max(0.0, (t - s.fault_start) / 180.0)) if active(t) else 0.0

        def put(service: str, metric: str, fn) -> None:  # type: ignore[no-untyped-def]
            self.metrics[(service, metric)] = [(t, round(fn(t), 3)) for t in minutes]

        n = lambda a: rnd.uniform(-a, a)  # noqa: E731
        f = s.fault
        put(
            "web",
            "web_latency_p95_ms",
            lambda t: (
                120 + n(15) + ramp(t) * (3000 if f in ("slow_queries",) else 5000 if f == "pool_exhausted" else 0)
            ),
        )
        put(
            "web",
            "web_error_ratio",
            lambda t: 0.002 + abs(n(0.001)) + ramp(t) * (0.2 if f in ("slow_queries", "pool_exhausted") else 0),
        )
        put(
            "web",
            "db_pool_in_use_ratio",
            lambda t: 0.3 + n(0.05) + ramp(t) * (0.7 if f == "pool_exhausted" else 0.25 if f == "slow_queries" else 0),
        )
        put("db", "db_query_p95_ms", lambda t: 8 + n(2) + ramp(t) * (4200 if f == "slow_queries" else 0))
        put(
            "worker",
            "queue_depth",
            lambda t: 5 + abs(n(3)) + ramp(t) * (500 if f in ("worker_crash", "disk_full") else 0),
        )
        put("worker", "disk_used_percent", lambda t: 40 + n(0.5) + ramp(t) * (60 if f == "disk_full" else 0))
        restarts = 0.0
        series = []
        for t in minutes:
            if f == "worker_crash" and active(t):
                restarts += rnd.choice([1, 1, 2])
            series.append((t, restarts))
        self.metrics[("worker", "worker_restarts_total")] = series

        # logs: baseline noise (includes planted secrets so redaction is exercised)
        for t in minutes:
            for _ in range(rnd.randint(1, 3)):
                kind = rnd.random()
                if kind < 0.5:
                    msg = f"GET /items/{rnd.randint(1, 999)} 200 {rnd.randint(8, 40)}ms"
                elif kind < 0.7:
                    msg = (
                        f"auth ok user=u{rnd.randint(1, 99)}@example.com "
                        f"ip=10.0.{rnd.randint(0, 9)}.{rnd.randint(1, 250)}"
                    )
                elif kind < 0.8:
                    msg = "config loaded password=hunter2 api_key=sk_live_abc123def456"
                else:
                    msg = f"healthcheck ok in {rnd.randint(1, 5)}ms"
                self.logs.append(LogLine(t + rnd.uniform(0, 59), "web", "INFO", msg))
            if rnd.random() < 0.4:
                self.logs.append(
                    LogLine(
                        t + rnd.uniform(0, 59),
                        "db",
                        "INFO",
                        f"checkpoint complete: wrote {rnd.randint(10, 90)} buffers",
                    )
                )
            if rnd.random() < 0.4:
                self.logs.append(
                    LogLine(
                        t + rnd.uniform(0, 59),
                        "worker",
                        "INFO",
                        f"job {rnd.randint(1000, 9999)} done in {rnd.randint(20, 90)}ms",
                    )
                )
            if rnd.random() < 0.05:  # harmless noise warning present in every scenario
                self.logs.append(LogLine(t + 30, "web", "WARN", "slow client upload retry 1/3"))
        if f:
            self._fault_logs(rnd, minutes)
        self.logs.sort(key=lambda line: line.ts)

    def _fault_logs(self, rnd: random.Random, minutes: list[float]) -> None:
        s = self.state
        for t in (m for m in minutes if m >= s.fault_start):
            for _ in range(rnd.randint(1, 3)):
                ts = t + rnd.uniform(0, 59)
                if s.fault == "slow_queries":
                    d = rnd.randint(3000, 6000)
                    self._l(
                        ts,
                        "db",
                        "WARN",
                        f"slow query duration={d}ms statement=SELECT * FROM orders WHERE customer_ref = $1 (seq scan)",
                    )
                    self._l(ts, "web", "ERROR", "upstream timeout calling db after 3000ms")
                elif s.fault == "pool_exhausted":
                    self._l(
                        ts,
                        "web",
                        "ERROR",
                        "QueuePool limit of size 10 overflow 0 reached, connection timed out, "
                        "waiting for a free connection",
                    )
                    self._l(ts, "web", "WARN", "db_pool_in_use=10/10 requests queued")
                elif s.fault == "worker_crash":
                    self._l(
                        ts,
                        "worker",
                        "ERROR",
                        "worker panic: unhandled exception in job handler (KeyError: 'payload'), "
                        "process exiting code=1",
                    )
                    self._l(ts, "worker", "WARN", "worker restarting, restart_count increasing")
                elif s.fault == "disk_full":
                    self._l(ts, "worker", "ERROR", "write failed: No space left on device (/var/spool/jobs)")
                    self._l(ts, "worker", "WARN", "job result not persisted, retry scheduled")

    def _l(self, ts: float, service: str, level: str, msg: str) -> None:
        self.logs.append(LogLine(ts, service, level, msg))

    # -- views used by tools ------------------------------------------------------------------
    def deployments(self) -> list[dict[str, object]]:
        s = self.state
        out: list[dict[str, object]] = [
            {"service": "web", "version": "1.8.2", "ts": s.now - 3 * 86400, "note": "release 1.8.2"},
            {"service": "worker", "version": "2.4.0", "ts": s.now - 2 * 86400, "note": "release 2.4.0"},
            {"service": "db", "version": "pg16.4", "ts": s.now - 20 * 86400, "note": "minor upgrade"},
        ]
        if s.red_herring_deploy:
            out.append(
                {
                    "service": "web",
                    "version": "1.8.3",
                    "ts": s.now - 12 * 60,
                    "note": "bump logging library (no behaviour change)",
                }
            )
        return sorted(out, key=lambda d: -float(d["ts"]))  # type: ignore[arg-type]

    def health(self, service: str) -> dict[str, object]:
        f = self.state.fault
        bad: dict[tuple[str | None, str], tuple[str, str]] = {
            ("slow_queries", "db"): ("degraded", "p95 query latency above SLO"),
            ("pool_exhausted", "web"): ("degraded", "readiness probe slow: waiting on db pool"),
            ("worker_crash", "worker"): ("unhealthy", "liveness probe failing intermittently (restart loop)"),
            ("disk_full", "worker"): ("degraded", "readiness ok, disk check failing"),
        }
        status, detail = bad.get((f, service), ("healthy", "all checks passing"))
        return {"service": service, "status": status, "detail": detail}
