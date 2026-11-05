"""HTTP API: Alertmanager webhook intake, triage reports, resolution (learning loop), demo fault injection."""

import json
import secrets
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import db, retrieval, service
from .config import Settings, get_settings
from .demo import EPOCH, FAULTS, DemoState


class Alert(BaseModel):
    status: str = "firing"
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    fingerprint: str | None = None


class AlertmanagerPayload(BaseModel):
    alerts: list[Alert] = Field(max_length=100)


class IngestResult(BaseModel):
    job_ids: list[int]
    alerts_deduplicated: int


class Resolution(BaseModel):
    component: str = Field(min_length=1, max_length=64)
    cause: str = Field(min_length=5, max_length=2000)
    runbook_id: str | None = None


class FaultRequest(BaseModel):
    fault: Literal["slow_queries", "worker_crash", "pool_exhausted", "disk_full"] | None
    seed: int = 0
    red_herring_deploy: bool = False


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    engine = db.make_engine(s.database_url)
    db.init(engine)
    retrieval.seed_postmortems(s.knowledge_dir, engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = threading.Event()
        if s.embedded_worker:
            service.reset_stale(engine)
            threading.Thread(target=service.worker_loop, args=(engine, s, stop), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="OnCall Copilot", version="0.1.0", lifespan=lifespan)
    app.state.engine, app.state.settings = engine, s

    def token(expected: str) -> Any:
        def check(authorization: str = Header(default="")) -> None:
            if not secrets.compare_digest(authorization, f"Bearer {expected}"):
                raise HTTPException(401, "bad or missing bearer token")

        return Depends(check)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        with engine.connect() as c:
            c.execute(select(1))
        return {"status": "ok"}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> PlainTextResponse:
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/alerts", response_model=IngestResult, status_code=202, dependencies=[token(s.webhook_token)])
    def alerts(body: AlertmanagerPayload) -> dict[str, Any]:
        return service.ingest(engine, s, body.model_dump())

    @app.get("/v1/triage/{job_id}")
    def get_triage(job_id: int) -> dict[str, Any]:
        with engine.connect() as c:
            row = c.execute(select(db.jobs).where(db.jobs.c.id == job_id)).mappings().first()
        if row is None:
            raise HTTPException(404, "no such job")
        return {
            "id": row["id"],
            "status": row["status"],
            "error": row["error"],
            "alerts": service.job_alerts(engine, job_id),
            "report": json.loads(row["report"]) if row["report"] else None,
        }

    @app.post("/v1/triage/{job_id}/resolve", status_code=201, dependencies=[token(s.admin_token)])
    def resolve(job_id: int, body: Resolution) -> dict[str, str]:
        try:
            return {"incident_ref": service.resolve(engine, job_id, body.runbook_id, body.component, body.cause)}
        except KeyError:
            raise HTTPException(404, "no such job") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/v1/demo/fault", dependencies=[token(s.admin_token)])
    def inject(body: FaultRequest, request: Request) -> dict[str, Any]:
        st = DemoState(
            fault=body.fault,
            seed=body.seed,
            now=EPOCH,
            fault_start=EPOCH - 15 * 60,
            red_herring_deploy=body.red_herring_deploy,
        )
        db.set_demo_state(engine, st)
        return {"fault": st.fault, "available": list(FAULTS)}

    return app
