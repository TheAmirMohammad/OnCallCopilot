"""Triage pipeline: retrieve -> gather evidence with read-only tools -> draft -> validate citations."""

import re
import time
from typing import Any

from sqlalchemy.engine import Engine

from . import retrieval as rt
from .config import Settings
from .demo import SERVICES, DemoSystem
from .llm import LLM
from .metrics import CLAIMS_REJECTED
from .tools import ReadOnlyTools, eval_metric_signal

TOP_K = 8


def triage(
    alerts: list[dict[str, Any]], system: DemoSystem, engine: Engine, settings: Settings, llm: LLM
) -> dict[str, Any]:
    t0 = time.monotonic()
    tools = ReadOnlyTools(system, settings)
    trace: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    not_checked = [
        "Application traces, config and DB internals are not accessible to this tool set.",
        "No write or remediation action was executed; all next steps need human approval.",
    ]

    def add(kind: str, ref: str, excerpt: str, **extra: Any) -> str:
        eid = f"E{len(evidence) + 1}"
        evidence.append({"id": eid, "kind": kind, "ref": ref, "excerpt": excerpt, **extra})
        return eid

    def budget_ok() -> bool:
        if len(trace) >= settings.max_tool_calls or time.monotonic() - t0 > settings.time_budget_s:
            if "Tool-call or time budget reached; investigation stopped early." not in not_checked:
                not_checked.append("Tool-call or time budget reached; investigation stopped early.")
            return False
        return True

    def call(name: str, **args: Any) -> dict[str, Any] | None:
        if not budget_ok():
            return None
        out = tools.call(name, **args)
        trace.append(
            {
                "tool": name,
                "args": args,
                "ok": out.get("ok", False),
                "truncated": out.get("truncated", False),
                "redactions": out.get("redactions", 0),
            }
        )
        return out

    # 1. retrieval from the alert text
    query = " ".join(f"{a.get('alertname', '')} {a.get('service', '')} {a.get('summary', '')}" for a in alerts)
    chunks = rt.load_chunks(settings.knowledge_dir, engine)
    index = rt.BM25(chunks)
    hits = index.search(query, TOP_K)
    runbooks = rt.load_runbooks(settings.knowledge_dir)

    # 2. evidence: health + deployments + warn/error logs per service
    for svc in SERVICES:
        h = call("check_health", service=svc)
        if h and h["ok"]:
            add("health", f"check_health:{svc}", f"{svc}: {h['status']} - {h['detail']}", service=svc)
    d = call("list_deployments", limit=5)
    recent_deploy = None
    if d and d["ok"]:
        for dep in d["deployments"]:
            age = d["now"] - float(dep["ts"])
            if age < 30 * 60:
                eid = add(
                    "deploy",
                    "list_deployments",
                    f"{dep['service']} {dep['version']} deployed {int(age // 60)} min ago ({dep['note']})",
                    service=dep["service"],
                )
                recent_deploy = {"service": dep["service"], "version": dep["version"], "evidence": eid}
    err_text = []
    for svc in SERVICES:
        r = call("query_logs", service=svc, window_minutes=30, min_level="WARN", limit=10)
        if not r or not r["ok"]:
            continue
        if r["truncated"]:
            not_checked.append(
                f"{svc} logs: {r['matched_total']} WARN+ lines matched, only the latest {len(r['lines'])} were read."
            )
        seen: set[str] = set()
        for ln in r["lines"]:
            key = re.sub(r"\d+", "N", ln["msg"])
            if key in seen:
                continue
            seen.add(key)
            add("log", f"query_logs:{svc}:{ln['ts']}", f"[{ln['level']}] {ln['msg']}", service=svc, ts=ln["ts"])
            err_text.append(ln["msg"])

    # 3. second retrieval using what the logs said, then pick candidates
    hits = index.search(query + " " + " ".join(err_text[:6]), TOP_K)
    cand_ids = {c.doc_id for c, _ in hits if c.kind == "runbook" and c.doc_id in runbooks}
    cand_ids |= {c.meta["runbook"] for c, _ in hits if c.kind == "incident" and c.meta.get("runbook") in runbooks}
    candidates = [
        runbooks[i] for i in sorted(cand_ids) if "metric_signals" in runbooks[i] or "log_signals" in runbooks[i]
    ]
    cand_ids = {c["id"] for c in candidates}

    # 4. metrics those runbooks care about
    wanted = sorted({(s["service"], s["metric"]) for c in candidates for s in c.get("metric_signals", [])})
    for svc, metric in wanted:
        r = call("query_metrics", metric=metric, service=svc, window_minutes=30)
        if not r or not r["ok"]:
            continue
        sigs = {
            s["expr"]: eval_metric_signal(s["expr"], r)
            for c in candidates
            for s in c.get("metric_signals", [])
            if s["metric"] == metric and s["service"] == svc
        }
        add(
            "metric",
            f"query_metrics:{svc}:{metric}",
            f"{metric} window max={r['max']} last={r['last']} baseline_mean={r['baseline_mean']}",
            service=svc,
            metric=metric,
            max=r["max"],
            signal_true=sigs,
            window=r["window"],
        )

    # 5. similar past incidents (learning loop) + runbook text for citations
    similar = []
    for c, score in index.search(query + " " + " ".join(err_text[:6]), 3, kind="incident"):
        eid = add("incident", c.id, f"{c.meta['title']} (source={c.meta['source']}, runbook={c.meta.get('runbook')})")
        similar.append(
            {
                "ref": c.id,
                "title": c.meta["title"],
                "source": c.meta["source"],
                "score": round(score, 3),
                "evidence": eid,
            }
        )
    human_rb = {
        c.meta.get("runbook") for c, _ in index.search(query, 20, kind="incident") if c.meta["source"] == "human"
    }
    actions: dict[str, list[str]] = {}
    action_text: dict[str, list[str]] = {}
    # section slug without the "(human executes)" suffix, e.g. "rb-x#suggested-actions"
    rb_chunks = {c.id.removesuffix("-human-executes"): c for c in chunks if c.kind == "runbook"}
    rb_eids: dict[str, str] = {}
    for rid in cand_ids:
        for sec in ("symptoms", "checks", "suggested-actions"):
            ch = rb_chunks.get(f"{rid}#{sec}")
            if ch:
                rb_eids[sec] = add("runbook", ch.id, ch.text[:300])
        sa = rb_chunks.get(f"{rid}#suggested-actions")
        if sa:
            action_text[rid] = [
                " ".join(s.split()).rstrip(".") + "."
                for s in re.split(r"\.\s", sa.text)
                if s.strip() and "human executes" not in s
            ]
            actions[rid] = [rb_eids["suggested-actions"]]

    # 6. draft + validate every claim
    draft = llm.draft(
        {
            "evidence": evidence,
            "candidates": candidates,
            "recent_deploy": recent_deploy,
            "human_runbooks": human_rb,
            "actions": actions,
            "action_text": action_text,
        }
    )
    ids = {e["id"] for e in evidence}
    rejected: list[dict[str, Any]] = []

    def valid(item: dict[str, Any], key: str, what: str) -> bool:
        cites = item.get(key, [])
        if cites and all(c in ids for c in cites):
            return True
        rejected.append(
            {
                "claim": item.get("claim") or item.get("action") or item.get("statement"),
                "reason": f"{what} has no resolvable evidence citation",
            }
        )
        return False

    facts = [f for f in draft["confirmed_facts"] if valid(f, "evidence", "fact")]
    steps = [s for s in draft["suggested_next_steps"] if valid(s, "evidence", "step")]
    hyps = [
        h
        for h in draft["hypotheses"]
        if h["status"] in ("unlikely", "unsupported") or valid(h, "supporting", "hypothesis")
    ]
    if rejected:
        CLAIMS_REJECTED.inc(len(rejected))
    top = draft["top"]
    verdict = {
        "status": "diagnosed" if top else "inconclusive",
        "runbook_id": top,
        "component": runbooks[top]["component"] if top else None,
        "confidence": draft["confidence"],
    }
    if top and not facts:
        verdict = {"status": "inconclusive", "runbook_id": None, "component": None, "confidence": 0.0}
    return {
        "alerts": [{k: a.get(k) for k in ("alertname", "service", "summary")} for a in alerts],
        "llm": llm.name,
        "summary": draft["summary"]
        if verdict["status"] == "diagnosed"
        else "Inconclusive: no runbook's signals matched strongly enough; do not act on a guess.",
        "verdict": verdict,
        "confirmed_facts": facts,
        "hypotheses": hyps,
        "suggested_next_steps": steps,
        "not_checked": not_checked,
        "similar_incidents": similar,
        "evidence": evidence,
        "rejected_claims": rejected,
        "tool_trace": trace,
        "elapsed_s": round(time.monotonic() - t0, 4),
    }
