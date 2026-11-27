from datetime import UTC
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.alerts import AlertClient, deliver_event_alerts
from app.auth import Platform, require_api_key
from app.supabase import Supabase, get_supabase

intake_routes = APIRouter()
Database = Annotated[Supabase, Depends(get_supabase)]
RunStatus = Literal["success", "error"]
Severity = Literal["low", "normal", "critical"]
PositiveInteger = Annotated[int, Field(ge=1, le=2_147_483_647, strict=True)]
NonNegativeInteger = Annotated[int, Field(ge=0, le=2_147_483_647, strict=True)]
RequiredText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
ErrorText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]
UtcDatetime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]


class RunReport(BaseModel):
    platform: Platform
    workflow_external_id: RequiredText
    workflow_name: RequiredText
    run_id: RequiredText
    status: RunStatus
    duration_ms: NonNegativeInteger | None = None
    error_message: ErrorText | None = None


class Event(BaseModel):
    id: UUID
    workflow_id: UUID
    run_id: str
    status: RunStatus
    duration_ms: int | None
    error_message: str | None
    received_at: UtcDatetime


class WorkflowPatch(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="forbid")

    expected_every_minutes: PositiveInteger | None
    grace_minutes: NonNegativeInteger
    max_duration_seconds: PositiveInteger | None
    severity: Severity
    muted_until: UtcDatetime | None


class Workflow(BaseModel):
    id: UUID
    platform: Platform
    external_id: str
    name: str
    client: str | None
    expected_every_minutes: int | None
    grace_minutes: int
    max_duration_seconds: int | None
    severity: Severity
    muted_until: UtcDatetime | None
    created_at: UtcDatetime


class WorkflowHealth(Workflow):
    health: Literal["red", "silent", "green"]
    last_event_at: UtcDatetime | None
    last_event_status: RunStatus | None


@intake_routes.post("/events", response_model=Event)
async def report_run(
    report: RunReport, platform: Annotated[Platform, Depends(require_api_key)], db: Database,
    background_tasks: BackgroundTasks, alert_http: AlertClient,
):
    if report.platform != platform:
        raise HTTPException(status_code=403, detail="API key does not match the report platform.")

    payload = report.model_dump()
    if report.error_message is not None:
        payload["error_message"] = report.error_message[:300]
    event = await db.request("POST", "rpc/report_run", json={"report": payload})
    if db.settings.alert_webhook_url is not None:
        background_tasks.add_task(deliver_event_alerts, db, alert_http, event)
    return event


@intake_routes.get("/workflows", response_model=list[WorkflowHealth])
async def list_workflows(db: Database):
    return await db.request("GET", "rpc/list_workflow_health")


@intake_routes.patch("/workflows/{workflow_id}", response_model=Workflow)
async def patch_workflow(workflow_id: UUID, changes: WorkflowPatch, db: Database):
    params = {"id": f"eq.{workflow_id}"}
    if changes:
        rows = await db.request(
            "PATCH", "workflows", params=params,
            json=jsonable_encoder(changes), prefer="return=representation",
        )
    else:
        rows = await db.request("GET", "workflows", params=params)
    if not rows:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return rows[0]
