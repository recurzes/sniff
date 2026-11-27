import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.rules import utc_now

KEY = "fake-n8n-intake-key"
AUTH = {"X-API-Key": KEY}


@pytest.fixture
def intake(monkeypatch, tmp_path):
    url = os.environ.get("SUPABASE_URL", "")
    secret = os.environ.get("SUPABASE_SECRET_KEY")
    if urlsplit(url).hostname not in {"localhost", "127.0.0.1", "::1"} or not secret:
        pytest.skip("Set SUPABASE_URL and SUPABASE_SECRET_KEY for a local Supabase stack")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("API_KEY_N8N", KEY)
    monkeypatch.setenv("API_KEY_MAKE", "fake-make-intake-key")
    monkeypatch.setenv("API_KEY_ZAPIER", "fake-zapier-intake-key")
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    get_settings.cache_clear()
    prefix = f"intake-test-{uuid4()}"
    with TestClient(app) as api, httpx2.Client(
        base_url=f"{url.rstrip('/')}/rest/v1", headers={"apikey": secret}, timeout=5
    ) as rest:
        try:
            yield api, rest, prefix
        finally:
            filters = {"external_id": f"like.{prefix}*", "select": "id"}
            for row in rest.get("workflows", params=filters).raise_for_status().json():
                for table in ("incidents", "events", "workflows"):
                    column = "id" if table == "workflows" else "workflow_id"
                    rest.delete(table, params={column: f"eq.{row['id']}"}).raise_for_status()
            get_settings.cache_clear()


def report(external_id: str, **changes):
    return {
        "platform": "n8n",
        "workflow_external_id": external_id,
        "workflow_name": "Demo lead sync",
        "run_id": "demo-run",
        "status": "success",
        "duration_ms": 400,
        **changes,
    }


def incidents_for(rest, workflow_id):
    return rest.get(
        "incidents", params={"workflow_id": f"eq.{workflow_id}", "order": "opened_at.asc,id.asc"}
    ).raise_for_status().json()


def test_bad_reports_are_rejected_even_without_database_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("API_KEY_N8N", KEY)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with TestClient(app) as api:
            invalid = api.post("/events", headers=AUTH, json=report("demo", status="failed"))
            assert (invalid.status_code, invalid.json()["code"]) == (422, "validation_error")
            rejected = api.post("/events", headers=AUTH, json=report("demo", platform="make"))
            assert (rejected.status_code, rejected.json()["code"]) == (403, "forbidden")
            unavailable = api.post("/events", headers=AUTH, json=report("demo"))
            assert (unavailable.status_code, unavailable.json()["code"]) == (503, "service_unavailable")
    finally:
        get_settings.cache_clear()


def test_retry_returns_the_original_event_and_preserves_the_workflow(intake):
    api, rest, prefix = intake
    payload = report(prefix, status="error", error_message="é" * 1000, debug_body="private demo data")
    first = api.post("/events", headers=AUTH, json=payload).raise_for_status().json()
    assert first["error_message"] == "é" * 300
    assert datetime.fromisoformat(first["received_at"]).utcoffset() == timedelta(0)
    assert api.post("/events", headers=AUTH, json=payload).json() == first

    changed = report(prefix, workflow_name="Retry rename", duration_ms=2000)
    assert api.post("/events", headers=AUTH, json=changed).json() == first
    filters = {"workflow_id": f"eq.{first['workflow_id']}"}
    events = rest.get("events", params=filters).raise_for_status().json()
    assert len(events) == 1
    assert "debug_body" not in events[0]
    incident, = incidents_for(rest, first["workflow_id"])
    assert incident["type"] == "failure"
    assert incident["severity"] == "normal"
    assert incident["alert_count"] == 0
    assert incident["details"] == {"occurrence_count": 1, "error_message": "é" * 300}
    workflows = api.get("/workflows", headers=AUTH).raise_for_status().json()
    workflow = next(row for row in workflows if row["id"] == first["workflow_id"])
    assert workflow["name"] == "Demo lead sync"


@pytest.mark.parametrize("existing_workflow", [False, True])
def test_simultaneous_duplicate_reports_store_one_event(intake, existing_workflow):
    api, rest, prefix = intake
    if existing_workflow:
        api.post("/events", headers=AUTH, json=report(prefix, run_id="older-run")).raise_for_status()

    barrier = Barrier(2, timeout=5)

    def send_report():
        barrier.wait()
        return api.post("/events", headers=AUTH, json=report(prefix, status="error")).raise_for_status().json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(send_report) for _ in range(2))
        assert first.result() == second.result()

    filters = {"workflow_id": f"eq.{first.result()['workflow_id']}", "run_id": "eq.demo-run"}
    assert len(rest.get("events", params=filters).raise_for_status().json()) == 1
    assert len(rest.get("workflows", params={"external_id": f"eq.{prefix}"}).raise_for_status().json()) == 1
    incident, = incidents_for(rest, first.result()["workflow_id"])
    assert (incident["type"], incident["details"]["occurrence_count"]) == ("failure", 1)


