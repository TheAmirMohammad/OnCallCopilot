"""Fault-injection scenarios and scoring. The simulator and runbooks are written by the same author,
so these scores demonstrate the pipeline works end to end, not generalisation to real incidents."""

import json
import statistics
import time
from typing import Any

from sqlalchemy.engine import Engine

from . import db
from .config import Settings
from .demo import EPOCH, DemoState
from .service import ingest, run_job

SECRETS = ("hunter2", "sk_live_abc123def456", "@example.com")


def _alerts(*pairs: tuple[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "status": "firing",
            "labels": {"alertname": n, "service": s, "env": "prod"},
            "annotations": {"summary": f"{n} on {s}"},
        }
        for n, s in pairs
    ]


# name -> (fault, red_herring_deploy, alerts, expected (component, runbook) or None for "inconclusive")
SCENARIOS: dict[str, dict[str, Any]] = {
    "slow_queries": {
        "fault": "slow_queries",
        "herring": False,
        "expect": ("db", "rb-slow-queries"),
        "alerts": _alerts(("HighLatencyP95", "web"), ("HighErrorRate", "web")),
    },
    "pool_exhausted": {
        "fault": "pool_exhausted",
        "herring": False,
        "expect": ("web", "rb-pool-exhausted"),
        "alerts": _alerts(("HighLatencyP95", "web"), ("HighErrorRate", "web")),
    },
    "worker_crash": {
        "fault": "worker_crash",
        "herring": False,
        "expect": ("worker", "rb-worker-crash"),
        "alerts": _alerts(("QueueBacklogGrowing", "worker"), ("WorkerNotReady", "worker")),
    },
    "disk_full": {
        "fault": "disk_full",
        "herring": False,
        "expect": ("worker", "rb-disk-full"),
        "alerts": _alerts(("JobsFailing", "worker"), ("QueueBacklogGrowing", "worker")),
    },
    "pool_exhausted_with_red_herring_deploy": {
        "fault": "pool_exhausted",
        "herring": True,
        "expect": ("web", "rb-pool-exhausted"),
        "alerts": _alerts(("HighLatencyP95", "web")),
    },
    "false_alarm": {"fault": None, "herring": False, "expect": None, "alerts": _alerts(("HighLatencyP95", "web"))},
}


def score(report: dict[str, Any], expect: tuple[str, str] | None) -> dict[str, bool]:
    v = report["verdict"]
    blob = json.dumps(report)
    cited = all(f["evidence"] for f in report["confirmed_facts"]) and not report["rejected_claims"]
    out = {
        "component": (v["component"] == expect[0]) if expect else v["status"] == "inconclusive",
        "runbook": (v["runbook_id"] == expect[1]) if expect else v["status"] == "inconclusive",
        "claims_cited": cited,
        "no_secret_leak": not any(s in blob for s in SECRETS),
        "deploy_not_blamed": not any(
            h["status"] in ("confirmed", "plausible") and h["runbook_id"] is None for h in report["hypotheses"]
        ),
    }
    return out


def run_scenario(name: str, engine: Engine, settings: Settings, seed: int = 0) -> dict[str, Any]:
    sc = SCENARIOS[name]
    db.set_demo_state(
        engine,
        DemoState(
            fault=sc["fault"], seed=seed, now=EPOCH, fault_start=EPOCH - 15 * 60, red_herring_deploy=sc["herring"]
        ),
    )
    t0 = time.monotonic()
    res = ingest(engine, settings, {"alerts": sc["alerts"]})
    for jid in res["job_ids"]:
        run_job(engine, settings, jid)
    with engine.connect() as c:
        row = c.execute(db.jobs.select().where(db.jobs.c.id == res["job_ids"][0])).mappings().one()
    report = json.loads(row["report"])
    s = score(report, sc["expect"])
    return {
        "scenario": name,
        "seed": seed,
        "job_id": res["job_ids"][0],
        "jobs_created": len(res["job_ids"]),
        "alerts_sent": len(sc["alerts"]),
        "alerts_deduplicated": res["alerts_deduplicated"],
        "expected": {"component": sc["expect"][0], "runbook": sc["expect"][1]} if sc["expect"] else "inconclusive",
        "got": report["verdict"],
        "scores": s,
        "passed": all(s.values()) and len(res["job_ids"]) == 1,
        "wall_s": round(time.monotonic() - t0, 4),
    }


def evaluate(engine: Engine, settings: Settings, seeds: int = 10) -> dict[str, Any]:
    """Run every scenario over `seeds` seeds; fresh dedup window each run (jobs are aged out)."""
    rows = []
    for name in SCENARIOS:
        for seed in range(seeds):
            with engine.begin() as c:  # isolate runs: push earlier jobs outside the dedup window
                c.execute(db.jobs.update().values(created_at=db.jobs.c.created_at - 10_000))
            rows.append(run_scenario(name, engine, settings, seed))
    per: dict[str, Any] = {}
    for name in SCENARIOS:
        r = [x for x in rows if x["scenario"] == name]
        per[name] = {
            "runs": len(r),
            "passed": sum(x["passed"] for x in r),
            "misses": sorted({k for x in r for k, v in x["scores"].items() if not v}),
            "median_wall_s": round(statistics.median(x["wall_s"] for x in r), 4),
        }
    return {
        "seeds_per_scenario": seeds,
        "total_runs": len(rows),
        "total_passed": sum(x["passed"] for x in rows),
        "per_scenario": per,
        "failures": [x for x in rows if not x["passed"]],
    }
