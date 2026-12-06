from base64 import b64encode
from collections import Counter, defaultdict
from datetime import UTC, datetime
from hmac import compare_digest
from html import escape
from pathlib import Path
from string import Template
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.incidents import list_incidents
from app.intake import Database, list_workflows

status_routes = APIRouter()
assets = Path(__file__).parent
geist = b64encode((assets / "status-geist.woff2").read_bytes()).decode("ascii")
template = Template((assets / "status.html").read_text(encoding="utf-8").replace("$geist", geist))
private_headers = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; font-src data:; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}
health_labels = {"green": "Healthy", "red": "With incidents", "silent": "Silent"}
platform_labels = {"n8n": "n8n", "make": "Make", "zapier": "Zapier"}


def timestamp(value: str | None) -> str:
    if value is None:
        return "No reports yet"
    instant = datetime.fromisoformat(value).astimezone(UTC)
    return f'<time datetime="{instant.isoformat()}">{instant:%d %b, %H:%M} UTC</time>'


def render_status(workflows: list[dict], incidents: list[dict]) -> str:
    workflow_names = {}
    client_rows = defaultdict(list)
    counts = Counter(workflow["health"] for workflow in workflows)
    for workflow in sorted(workflows, key=lambda row: row["name"].casefold()):
        name = escape(workflow["name"])
        health = workflow["health"]
        workflow_names[workflow["id"]] = name
        client = workflow["client"] or "Unassigned"
        client_rows[client].append(
            f'<li class="workflow-row">'
            f'<span><strong>{name}</strong><span class="meta">{platform_labels[workflow["platform"]]}</span></span>'
            f'<span class="last-report">{timestamp(workflow["last_event_at"])}</span>'
            f'<span class="state" data-health="{health}">{health_labels[health]}</span></li>'
        )

    groups = "".join(
        f'<section class="client"><h3>{escape(client)}</h3><ul class="rows">{"".join(rows)}</ul></section>'
        for client, rows in sorted(client_rows.items(), key=lambda pair: pair[0].casefold())
    )
    incident_rows = "".join(
        f'<li class="incident-row">'
        f'<span><strong>{escape(row["type"].replace("_", " ").capitalize())}</strong>'
        f'<span class="meta">{workflow_names.get(row["workflow_id"], "Unknown workflow")}</span>'
        f'<span class="meta">{timestamp(row["opened_at"])}</span></span>'
        f'<span class="severity">{escape(row["severity"].capitalize())}</span></li>'
        for row in incidents
    )
    metrics = "".join(
        f'<div class="metric" data-health="{health}"><dt>{label}</dt><dd>{counts[health]}</dd></div>'
        for health, label in health_labels.items()
    )
    if not groups:
        groups = '<p class="empty">No workflows have reported yet.</p>'
    incidents_list = (
        f'<ul class="rows">{incident_rows}</ul>'
        if incident_rows else '<p class="empty">No open incidents.</p>'
    )

    return (
        f'<dl class="metrics" aria-label="Workflow health totals">{metrics}</dl>'
        '<div class="layout">'
        '<section class="panel" aria-labelledby="workflow-title">'
        f'<header class="panel-title"><h2 id="workflow-title">Workflows by client</h2><span>{len(workflows)}</span></header>'
        f'{groups}</section>'
        '<section class="panel" aria-labelledby="incident-title">'
        f'<header class="panel-title"><h2 id="incident-title">Open incidents</h2><span>{len(incidents)}</span></header>'
        f'{incidents_list}'
        '</section></div>'
    )


@status_routes.get("/status", response_class=HTMLResponse)
async def status_page(
    db: Database,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(HTTPBasic(auto_error=False))],
):
    key = db.settings.status_page_key
    if key is None:
        raise HTTPException(status_code=404, headers=private_headers)
    if credentials is None or credentials.username != "sniff" or not compare_digest(
        credentials.password.encode(), key.get_secret_value().encode()
    ):
        raise HTTPException(
            status_code=401, headers={**private_headers, "WWW-Authenticate": 'Basic realm="Sniff status"'}
        )

    try:
        workflows = await list_workflows(db)
        incidents = await list_incidents(db, "open")
    except HTTPException as exc:
        return HTMLResponse(
            template.substitute(
                updated="Data unavailable",
                content='<p class="panel empty">Workflow status is temporarily unavailable.</p>',
            ),
            status_code=exc.status_code,
            headers=private_headers,
        )

    return HTMLResponse(
        template.substitute(
            updated=f"Snapshot {timestamp(datetime.now(UTC).isoformat())}",
            content=render_status(workflows, incidents),
        ),
        headers=private_headers,
    )