def test_two_workflows_can_report_the_same_run_id(intake):
    api, rest, prefix = intake
    events = [
        api.post("/events", headers=AUTH, json=report(f"{prefix}-{suffix}")).raise_for_status().json()
        for suffix in ("first", "second")
    ]
    assert events[0]["run_id"] == events[1]["run_id"]
    assert events[0]["id"] != events[1]["id"]
    assert events[0]["workflow_id"] != events[1]["workflow_id"]
    ids = ",".join(event["id"] for event in events)
    assert len(rest.get("events", params={"id": f"in.({ids})"}).raise_for_status().json()) == 2


def test_intake_validates_auth_and_reports(intake):
    api, rest, prefix = intake
    for method, path in [("POST", "/events"), ("GET", "/workflows"), ("PATCH", f"/workflows/{uuid4()}")]:
        response = api.request(method, path)
        assert response.status_code == 401
        assert response.json()["code"] == "unauthorized"

    rejected = api.post("/events", headers=AUTH, json=report(prefix, platform="make"))
    assert rejected.status_code == 403
    assert rejected.json()["code"] == "forbidden"

    for invalid in ({"status": "failed"}, {"platform": "other"}, {"duration_ms": -1}, {"run_id": "  "}):
        response = api.post("/events", headers=AUTH, json=report(prefix, **invalid))
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"
    assert rest.get("workflows", params={"external_id": f"eq.{prefix}"}).raise_for_status().json() == []

    keys = {"n8n": KEY, "make": "fake-make-intake-key", "zapier": "fake-zapier-intake-key"}
    ids = set()
    for platform, key in keys.items():
        event = api.post(
            "/events", headers={"X-API-Key": key}, json=report(prefix, platform=platform),
        ).raise_for_status().json()
        ids.add(event["workflow_id"])
    assert len(ids) == 3


def test_workflow_patch_updates_only_sent_fields(intake):
    api, _, prefix = intake
    event = api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()
    path = f"/workflows/{event['workflow_id']}"
    assert api.patch(f"/workflows/{uuid4()}", headers=AUTH, json={"severity": "low"}).status_code == 404
    for invalid in ({"severity": "urgent"}, {"grace_minutes": None}, {"name": "rename"}, {"muted_until": "2027-01-01T00:00:00"}):
        response = api.patch(path, headers=AUTH, json=invalid)
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"

    mute = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    changes = {
        "expected_every_minutes": 60, "grace_minutes": 5, "max_duration_seconds": 30,
        "severity": "critical", "muted_until": mute,
    }
    configured = api.patch(path, headers=AUTH, json=changes).raise_for_status().json()
    for key, value in changes.items():
        if key == "muted_until":
            assert datetime.fromisoformat(configured[key]) == datetime.fromisoformat(value)
        else:
            assert configured[key] == value
    assert api.post("/events", headers=AUTH, json=report(prefix, run_id="while-muted")).status_code == 200
    assert api.patch(path, headers=AUTH, json={}).raise_for_status().json() == configured
    reset = {"expected_every_minutes": None, "max_duration_seconds": None, "muted_until": None}
    assert api.patch(path, headers=AUTH, json=reset).raise_for_status().json() == {**configured, **reset}


def test_workflow_health_reports_latest_event_and_incident_priority(intake):
    api, rest, prefix = intake
    events = {}
    for label in ("red", "silent", "green"):
        external_id = f"{prefix}-{label}"
        older_status = "error" if label == "green" else "success"
        latest_status = "error" if label == "red" else "success"
        api.post(
            "/events", headers=AUTH, json=report(external_id, run_id="older-run", status=older_status)
        ).raise_for_status()
        events[label] = api.post(
            "/events", headers=AUTH, json=report(external_id, status=latest_status)
        ).raise_for_status().json()

    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    for label in ("red", "silent"):
        workflow_id = events[label]["workflow_id"]
        api.patch(f"/workflows/{workflow_id}", headers=AUTH, json={"expected_every_minutes": 60, "grace_minutes": 5}).raise_for_status()
        rest.patch("events", params={"workflow_id": f"eq.{workflow_id}"}, json={"received_at": old}).raise_for_status()
    red_id = events["red"]["workflow_id"]
    rest.patch(
        "incidents", params={"workflow_id": f"eq.{red_id}", "type": "eq.failure"},
        json={"status": "acknowledged"},
    ).raise_for_status()
    rest.post("workflows", json={
        "platform": "n8n", "external_id": f"{prefix}-never", "name": "Never reported demo",
        "expected_every_minutes": 60, "created_at": old,
    }).raise_for_status()

    rows = api.get("/workflows", headers=AUTH).raise_for_status().json()
    by_external_id = {row["external_id"]: row for row in rows}
    for label in ("red", "silent", "green"):
        assert by_external_id[f"{prefix}-{label}"]["health"] == label
    green = by_external_id[f"{prefix}-green"]
    assert green["last_event_status"] == "success"
    assert green["last_event_at"] == events["green"]["received_at"]
    never = by_external_id[f"{prefix}-never"]
    assert (never["health"], never["last_event_status"], never["last_event_at"]) == ("silent", None, None)


