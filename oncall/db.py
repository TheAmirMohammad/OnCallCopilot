import json
import time
from typing import Any

from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text, create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from .demo import DemoState

md = MetaData()
alerts = Table(
    "alerts",
    md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("fingerprint", String(64)),
    Column("name", String(128)),
    Column("service", String(64)),
    Column("payload", Text),
    Column("received_at", Float),
    Column("job_id", Integer),
)
jobs = Table(
    "triage_jobs",
    md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("status", String(16)),
    Column("group_key", String(128)),
    Column("created_at", Float),
    Column("started_at", Float),
    Column("finished_at", Float),
    Column("report", Text),
    Column("trace", Text),
    Column("error", Text),
)
incidents = Table(
    "incidents",
    md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ref", String(64), unique=True),
    Column("title", String(256)),
    Column("component", String(64)),
    Column("runbook_id", String(64)),
    Column("cause", Text),
    Column("text", Text),
    Column("source", String(16)),
    Column("created_at", Float),
    Column("job_id", Integer),
)
demo_state = Table("demo_state", md, Column("id", Integer, primary_key=True), Column("state", Text))


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kw: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url or url == "sqlite://":
            kw["poolclass"] = StaticPool
        return create_engine(url, **kw)
    return create_engine(url, pool_pre_ping=True)


def init(engine: Engine) -> None:
    md.create_all(engine)


def get_demo_state(engine: Engine) -> DemoState:
    with engine.connect() as c:
        row = c.execute(select(demo_state.c.state).where(demo_state.c.id == 1)).first()
    return DemoState(**json.loads(row[0])) if row else DemoState()


def set_demo_state(engine: Engine, st: DemoState) -> None:
    payload = json.dumps(st.__dict__)
    with engine.begin() as c:
        if c.execute(select(demo_state.c.id).where(demo_state.c.id == 1)).first():
            c.execute(demo_state.update().where(demo_state.c.id == 1).values(state=payload))
        else:
            c.execute(demo_state.insert().values(id=1, state=payload))


def now() -> float:
    return time.time()
