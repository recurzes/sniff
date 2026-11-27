from hmac import compare_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.intake import Database, Severity, UtcDatetime

incident_routes = APIRouter()
ack_routes = APIRouter()
IncidentStatus = Literal["open", "acknowledged", "resolved"]


class Incident(BaseModel):
    id: UUID
    workflow_id: UUID
    type: Literal["failure", "repeated_failure", "missed_run", "slow_run"]
    status: IncidentStatus
    severity: Severity
    opened_at: UtcDatetime
    resolved_at: UtcDatetime | None
    last_alert_at: UtcDatetime | None
    alert_count: int
    details: dict
    resolved_alert_pending: bool


class Acknowledgment(BaseModel):
    token: str


class AcknowledgedIncident(BaseModel):
    id: UUID
    status: Literal["acknowledged"]


@incident_routes.get("/incidents", response_model=list[Incident])
async def list_incidents(db: Database, status: IncidentStatus | None = None):
    return await db.request("POST", "rpc/list_incidents", json={"requested_status": status})


@ack_routes.post("/incidents/{incident_id}/ack", response_model=AcknowledgedIncident)
async def acknowledge_incident(
    incident_id: UUID, db: Database, body: Acknowledgment | None = None,
    token: Annotated[str | None, Query()] = None,
):
    submitted = body.token if body is not None else token
    if not submitted:
        raise HTTPException(status_code=422, detail="An acknowledgment token is required.")

    match = {"id": f"eq.{incident_id}"}
    rows = await db.request("GET", "incidents", params={**match, "select": "status,ack_token"})
    if not rows:
        raise HTTPException(status_code=404, detail="Incident not found.")
    incident = rows[0]
    if not compare_digest(submitted.encode(errors="surrogatepass"), incident["ack_token"].encode()):
        raise HTTPException(status_code=403, detail="Invalid acknowledgment token.")

    if incident["status"] == "open":
        changed = await db.request(
            "PATCH", "incidents", params={**match, "status": "eq.open", "select": "id"},
            json={"status": "acknowledged"}, prefer="return=representation",
        )
        if changed:
            return {"id": incident_id, "status": "acknowledged"}
        rows = await db.request("GET", "incidents", params={**match, "select": "status"})
        if not rows:
            raise HTTPException(status_code=404, detail="Incident not found.")
        incident = rows[0]

    if incident["status"] == "resolved":
        raise HTTPException(status_code=409, detail="Incident is already resolved.")
    return {"id": incident_id, "status": "acknowledged"}
