import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.alerts import build_alert, get_alert_http
from app.config import get_settings
from app.main import app
from app.rules import utc_now
from test_intake import AUTH, incidents_for, intake, report


@pytest.mark.parametrize("kind", ["opened", "reminder", "resolved"])
def test_build_alert(kind):
    now = datetime(2026, 11, 27, 0, tzinfo=UTC)
    incident = {
        "id": "demo-incident", "type": "failure", "severity": "normal", "ack_token": "fake-token",
        "details": {"occurrence_count": 4, "error_message": "x" * 350},
    }
    workflow = {"name": "Demo sync", "client": "Example Client", "muted_until": now.isoformat()}
    assert build_alert(incident, workflow, kind, now) == {
        "incident_id": "demo-incident", "kind": kind, "type": "failure", "severity": "normal",
        "workflow": "Demo sync", "client": "Example Client", "error_message": "x" * 300,
        "occurrence_count": 4, "ack_token": "fake-token",
    }
    workflow["muted_until"] = (now + timedelta(seconds=1)).isoformat()
    assert build_alert(incident, workflow, kind, now) is None


@pytest.fixture
def alerts(intake, monkeypatch):
    api, _, _ = intake
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://alerts.example.com/webhook")
    monkeypatch.setenv("ALERT_WEBHOOK_SECRET", "fake-alert-webhook-secret")
    monkeypatch.setenv("ALERT_COOLDOWN_MINUTES", "60")
    get_settings.cache_clear()
    calls = []
    outcomes = []

    async def webhook(request):
        assert request.method == "POST"
        assert str(request.url) == "https://alerts.example.com/webhook"
        assert request.headers["X-Sniff-Webhook-Secret"] == "fake-alert-webhook-secret"
        assert "apikey" not in request.headers
        calls.append(json.loads(request.content))
        outcome = outcomes.pop(0) if outcomes else 200
        if isinstance(outcome, Exception):
            raise outcome
        return httpx2.Response(outcome)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(webhook))
    monkeypatch.setitem(app.dependency_overrides, get_alert_http, lambda: client)
    try:
        yield calls, outcomes
    finally:
        api.portal.call(client.aclose)


@pytest.mark.parametrize("failure", [500, 204, httpx2.ReadTimeout("fake timeout")])
def test_evaluate_retries_failed_opening_and_uses_confirmed_delivery_for_cooldown(
    intake, alerts, monkeypatch, failure,
):
    api, rest, prefix = intake
    calls, outcomes = alerts
    outcomes.extend([failure, failure])
    run = api.post("/events", headers=AUTH, json=report(prefix, status="error", error_message="Demo error"))
    workflow_id = run.raise_for_status().json()["workflow_id"]
    row, = incidents_for(rest, workflow_id)
    assert (row["last_alert_at"], row["alert_count"], row["alert_claim_until"]) == (None, 0, None)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json() == {
        "missed_run_opened": 0, "alerts_sent": 0, "alerts_failed": 1,
    }
    row, = incidents_for(rest, workflow_id)
    assert (row["last_alert_at"], row["alert_count"]) == (None, 0)

    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 1
    row, = incidents_for(rest, workflow_id)
    assert row["alert_count"] == 1
    delivered_at = datetime.fromisoformat(row["last_alert_at"])
    evaluated_at = delivered_at + timedelta(minutes=59)
    monkeypatch.setitem(app.dependency_overrides, utc_now, lambda: evaluated_at)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 0
    evaluated_at += timedelta(minutes=1)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 1
    assert [call["kind"] for call in calls] == ["opened", "opened", "opened", "reminder"]
    row, = incidents_for(rest, workflow_id)
    assert row["alert_count"] == 2


def test_muting_preserves_incident_and_delays_delivery_until_expiry(intake, alerts, monkeypatch):
    api, rest, prefix = intake
    calls, _ = alerts
    workflow_id = api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()["workflow_id"]
    mute_until = datetime.now(UTC) + timedelta(hours=1)
    api.patch(f"/workflows/{workflow_id}", headers=AUTH, json={
        "muted_until": mute_until.isoformat(),
    }).raise_for_status()
    api.post("/events", headers=AUTH, json=report(prefix, run_id="error", status="error")).raise_for_status()
    row, = incidents_for(rest, workflow_id)
    assert row["status"] == "open"
    assert row["last_alert_at"] is None
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 0
    assert calls == []

    monkeypatch.setitem(app.dependency_overrides, utc_now, lambda: mute_until)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 1
    assert [call["kind"] for call in calls] == ["opened"]


