"""Intake (dedupe), job queue worker, notifier."""

import json
import logging
import threading
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import and_, select, update
from sqlalchemy.engine import Engine

from . import db
from .config import Settings
from .demo import DemoSystem
from .llm import get_llm
from .metrics import ALERTS, DEDUPED, DURATION, JOBS, QUEUE_DEPTH
from .redact import redact
from .triage import triage

log = logging.getLogger("oncall")


def ingest(engine: Engine, settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    """Alertmanager-style webhook body. Alerts sharing a group key (env) inside the window merge into one job."""
    job_ids: list[int] = []
    deduped = 0
    for a in payload.get("alerts", []):
        if a.get("status", "firing") != "firing":
            ALERTS.labels("ignored_resolved").inc()
            continue
        labels, ann = a.get("labels", {}), a.get("annotations", {})
        name, svc = str(labels.get("alertname", "unknown")), str(labels.get("service", ""))
        group = str(labels.get("env", "prod"))
        fp = str(a.get("fingerprint") or f"{name}:{svc}")
        t = db.now()
        with engine.begin() as c:
            job = c.execute(
                select(db.jobs.c.id)
                .where(
                    and_(
                        db.jobs.c.group_key == group,
                        db.jobs.c.created_at > t - settings.dedup_window_s,
                        db.jobs.c.status.in_(("queued", "running", "done")),
                    )
                )
                .order_by(db.jobs.c.id.desc())
            ).first()
            if job:
                jid, deduped = job[0], deduped + 1
                DEDUPED.inc()
                ALERTS.labels("deduplicated").inc()
            else:
                jid = c.execute(
                    db.jobs.insert().values(status="queued", group_key=group, created_at=t)
                ).inserted_primary_key[0]  # type: ignore[index]
                ALERTS.labels("new_job").inc()
            c.execute(
                db.alerts.insert().values(
                    fingerprint=fp,
                    name=name,
                    service=svc,
                    received_at=t,
                    job_id=jid,
                    payload=json.dumps(
                        {"alertname": name, "service": svc, "summary": redact(str(ann.get("summary", "")))[0]}
                    ),
                )
            )
        if jid not in job_ids:
            job_ids.append(jid)
    return {"job_ids": job_ids, "alerts_deduplicated": deduped}


def job_alerts(engine: Engine, job_id: int) -> list[dict[str, Any]]:
    with engine.connect() as c:
        return [
            json.loads(r[0])
            for r in c.execute(select(db.alerts.c.payload).where(db.alerts.c.job_id == job_id).order_by(db.alerts.c.id))
        ]


def run_job(engine: Engine, settings: Settings, job_id: int) -> bool:
    with engine.begin() as c:  # atomic claim
        n = c.execute(
            update(db.jobs)
            .where(and_(db.jobs.c.id == job_id, db.jobs.c.status == "queued"))
            .values(status="running", started_at=db.now())
        ).rowcount
    if not n:
        return False
    try:
        system = DemoSystem(db.get_demo_state(engine))
        with DURATION.time():
            report = triage(job_alerts(engine, job_id), system, engine, settings, get_llm(settings.llm))
        status, err = "done", None
    except Exception as e:  # noqa: BLE001 - job must end in a terminal state
        report, status, err = None, "failed", f"{type(e).__name__}: {e}"
    with engine.begin() as c:
        c.execute(
            update(db.jobs)
            .where(db.jobs.c.id == job_id)
            .values(
                status=status,
                finished_at=db.now(),
                error=err,
                report=json.dumps(report) if report else None,
                trace=json.dumps(report["tool_trace"]) if report else None,
            )
        )
    JOBS.labels(status).inc()
    v = report["verdict"] if report else {}
    log.info(
        json.dumps(
            {
                "event": "triage_finished",
                "job_id": job_id,
                "status": status,
                "error": err,
                "verdict": v.get("status"),
                "runbook_id": v.get("runbook_id"),
            }
        )
    )
    if report:
        notify(settings, job_id, report)
    return True


def run_pending(engine: Engine, settings: Settings) -> int:
    with engine.connect() as c:
        ids = [r[0] for r in c.execute(select(db.jobs.c.id).where(db.jobs.c.status == "queued").order_by(db.jobs.c.id))]
    QUEUE_DEPTH.set(len(ids))
    done = sum(run_job(engine, settings, i) for i in ids)
    QUEUE_DEPTH.set(0)
    return done


def notify(settings: Settings, job_id: int, report: dict[str, Any]) -> None:
    v = report["verdict"]
    text = (
        f"[triage #{job_id}] {v['status']} component={v['component']} runbook={v['runbook_id']} "
        f"confidence={v['confidence']}\n{report['summary']}"
    )
    out = Path(settings.report_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"triage-{job_id}.json").write_text(json.dumps(report, indent=2))
    if settings.chat_webhook_url:
        try:
            httpx.post(settings.chat_webhook_url, json={"text": text}, timeout=5)
        except httpx.HTTPError:
            pass  # file notification already written; chat delivery is best-effort


def worker_loop(engine: Engine, settings: Settings, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            run_pending(engine, settings)
        except Exception:
            log.exception(json.dumps({"event": "worker_loop_error"}))
        stop.wait(0.5)


def reset_stale(engine: Engine) -> None:
    """Jobs left 'running' by a crashed worker go back to the queue."""
    with engine.begin() as c:
        c.execute(update(db.jobs).where(db.jobs.c.status == "running").values(status="queued"))


def resolve(engine: Engine, job_id: int, runbook_id: str | None, component: str, cause: str) -> str:
    """Learning loop: a person records the true cause; it becomes a retrievable past incident."""
    with engine.begin() as c:
        job = c.execute(select(db.jobs.c.id, db.jobs.c.status).where(db.jobs.c.id == job_id)).first()
        if job is None:
            raise KeyError(job_id)
        if job[1] not in ("done", "failed"):
            raise ValueError(f"job {job_id} is {job[1]}; resolve it after triage finishes")
        ref = f"inc-job-{job_id}"
        if c.execute(select(db.incidents.c.id).where(db.incidents.c.ref == ref)).first():
            raise ValueError(f"job {job_id} is already resolved")
        names = ", ".join(a["alertname"] for a in job_alerts(engine, job_id))
        c.execute(
            db.incidents.insert().values(
                ref=ref,
                title=f"Resolved triage #{job_id}: {names}",
                component=component,
                runbook_id=runbook_id,
                cause=redact(cause)[0],
                text=f"Alerts: {names}. Root cause: {redact(cause)[0]}",
                source="human",
                created_at=db.now(),
                job_id=job_id,
            )
        )
    return ref
