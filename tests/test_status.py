from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from app.status import render_status
from test_intake import AUTH, intake, report

STATUS_AUTH = ("sniff", "fake-status-key")


@pytest.fixture
def status_client(monkeypatch):
    settings = Settings(_env_file=None, status_page_key=STATUS_AUTH[1], supabase_url=None)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    with TestClient(app) as client:
        yield client, settings


def test_status_uses_its_own_credentials_and_can_be_disabled(status_client):
    client, settings = status_client
    for response in (
        client.get("/status", headers=AUTH),
        client.get("/status", auth=("sniff", "wrong-key")),
        client.get("/status", auth=("other", STATUS_AUTH[1])),
    ):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == 'Basic realm="Sniff status"'
        assert response.headers["Cache-Control"] == "no-store"

    assert client.post("/status", auth=STATUS_AUTH).status_code == 405
    settings.status_page_key = None
    assert client.get("/status", auth=STATUS_AUTH).status_code == 404


def test_status_returns_html_unavailable_state_when_supabase_is_down(status_client):
    client, _ = status_client
    response = client.get("/status", auth=STATUS_AUTH)
    assert response.status_code == 503
    assert response.headers["Content-Type"].startswith("text/html")
    assert "Workflow status is temporarily unavailable." in response.text
    assert "Healthy" not in response.text


def test_status_empty_counts_and_sections():
    html = render_status([], [])
    assert "No workflows have reported yet." in html
    assert "No open incidents." in html
    assert html.count("<dd>0</dd>") == 3


def test_status_matches_workflow_health_and_displays_only_open_incidents(intake, monkeypatch):
    api, rest, prefix = intake
    monkeypatch.setenv("STATUS_PAGE_KEY", STATUS_AUTH[1])
    get_settings.cache_clear()

    def open_workflow(suffix, name):
        event = api.post(
            "/events", headers=AUTH, json=report(f"{prefix}-{suffix}", workflow_name=name),
        ).raise_for_status().json()
        return event["workflow_id"]

    green_id = open_workflow("green", "<script>Demo success</script>")
    slow_id = open_workflow("slow", "Demo invoice sync")
    for workflow_id in (green_id, slow_id):
        rest.patch(
            "workflows", params={"id": f"eq.{workflow_id}"}, json={"client": "Demo & Co"},
        ).raise_for_status()

    api.patch(f"/workflows/{slow_id}", headers=AUTH, json={"max_duration_seconds": 1}).raise_for_status()
    api.post(
        "/events", headers=AUTH, json=report(f"{prefix}-slow", run_id="slow-success", duration_ms=2000),
    ).raise_for_status()
    rest.patch(
        "incidents", params={"workflow_id": f"eq.{slow_id}", "type": "eq.slow_run"},
        json={"details": {"error_message": "private demo data"}, "ack_token": "private-demo-token"},
    ).raise_for_status()
    for status, kind in (("resolved", "failure"), ("acknowledged", "repeated_failure")):
        rest.post("incidents", json={"workflow_id": slow_id, "type": kind, "status": status}).raise_for_status()
    rest.post("workflows", json={
        "platform": "zapier", "external_id": f"{prefix}-silent", "name": "Demo silent Zap",
        "expected_every_minutes": 1,
        "created_at": (datetime.now(UTC) - timedelta(minutes=4)).isoformat(),
    }).raise_for_status()

    rows = api.get("/workflows", headers=AUTH).raise_for_status().json()
    assert {row["health"] for row in rows if row["external_id"].startswith(prefix)} == {
        "green", "red", "silent",
    }
    response = api.get("/status", auth=STATUS_AUTH).raise_for_status()
    assert response.headers["Content-Type"].startswith("text/html")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert response.text.count("<h3>Demo &amp; Co</h3>") == 1
    assert "&lt;script&gt;Demo success&lt;/script&gt;" in response.text
    assert "Demo silent Zap" in response.text and "<h3>Unassigned</h3>" in response.text
    assert all(f'class="state" data-health="{health}"' in response.text for health in ("green", "red", "silent"))
    assert "<strong>Slow run</strong>" in response.text and ">Low</span>" in response.text
    for withheld in ("<script>", "<form", "<button", "private demo data", "private-demo-token",
                     "<strong>Failure</strong>", "<strong>Repeated failure</strong>"):
        assert withheld not in response.text
