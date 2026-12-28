"""The public inbound webhook: an outside system POSTs a status change, we update one pass.

Lives on the public app (the host phones and callbacks reach), not behind a login. Each call is
authenticated by the endpoint's own secret - either a bearer token or an HMAC signature of the body.
The response is machine-readable so the caller's workflow knows whether the notification fired.
"""
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import client_ip, throttle
from ..db import get_db
from ..models import Store, WebhookEndpoint, utcnow
from ..security import check_webhook_auth, decrypt
from ..services import automations, events

router = APIRouter(prefix="/hook", tags=["webhooks"])


def _json(status: int, reason: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": status < 400, "reason": reason, **extra})


@router.post("/{slug}")
async def inbound(slug: str, request: Request, db: Session = Depends(get_db)):
    throttle(f"hook:{slug}:{client_ip(request)}", 300, seconds=60)
    raw = await request.body()
    if len(raw) > automations.MAX_BODY_BYTES:
        return _json(413, "payload_too_large")

    ep = db.scalar(select(WebhookEndpoint).where(WebhookEndpoint.slug == slug))
    if ep is None:
        return _json(404, "unknown_endpoint")  # no store to attribute it to, so nothing is logged

    def log(outcome_kind: str, reason: str, *, member_id: int | None = None, detail: str = "", rule: str = "") -> None:
        events.record(db, store_id=ep.store_id, member_id=member_id, platform="webhook", action="inbound",
                      outcome=outcome_kind, detail=f"{reason}: {detail}".strip(": "),
                      data={"endpoint": ep.slug, "rule": rule, "reason": reason})
        db.commit()

    if not ep.enabled:
        log("skipped", "endpoint_disabled")
        return _json(403, "endpoint_disabled")

    secret = decrypt(ep.secret_enc)
    if not check_webhook_auth(secret, raw, authorization=request.headers.get("authorization"),
                              signature=request.headers.get("x-signature") or request.headers.get("webhook-signature")):
        log("failed", "bad_signature")
        return _json(401, "bad_signature")

    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        log("failed", "invalid_json")
        return _json(400, "invalid_json")
    if not isinstance(payload, dict):
        log("failed", "payload_not_an_object")
        return _json(400, "payload_not_an_object")

    idem = ""
    if ep.idempotency_path:
        idem = str(automations.dig(payload, ep.idempotency_path) or "")
    idem = idem or automations.digest_key(raw)

    store = db.get(Store, ep.store_id)
    outcome = automations.run(db, store, ep, payload, idem)

    ep.last_called_at = utcnow()
    outcome_kind = "confirmed" if outcome.fired else "skipped" if outcome.applied else "failed" if outcome.status >= 500 else "info"
    events.record(db, store_id=store.id, member_id=outcome.member_id, platform="webhook", action="inbound",
                  outcome=outcome_kind, detail=f"{outcome.reason}: {outcome.detail}".strip(": "),
                  data={"endpoint": ep.slug, "rule": outcome.rule, "reason": outcome.reason, "status": outcome.status})
    db.commit()
    return JSONResponse(status_code=outcome.status, content=outcome.body())
