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
        return api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(send_report) for _ in range(2))
        assert first.result() == second.result()

    filters = {"workflow_id": f"eq.{first.result()['workflow_id']}", "run_id": "eq.demo-run"}
    assert len(rest.get("events", params=filters).raise_for_status().json()) == 1
    assert len(rest.get("workflows", params={"external_id": f"eq.{prefix}"}).raise_for_status().json()) == 1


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
        api.post("/events", headers=AUTH, json=report(external_id, run_id="older-run")).raise_for_status()
        events[label] = api.post("/events", headers=AUTH, json=report(external_id, status="error")).raise_for_status().json()

    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    for label in ("red", "silent"):
        workflow_id = events[label]["workflow_id"]
        api.patch(f"/workflows/{workflow_id}", headers=AUTH, json={"expected_every_minutes": 60, "grace_minutes": 5}).raise_for_status()
        rest.patch("events", params={"workflow_id": f"eq.{workflow_id}"}, json={"received_at": old}).raise_for_status()
    red_id = events["red"]["workflow_id"]
    rest.post("incidents", json={"workflow_id": red_id, "type": "failure", "status": "acknowledged"}).raise_for_status()
    rest.post("workflows", json={
        "platform": "n8n", "external_id": f"{prefix}-never", "name": "Never reported demo",
        "expected_every_minutes": 60, "created_at": old,
    }).raise_for_status()

    rows = api.get("/workflows", headers=AUTH).raise_for_status().json()
    by_external_id = {row["external_id"]: row for row in rows}
    for label in ("red", "silent", "green"):
        assert by_external_id[f"{prefix}-{label}"]["health"] == label
    green = by_external_id[f"{prefix}-green"]
    assert green["last_event_status"] == "error"
    assert green["last_event_at"] == events["green"]["received_at"]
    never = by_external_id[f"{prefix}-never"]
    assert (never["health"], never["last_event_status"], never["last_event_at"]) == ("silent", None, None)