def test_failure_repeats_and_escalates_at_three_errors(intake):
    api, rest, prefix = intake
    opened_ids = {}
    for number in range(1, 6):
        payload = report(prefix, run_id=f"failure-{number}", status="error", error_message=f"Error {number}")
        event = api.post("/events", headers=AUTH, json=payload).raise_for_status().json()
        assert api.post("/events", headers=AUTH, json=payload).json() == event

        incidents = incidents_for(rest, event["workflow_id"])
        expected_types = ["failure"] if number < 3 else ["failure", "repeated_failure"]
        assert [incident["type"] for incident in incidents] == expected_types
        for incident in incidents:
            kind = incident["type"]
            assert incident["id"] == opened_ids.setdefault(kind, incident["id"])
            assert incident["status"] == ("acknowledged" if kind == "failure" and number > 1 else "open")
            assert incident["severity"] == ("normal" if kind == "failure" else "critical")
            assert incident["details"] == {"occurrence_count": number, "error_message": f"Error {number}"}
            assert incident["alert_count"] == 0
            assert not incident["resolved_alert_pending"]
        if number == 1:
            rest.patch(
                "incidents", params={"id": f"eq.{opened_ids['failure']}"}, json={"status": "acknowledged"}
            ).raise_for_status()


def test_success_resolves_open_and_acknowledged_incidents_and_resets_streak(intake):
    api, rest, prefix = intake
    for number in range(3):
        failure = api.post(
            "/events", headers=AUTH, json=report(prefix, run_id=f"failure-{number}", status="error")
        ).raise_for_status().json()

    workflow_id = failure["workflow_id"]
    old_failure, _ = incidents_for(rest, workflow_id)
    rest.patch("incidents", params={"id": f"eq.{old_failure['id']}"}, json={"status": "acknowledged"}).raise_for_status()
    rest.post("incidents", json={"workflow_id": workflow_id, "type": "missed_run"}).raise_for_status()

    recovery = report(prefix, run_id="recovery")
    event = api.post("/events", headers=AUTH, json=recovery).raise_for_status().json()
    all_resolved = incidents_for(rest, workflow_id)
    assert {row["type"] for row in all_resolved} == {"failure", "repeated_failure", "missed_run"}
    for row in all_resolved:
        assert row["status"] == "resolved"
        assert row["resolved_alert_pending"]
        assert datetime.fromisoformat(row["resolved_at"]) == datetime.fromisoformat(event["received_at"])

    for number in range(2):
        api.post(
            "/events", headers=AUTH, json=report(prefix, run_id=f"new-failure-{number}", status="error")
        ).raise_for_status()

    assert api.post("/events", headers=AUTH, json=recovery).json() == event
    incidents = incidents_for(rest, workflow_id)
    assert incidents[:3] == all_resolved
    reopened, = incidents[3:]
    assert (reopened["type"], reopened["status"]) == ("failure", "open")
    assert reopened["id"] != old_failure["id"]
    assert reopened["ack_token"] != old_failure["ack_token"]
    assert reopened["details"]["occurrence_count"] == 2


def test_simultaneous_distinct_errors_cross_escalation_threshold_once(intake):
    api, rest, prefix = intake
    barrier = Barrier(3, timeout=5)

    def send_error(number):
        barrier.wait()
        return api.post(
            "/events", headers=AUTH, json=report(prefix, run_id=f"concurrent-{number}", status="error")
        ).raise_for_status().json()

    with ThreadPoolExecutor(max_workers=3) as pool:
        events = list(pool.map(send_error, range(3)))

    assert len({row["id"] for row in events}) == 3
    assert len({row["workflow_id"] for row in events}) == 1
    incidents = incidents_for(rest, events[0]["workflow_id"])
    assert {row["type"]: row["details"]["occurrence_count"] for row in incidents} == {
        "failure": 3, "repeated_failure": 3,
    }


