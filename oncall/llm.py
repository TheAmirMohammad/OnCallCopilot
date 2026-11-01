"""LLM adapter. Only StubLLM exists: a deterministic rule engine, NOT a language model.

It scores candidate runbooks by matching their declared log/metric signals against gathered evidence.
A real provider would implement `LLM.draft` and be wrapped by the same citation validator.
"""

import re
from typing import Any, Protocol


class LLM(Protocol):
    name: str

    def draft(self, ctx: dict[str, Any]) -> dict[str, Any]: ...


class StubLLM:
    name = "stub-deterministic"
    MIN_SCORE = 0.5  # below this the report says "inconclusive" instead of guessing

    def draft(self, ctx: dict[str, Any]) -> dict[str, Any]:
        ev: list[dict[str, Any]] = ctx["evidence"]
        hyps, facts = [], []
        for rb in ctx["candidates"]:
            sup: list[str] = []
            con: list[str] = []
            total = 0
            matched = 0
            for sig in rb.get("log_signals", []):
                total += 1
                hit = [
                    e["id"]
                    for e in ev
                    if e["kind"] == "log" and e["service"] == sig["service"] and re.search(sig["pattern"], e["excerpt"])
                ]
                if hit:
                    matched += 1
                    sup += hit[:2]
                    facts.append(
                        {
                            "claim": f"{sig['service']} logs contain '{sig['pattern']}'",
                            "runbook_id": rb["id"],
                            "evidence": hit[:2],
                        }
                    )
            for sig in rb.get("metric_signals", []):
                total += 1
                m = next(
                    (
                        e
                        for e in ev
                        if e["kind"] == "metric" and e["metric"] == sig["metric"] and e["service"] == sig["service"]
                    ),
                    None,
                )
                if m is None:
                    continue
                if m["signal_true"].get(sig["expr"]):
                    matched += 1
                    sup.append(m["id"])
                    facts.append(
                        {
                            "claim": f"{sig['service']} {sig['expr']} (window max {m['max']})",
                            "runbook_id": rb["id"],
                            "evidence": [m["id"]],
                        }
                    )
                else:
                    con.append(m["id"])
            score = round(matched / total, 3) if total else 0.0
            if score and rb["id"] in ctx["human_runbooks"]:
                score = min(1.0, round(score + 0.05, 3))  # tie-break from operator-confirmed past incidents
            if score == 0 and not con:
                continue
            hyps.append(
                {
                    "runbook_id": rb["id"],
                    "component": rb["component"],
                    "statement": rb["cause"],
                    "score": score,
                    "supporting": sorted(set(sup)),
                    "contradicting": sorted(set(con)),
                }
            )
        hyps.sort(key=lambda h: (-h["score"], h["runbook_id"]))
        for i, h in enumerate(hyps, 1):
            h["id"] = f"H{i}"
        top = hyps[0] if hyps else None
        ok = bool(top and top["score"] >= self.MIN_SCORE)
        for i, h in enumerate(hyps):
            h["status"] = (
                "confirmed"
                if ok and i == 0 and h["score"] >= 0.75
                else "plausible"
                if h["score"] >= self.MIN_SCORE
                else "unlikely"
            )
        if ok and top:
            facts = [f for f in facts if f["runbook_id"] == top["runbook_id"]]
            summary = f"Most likely: {top['statement']} (runbook {top['runbook_id']}, signal score {top['score']})."
        else:
            facts = []
            summary = "Inconclusive: no runbook's signals matched strongly enough; do not act on a guess."
        deploy = ctx.get("recent_deploy")
        if deploy:
            hyps.append(
                {
                    "id": f"H{len(hyps) + 1}",
                    "runbook_id": None,
                    "component": deploy["service"],
                    "statement": f"Recent deploy {deploy['service']} {deploy['version']} caused it",
                    "score": 0.0,
                    "status": "unsupported",
                    "supporting": [deploy["evidence"]],
                    "contradicting": [],
                    "note": "Timing only. No log or metric links the deploy to the symptom.",
                }
            )
        steps = []
        if ok and top:
            steps = [
                {"action": a, "requires_approval": True, "evidence": ctx["actions"].get(top["runbook_id"], [])}
                for a in ctx["action_text"].get(top["runbook_id"], [])
            ]
        return {
            "summary": summary,
            "top": top["runbook_id"] if ok and top else None,
            "confidence": top["score"] if top else 0.0,
            "hypotheses": hyps,
            "confirmed_facts": facts,
            "suggested_next_steps": steps,
        }


def get_llm(name: str) -> LLM:
    if name == "stub":
        return StubLLM()
    raise ValueError(f"unknown llm '{name}' (only 'stub' is implemented)")