def test_incident_filters_acknowledgment_and_resolution(intake, alerts, monkeypatch):
    api, rest, prefix = intake
    calls, outcomes = alerts
    failure = report(prefix, status="error")
    workflow_id = api.post("/events", headers=AUTH, json=failure).raise_for_status().json()["workflow_id"]
    api.post("/events", headers=AUTH, json=failure).raise_for_status()
    row, = incidents_for(rest, workflow_id)
    assert row["alert_count"] == 1
    opened, = calls
    assert (opened["kind"], opened["ack_token"]) == ("opened", row["ack_token"])

    assert api.get("/incidents").status_code == 401
    assert api.get("/incidents?status=invalid", headers=AUTH).status_code == 422
    listing, = api.get("/incidents?status=open", headers=AUTH).raise_for_status().json()
    assert listing["id"] == row["id"]
    assert "ack_token" not in listing
    path = f"/incidents/{row['id']}/ack"
    invalid = api.post(path, json={"token": "wrong-🔒"})
    assert invalid.status_code == 403
    assert invalid.json() == {"code": "forbidden", "message": "Invalid acknowledgment token."}
    assert api.post(path, content=b'{"token":"\\ud800"}', headers={
        "Content-Type": "application/json",
    }).status_code == 403
    assert api.get("/incidents?status=open", headers=AUTH).json() == [listing]
    assert api.post(f"/incidents/{uuid4()}/ack", json={"token": row["ack_token"]}).status_code == 404
    assert api.post(path).status_code == 422
    expected = {"id": row["id"], "status": "acknowledged"}
    assert api.post(path, json={"token": opened["ack_token"]}).raise_for_status().json() == expected
    assert api.post(path, params={"token": opened["ack_token"]}).raise_for_status().json() == expected
    assert api.get("/incidents?status=open", headers=AUTH).json() == []
    acked, = api.get("/incidents?status=acknowledged", headers=AUTH).raise_for_status().json()
    assert acked["id"] == row["id"]

    later = datetime.fromisoformat(row["last_alert_at"]) + timedelta(hours=2)
    monkeypatch.setitem(app.dependency_overrides, utc_now, lambda: later)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 0
    assert len(calls) == 1
    outcomes.append(500)
    api.post("/events", headers=AUTH, json=report(prefix, run_id="recovered")).raise_for_status()
    pending, = incidents_for(rest, workflow_id)
    assert pending["resolved_alert_pending"]
    assert pending["alert_count"] == 1
    assert pending["last_alert_at"] == row["last_alert_at"]
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 1
    for _ in range(3):
        assert api.post("/evaluate", headers=AUTH).raise_for_status().json()["alerts_sent"] == 0
    resolved, = api.get("/incidents?status=resolved", headers=AUTH).raise_for_status().json()
    assert resolved["id"] == row["id"]
    assert resolved["alert_count"] == 2
    assert not resolved["resolved_alert_pending"]
    assert [call["kind"] for call in calls] == ["opened", "resolved", "resolved"]
    result = api.post(path, json={"token": opened["ack_token"]})
    assert result.status_code == 409
    assert result.json() == {"code": "conflict", "message": "Incident is already resolved."}


def test_incident_listing_returns_all_matching_rows(intake):
    api, rest, prefix = intake
    event = api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()
    workflow_id = event["workflow_id"]
    row = {"workflow_id": workflow_id, "type": "failure", "status": "resolved"}
    rest.post("incidents", json=[row] * 1001).raise_for_status()
    response = api.get("/incidents?status=resolved", headers=AUTH).raise_for_status().json()
    rows = [incident for incident in response if incident["workflow_id"] == workflow_id]
    assert len(rows) == 1001
    assert all("ack_token" not in incident for incident in rows)


def test_evaluate_delivers_new_missed_run_using_workflow_severity(intake, alerts, monkeypatch):
    api, _, prefix = intake
    calls, _ = alerts
    event = api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()
    api.patch(f"/workflows/{event['workflow_id']}", headers=AUTH, json={
        "expected_every_minutes": 10, "severity": "low",
    }).raise_for_status()
    evaluated_at = datetime.fromisoformat(event["received_at"]) + timedelta(minutes=11)
    monkeypatch.setitem(app.dependency_overrides, utc_now, lambda: evaluated_at)
    assert api.post("/evaluate", headers=AUTH).raise_for_status().json() == {
        "missed_run_opened": 1, "alerts_sent": 1, "alerts_failed": 0,
    }
    alert, = calls
    assert (alert["kind"], alert["type"], alert["severity"]) == ("opened", "missed_run", "low")


def test_report_sends_response_before_alert_and_evaluate_does_not_take_its_claim(
    intake, alerts, monkeypatch,
):
    api, rest, prefix = intake
    workflow_id = api.post("/events", headers=AUTH, json=report(prefix)).raise_for_status().json()["workflow_id"]
    api.post("/events", headers=AUTH, json=report(prefix, run_id="error", status="error")).raise_for_status()
    response_sent = Event()
    webhook_arrived = Event()
    release_webhook = Event()

    async def webhook(request):
        assert response_sent.is_set()
        assert json.loads(request.content)["kind"] == "resolved"
        webhook_arrived.set()
        assert await asyncio.to_thread(release_webhook.wait, 2)
        return httpx2.Response(200)

    async def observe_response(scope, receive, send):
        async def observe_send(message):
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                response_sent.set()

        await app(scope, receive, observe_send)

    async def run_clients():
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(webhook)) as client:
            monkeypatch.setitem(app.dependency_overrides, get_alert_http, lambda: client)
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=observe_response), base_url="http://sniff.test",
            ) as reporter, httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://sniff.test",
            ) as evaluator:
                run = asyncio.create_task(reporter.post(
                    "/events", headers=AUTH, json=report(prefix, run_id="recovery"),
                ))
                try:
                    assert await asyncio.to_thread(webhook_arrived.wait, 2)
                    assert (await evaluator.post("/evaluate", headers=AUTH)).json()["alerts_sent"] == 0
                finally:
                    release_webhook.set()
                    (await run).raise_for_status()

    api.portal.call(run_clients)
    resolved, = incidents_for(rest, workflow_id)
    assert (resolved["status"], resolved["alert_count"], resolved["resolved_alert_pending"]) == (
        "resolved", 2, False,
    )
