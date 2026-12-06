import logging
from asyncio import timeout
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request
from httpx2 import AsyncClient, HTTPError

from app.supabase import Supabase

logger = logging.getLogger(__name__)
AlertKind = Literal["opened", "reminder", "resolved"]


def build_alert(incident: dict, workflow: dict, kind: AlertKind, now: datetime) -> dict | None:
    muted_until = workflow["muted_until"]
    if muted_until is not None and datetime.fromisoformat(muted_until) > now:
        return None

    details = incident["details"]
    error = details.get("error_message")
    return {
        "incident_id": incident["id"],
        "kind": kind,
        "type": incident["type"],
        "severity": incident["severity"],
        "workflow": workflow["name"],
        "client": workflow["client"],
        "error_message": error[:300] if isinstance(error, str) else None,
        "occurrence_count": details.get("occurrence_count", 1),
        "ack_token": incident["ack_token"],
    }


def get_alert_http(request: Request) -> AsyncClient:
    return request.app.state.alert_http


AlertClient = Annotated[AsyncClient, Depends(get_alert_http)]


async def deliver_due_alerts(
    db: Supabase, http: AsyncClient, now: datetime, *, event: dict | None = None
) -> tuple[int, int]:
    url = db.settings.alert_webhook_url
    if url is None:
        return 0, 0

    secret = db.settings.alert_webhook_secret
    headers = {"X-Sniff-Webhook-Secret": secret.get_secret_value()} if secret else None
    sent = failed = 0
    after_id = None
    while True:
        claim = await db.request(
            "POST", "rpc/claim_next_alert",
            json={
                "evaluated_at": now.isoformat(),
                "cooldown_minutes": db.settings.alert_cooldown_minutes,
                "after_id": after_id,
                "watched_id": event["workflow_id"] if event else None,
                "transition_at": event["received_at"] if event else None,
            },
        )
        if claim is None:
            return sent, failed

        incident = claim["incident"]
        after_id = incident["id"]
        kind = claim["kind"]
        payload = build_alert(incident, claim["workflow"], kind, now)
        delivered = False
        if payload is not None:
            try:
                async with timeout(3):
                    response = await http.post(str(url), json=payload, headers=headers)
                delivered = response.status_code == 200
            except (HTTPError, TimeoutError):
                pass
            if delivered:
                sent += 1
            else:
                failed += 1

        await db.request(
            "POST", "rpc/finish_incident_alert",
            json={
                "incident_id": after_id,
                "claimed_until": incident["alert_claim_until"],
                "alert_kind": kind,
                "delivered": delivered,
            },
        )


async def deliver_event_alerts(db: Supabase, http: AsyncClient, event: dict) -> None:
    try:
        await deliver_due_alerts(db, http, datetime.now(UTC), event=event)
    except HTTPException:
        logger.warning("Could not process alerts after event %s", event["id"])
