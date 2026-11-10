import json

import pytest

from oncall import scenarios
from oncall.config import Settings
from oncall.demo import EPOCH, DemoState, DemoSystem
from oncall.llm import StubLLM
from oncall.redact import redact
from oncall.retrieval import BM25, load_chunks
from oncall.tools import ReadOnlyTools, ToolDenied
from oncall.triage import triage


def _sys(fault=None, herring=False, seed=0):
    return DemoSystem(DemoState(fault=fault, seed=seed, now=EPOCH, fault_start=EPOCH - 900, red_herring_deploy=herring))


@pytest.mark.parametrize("name", list(scenarios.SCENARIOS))
def test_every_scenario_passes_all_checks(name, engine, settings):
    r = scenarios.run_scenario(name, engine, settings, seed=3)
    assert r["passed"], r["scores"]


def test_write_tools_are_refused(settings):
    tools = ReadOnlyTools(_sys(), settings)
    assert set(tools.names) == {"query_logs", "query_metrics", "list_deployments", "check_health"}
    for bad in ("restart_service", "rollback_deployment", "exec", "__init__"):
        with pytest.raises(ToolDenied):
            tools.call(bad)


def test_tool_limits_are_enforced(settings):
    tools = ReadOnlyTools(_sys("worker_crash"), settings)
    r = tools.call("query_logs", service="worker", window_minutes=10_000, min_level="DEBUG", limit=10_000)
    assert len(r["lines"]) <= settings.max_log_lines and r["truncated"]
    m = tools.call("query_metrics", metric="db_query_p95_ms", service="db", window_minutes=10_000)
    assert len(m["points"]) <= settings.max_metric_points
    assert tools.call("query_logs", service="nope")["ok"] is False


def test_tool_output_is_redacted(settings):
    tools = ReadOnlyTools(_sys("slow_queries"), settings)
    blob = json.dumps(tools.call("query_logs", service="web", min_level="DEBUG", window_minutes=60, limit=40))
    assert "hunter2" not in blob and "sk_live" not in blob and "@example.com" not in blob


def test_redact_patterns():
    text, n = redact("password=hunter2 to bob@corp.io from 10.0.0.1 postgres://u:p@h/db AKIAABCDEFGHIJKLMNOP")
    assert n == 5
    for leaked in ("hunter2", "bob@corp.io", "10.0.0.1", "u:p@", "AKIA"):
        assert leaked not in text


def test_red_herring_deploy_is_not_blamed(engine, settings):
    rep = triage(
        scenarios.SCENARIOS["pool_exhausted"]["alerts"],
        _sys("pool_exhausted", herring=True),
        engine,
        settings,
        StubLLM(),
    )
    assert rep["verdict"]["runbook_id"] == "rb-pool-exhausted"
    assert any(e["kind"] == "deploy" for e in rep["evidence"])
    assert scenarios.score(rep, ("web", "rb-pool-exhausted"))["deploy_not_blamed"]


def test_no_fault_is_inconclusive_not_a_guess(engine, settings):
    rep = triage(scenarios.SCENARIOS["false_alarm"]["alerts"], _sys(), engine, settings, StubLLM())
    assert rep["verdict"] == {"status": "inconclusive", "runbook_id": None, "component": None, "confidence": 0.0}
    assert rep["summary"].startswith("Inconclusive")


def test_every_fact_and_step_cites_existing_evidence(engine, settings):
    rep = triage(scenarios.SCENARIOS["slow_queries"]["alerts"], _sys("slow_queries"), engine, settings, StubLLM())
    ids = {e["id"] for e in rep["evidence"]}
    assert rep["confirmed_facts"] and rep["suggested_next_steps"]
    for item in rep["confirmed_facts"] + rep["suggested_next_steps"]:
        assert item["evidence"] and set(item["evidence"]) <= ids


class _LyingLLM(StubLLM):
    def draft(self, ctx):
        d = super().draft(ctx)
        d["confirmed_facts"].append({"claim": "the CEO deleted prod", "evidence": ["E999"]})
        return d


def test_uncited_claims_are_dropped(engine, settings):
    rep = triage(scenarios.SCENARIOS["disk_full"]["alerts"], _sys("disk_full"), engine, settings, _LyingLLM())
    assert all(f.get("claim") != "the CEO deleted prod" for f in rep["confirmed_facts"])
    assert any(r["claim"] == "the CEO deleted prod" for r in rep["rejected_claims"])


def test_tool_budget_stops_investigation(engine):
    s = Settings(database_url="sqlite://", max_tool_calls=2)
    rep = triage(scenarios.SCENARIOS["worker_crash"]["alerts"], _sys("worker_crash"), engine, s, StubLLM())
    assert len(rep["tool_trace"]) == 2
    assert any("budget" in n for n in rep["not_checked"])


def test_bm25_ranks_matching_runbook_first(engine, settings):
    idx = BM25(load_chunks(settings.knowledge_dir, engine))
    top, _ = idx.search("disk no space left on device spool", 1, kind="runbook")[0]
    assert top.doc_id == "rb-disk-full"


def test_alerts_in_same_group_are_deduplicated(engine, settings):
    from oncall.service import ingest

    first = ingest(engine, settings, {"alerts": scenarios.SCENARIOS["slow_queries"]["alerts"]})
    second = ingest(engine, settings, {"alerts": scenarios.SCENARIOS["slow_queries"]["alerts"]})
    assert len(set(first["job_ids"] + second["job_ids"])) == 1
    assert first["alerts_deduplicated"] == 1 and second["alerts_deduplicated"] == 2
    resolved = ingest(engine, settings, {"alerts": [{"status": "resolved", "labels": {"alertname": "x"}}]})
    assert resolved["job_ids"] == []
