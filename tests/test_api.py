import json
from pathlib import Path

from oncall import service
from oncall.cli import main
from tests.conftest import ADMIN, WEBHOOK

ALERT = {
    "alerts": [
        {
            "labels": {"alertname": "HighLatencyP95", "service": "web", "env": "prod"},
            "annotations": {"summary": "p95 high"},
        }
    ]
}


def _run(client):
    app = client.app
    service.run_pending(app.state.engine, app.state.settings)


def test_healthz_and_metrics(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert "oncall_tool_calls_total" in client.get("/metrics").text


def test_webhook_requires_token(client):
    assert client.post("/v1/alerts", json=ALERT).status_code == 401
    assert client.post("/v1/alerts", json=ALERT, headers={"Authorization": "Bearer nope"}).status_code == 401


def test_end_to_end_fault_triage_and_resolution(client):
    r = client.post("/v1/demo/fault", json={"fault": "pool_exhausted"}, headers=ADMIN)
    assert r.status_code == 200
    job = client.post("/v1/alerts", json=ALERT, headers=WEBHOOK).json()["job_ids"][0]
    assert client.get(f"/v1/triage/{job}").json()["status"] == "queued"
    # resolving before triage finishes is refused
    body = {"component": "web", "cause": "pool too small for burst", "runbook_id": "rb-pool-exhausted"}
    assert client.post(f"/v1/triage/{job}/resolve", json=body, headers=ADMIN).status_code == 409
    _run(client)
    got = client.get(f"/v1/triage/{job}").json()
    assert got["status"] == "done"
    assert got["report"]["verdict"]["runbook_id"] == "rb-pool-exhausted"
    assert client.post(f"/v1/triage/{job}/resolve", json=body, headers={}).status_code == 401
    r = client.post(f"/v1/triage/{job}/resolve", json=body, headers=ADMIN)
    assert r.status_code == 201 and r.json() == {"incident_ref": f"inc-job-{job}"}
    assert client.post(f"/v1/triage/{job}/resolve", json=body, headers=ADMIN).status_code == 409


def test_resolved_incident_is_retrieved_next_time(client):
    client.post("/v1/demo/fault", json={"fault": "disk_full"}, headers=ADMIN)
    a = {"alerts": [{"labels": {"alertname": "JobsFailing", "service": "worker", "env": "staging"}}]}
    job = client.post("/v1/alerts", json=a, headers=WEBHOOK).json()["job_ids"][0]
    _run(client)
    body = {"component": "worker", "cause": "zebra-log rotation cron disabled filled the spool volume"}
    ref = client.post(f"/v1/triage/{job}/resolve", json=body, headers=ADMIN).json()["incident_ref"]
    a["alerts"][0]["labels"]["env"] = "prod"  # different group key -> new job
    job2 = client.post("/v1/alerts", json=a, headers=WEBHOOK).json()["job_ids"][0]
    _run(client)
    similar = client.get(f"/v1/triage/{job2}").json()["report"]["similar_incidents"]
    assert ref in json.dumps(similar)


def test_unknown_job_404(client):
    assert client.get("/v1/triage/999").status_code == 404
    body = {"component": "web", "cause": "whatever cause"}
    assert client.post("/v1/triage/999/resolve", json=body, headers=ADMIN).status_code == 404


def test_committed_openapi_matches_app():
    assert Path("docs/openapi.json").exists()
    assert main(["openapi", "--check"]) == 0
