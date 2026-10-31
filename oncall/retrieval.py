"""Knowledge loading and BM25 retrieval. Deterministic, no embeddings, no model downloads."""

import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.engine import Engine

from . import db

_TOK = re.compile(r"[a-z0-9_]+")
_STOP = frozenset("a an the of to in on for and or is are was were be by with at as it this that from".split())


def tokenize(text: str) -> list[str]:
    return [t for t in _TOK.findall(text.lower()) if t not in _STOP]


@dataclass
class Chunk:
    id: str  # e.g. rb-slow-queries#symptoms or inc-0001
    kind: str  # runbook | incident | architecture
    doc_id: str  # runbook id / incident ref
    section: str
    text: str
    meta: dict = field(default_factory=dict)  # type: ignore[type-arg]


def parse_markdown(path: Path) -> tuple[dict, str]:  # type: ignore[type-arg]
    raw = path.read_text()
    if raw.startswith("---\n"):
        _, fm, body = raw.split("---\n", 2)
        return yaml.safe_load(fm) or {}, body
    return {}, raw


def chunk_doc(doc_id: str, kind: str, meta: dict, body: str) -> list[Chunk]:  # type: ignore[type-arg]
    out, parts = [], re.split(r"(?m)^## ", body)
    for i, part in enumerate(parts):
        if not part.strip():
            continue
        if i == 0:
            title, text = "overview", part
        else:
            title, _, text = part.partition("\n")
        section = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        out.append(Chunk(f"{doc_id}#{section}", kind, doc_id, section, text.strip(), meta))
    return out


def load_runbooks(kdir: str) -> dict[str, dict]:  # type: ignore[type-arg]
    """runbook id -> front matter (component, cause, signals...)."""
    res = {}
    for p in sorted(Path(kdir, "runbooks").glob("*.md")):
        meta, _ = parse_markdown(p)
        res[meta["id"]] = meta
    return res


def load_chunks(kdir: str, engine: Engine) -> list[Chunk]:
    chunks: list[Chunk] = []
    for sub, kind in (("runbooks", "runbook"), ("architecture", "architecture")):
        for p in sorted(Path(kdir, sub).glob("*.md")):
            meta, body = parse_markdown(p)
            chunks += chunk_doc(meta.get("id", p.stem), kind, meta, body)
    with engine.connect() as c:
        for r in c.execute(select(db.incidents).order_by(db.incidents.c.id)).mappings():
            text = f"{r['title']}. {r['cause']}. {r['text']}"
            chunks.append(
                Chunk(
                    r["ref"],
                    "incident",
                    r["ref"],
                    "incident",
                    text,
                    {
                        "component": r["component"],
                        "runbook": r["runbook_id"],
                        "source": r["source"],
                        "title": r["title"],
                    },
                )
            )
    return chunks


def seed_postmortems(kdir: str, engine: Engine) -> int:
    """Insert shipped postmortems as past incidents (idempotent by ref)."""
    n = 0
    for p in sorted(Path(kdir, "postmortems").glob("*.md")):
        meta, body = parse_markdown(p)
        with engine.begin() as c:
            if c.execute(select(db.incidents.c.id).where(db.incidents.c.ref == meta["id"])).first():
                continue
            c.execute(
                db.incidents.insert().values(
                    ref=meta["id"],
                    title=meta["title"],
                    component=meta["component"],
                    runbook_id=meta.get("runbook"),
                    cause=meta["cause"],
                    text=body.strip(),
                    source="postmortem",
                    created_at=time.time(),
                    job_id=None,
                )
            )
            n += 1
    return n


class BM25:
    def __init__(self, chunks: list[Chunk], k1: float = 1.4, b: float = 0.75) -> None:
        self.chunks, self.k1, self.b = chunks, k1, b
        self.docs = [Counter(tokenize(f"{c.doc_id} {c.section} {c.text}")) for c in chunks]
        self.len = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1.0
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 5, kind: str | None = None) -> list[tuple[Chunk, float]]:
        q = tokenize(query)
        scored = []
        for i, c in enumerate(self.chunks):
            if kind and c.kind != kind:
                continue
            s = 0.0
            for t in q:
                tf = self.docs[i].get(t, 0)
                if tf:
                    s += (
                        self.idf[t]
                        * tf
                        * (self.k1 + 1)
                        / (tf + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
                    )
            if s > 0:
                scored.append((c, s))
        scored.sort(key=lambda x: (-x[1], x[0].id))
        return scored[:k]
