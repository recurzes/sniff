from datetime import UTC, datetime
from typing import Annotated, TypedDict

from fastapi import APIRouter, Depends

from app.alerts import AlertClient, deliver_due_alerts
from app.supabase import Supabase, get_supabase

rules_routes = APIRouter()


class EvaluationResult(TypedDict):
    missed_run_opened: int
    alerts_sent: int
    alerts_failed: int


def utc_now() -> datetime:
    return datetime.now(UTC)


@rules_routes.post("/evaluate")
async def evaluate_rules(
    db: Annotated[Supabase, Depends(get_supabase)],
    evaluated_at: Annotated[datetime, Depends(utc_now)],
    alert_http: AlertClient,
) -> EvaluationResult:
    opened = await db.request(
        "POST", "rpc/evaluate_missed_runs", json={"evaluated_at": evaluated_at.isoformat()}
    )
    sent, failed = await deliver_due_alerts(db, alert_http, evaluated_at)
    return {"missed_run_opened": opened, "alerts_sent": sent, "alerts_failed": failed}