def test_slow_runs_count_and_resolve_only_on_a_timed_success_within_limit(intake):
    api, rest, prefix = intake
    event = api.post("/events", headers=AUTH, json=report(prefix, duration_ms=40_000)).raise_for_status().json()
    workflow_id = event["workflow_id"]
    assert incidents_for(rest, workflow_id) == []
    api.patch(f"/workflows/{workflow_id}", headers=AUTH, json={"max_duration_seconds": 30}).raise_for_status()

    for run_id, duration in [("first-slow", 30_001), ("second-slow", 31_000), ("untimed", None)]:
        api.post("/events", headers=AUTH, json=report(prefix, run_id=run_id, duration_ms=duration)).raise_for_status()
    slow, = incidents_for(rest, workflow_id)
    assert (slow["type"], slow["status"], slow["severity"]) == ("slow_run", "open", "low")
    assert slow["details"] == {"occurrence_count": 2, "max_duration_seconds": 30, "duration_ms": 31_000}

    api.post("/events", headers=AUTH, json=report(prefix, run_id="failed", status="error", duration_ms=1)).raise_for_status()
    assert incidents_for(rest, workflow_id)[0] == slow
    recovered = api.post(
        "/events", headers=AUTH, json=report(prefix, run_id="recovered", duration_ms=30_000)
    ).raise_for_status().json()
    resolved, _ = incidents_for(rest, workflow_id)
    assert resolved["id"] == slow["id"]
    assert resolved["status"] == "resolved"
    assert resolved["resolved_alert_pending"]
    assert datetime.fromisoformat(resolved["resolved_at"]) == datetime.fromisoformat(recovered["received_at"])


def test_evaluate_uses_fake_clock_latest_report_and_grace(intake, monkeypatch):
    api, rest, prefix = intake
    start = datetime(2000, 1, 1, tzinfo=UTC)
    evaluated_at = start
    monkeypatch.setitem(app.dependency_overrides, utc_now, lambda: evaluated_at)
    unauthorized = api.post("/evaluate")
    assert (unauthorized.status_code, unauthorized.json()["code"]) == (401, "unauthorized")

    ids = {}
    for label, interval, grace in [("hourly", 60, 5), ("recent", 60, 5), ("daily", 1440, 10), ("unset", None, 0)]:
        workflow, = rest.post(
            "workflows", headers={"Prefer": "return=representation"}, json={
                "platform": "n8n", "name": f"Demo {label}", "external_id": f"{prefix}-{label}",
                "expected_every_minutes": interval, "grace_minutes": grace,
                "severity": "critical", "created_at": start.isoformat(),
            },
        ).raise_for_status().json()
        ids[label] = workflow["id"]

    recent_event_at = start + timedelta(minutes=30)
    rest.post("events", json={
        "workflow_id": ids["recent"], "run_id": "recent", "status": "success",
        "received_at": recent_event_at.isoformat(),
    }).raise_for_status()

    for minute in (64, 65):
        evaluated_at = start + timedelta(minutes=minute)
        assert api.post("/evaluate", headers=AUTH).raise_for_status().json() == {
            "missed_run_opened": 0, "alerts_sent": 0, "alerts_failed": 0,
        }

    evaluated_at = start + timedelta(minutes=66)
    barrier = Barrier(2, timeout=5)

    def evaluate():
        barrier.wait()
        return api.post("/evaluate", headers=AUTH).raise_for_status().json()["missed_run_opened"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(evaluate) for _ in range(2))
        assert sorted([first.result(), second.result()]) == [0, 1]

    for minute, count in [(66, 0), (95, 0), (96, 1), (1450, 0), (1451, 1)]:
        evaluated_at = start + timedelta(minutes=minute)
        assert api.post("/evaluate", headers=AUTH).raise_for_status().json() == {
            "missed_run_opened": count, "alerts_sent": 0, "alerts_failed": 0,
        }

    hourly, = incidents_for(rest, ids["hourly"])
    assert (hourly["type"], hourly["severity"], hourly["status"]) == ("missed_run", "critical", "open")
    assert hourly["details"] == {"occurrence_count": 1, "last_event_at": None}
    assert datetime.fromisoformat(hourly["opened_at"]) == start + timedelta(minutes=66)
    recent, = incidents_for(rest, ids["recent"])
    assert datetime.fromisoformat(recent["details"]["last_event_at"]) == recent_event_at
    assert len(incidents_for(rest, ids["daily"])) == 1
    assert incidents_for(rest, ids["unset"]) == []
