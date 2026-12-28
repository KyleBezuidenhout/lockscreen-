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
from ..config import get_settings
from ..db import get_db
from ..models import Store, WebhookEndpoint, utcnow
from ..security import check_webhook_auth, decrypt
from ..services import automations, events

router = APIRouter(prefix="/hook", tags=["webhooks"])


def _json(status: int, reason: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": status < 400, "reason": reason, **extra})


async def _authenticate(slug: str, request: Request, db: Session) -> tuple[WebhookEndpoint, bytes] | JSONResponse:
    """Shared gate for both hook routes: size, endpoint, enabled, and the per-endpoint secret."""
    throttle(f"hook:{slug}:{client_ip(request)}", 300, seconds=60)
    raw = await request.body()
    if len(raw) > automations.MAX_BODY_BYTES:
        return _json(413, "payload_too_large")
    ep = db.scalar(select(WebhookEndpoint).where(WebhookEndpoint.slug == slug))
    if ep is None:
        return _json(404, "unknown_endpoint")  # no store to attribute it to, so nothing is logged

    def log(outcome_kind: str, reason: str) -> None:
        events.record(db, store_id=ep.store_id, platform="webhook", action="inbound", outcome=outcome_kind,
                      detail=reason, data={"endpoint": ep.slug, "reason": reason})
        db.commit()

    if not ep.enabled:
        log("skipped", "endpoint_disabled")
        return _json(403, "endpoint_disabled")
    secret = decrypt(ep.secret_enc)
    if not check_webhook_auth(secret, raw, authorization=request.headers.get("authorization"),
                              signature=request.headers.get("x-signature") or request.headers.get("webhook-signature")):
        log("failed", "bad_signature")
        return _json(401, "bad_signature")
    return ep, raw


def _install_url(serial: str) -> str:
    base = get_settings().public_https_base
    return f"{base}/join/{serial}" if base else f"/join/{serial}"


@router.post("/{slug}")
async def inbound(slug: str, request: Request, db: Session = Depends(get_db)):
    gate = await _authenticate(slug, request, db)
    if isinstance(gate, JSONResponse):
        return gate
    ep, raw = gate

    def log(outcome_kind: str, reason: str, *, member_id: int | None = None, detail: str = "", rule: str = "") -> None:
        events.record(db, store_id=ep.store_id, member_id=member_id, platform="webhook", action="inbound",
                      outcome=outcome_kind, detail=f"{reason}: {detail}".strip(": "),
                      data={"endpoint": ep.slug, "rule": rule, "reason": reason})
        db.commit()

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


@router.post("/{slug}/member")
async def provision(slug: str, request: Request, db: Session = Depends(get_db)):
    """Create (or find) the customer a CRM is about and return their personal install link. The CRM
    calls this when a lead applies, stores the id it sent, then redirects the applicant to install_url.
    Idempotent: the same id or email twice returns the same pass, so a retried submit makes no duplicate."""
    gate = await _authenticate(slug, request, db)
    if isinstance(gate, JSONResponse):
        return gate
    ep, raw = gate
    store = db.get(Store, ep.store_id)
    if store.status != "active":
        return _json(403, "client_suspended")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return _json(400, "invalid_json")
    if not isinstance(body, dict):
        return _json(400, "payload_not_an_object")

    external_id = str(body.get("external_id") or body.get("customer_id") or "").strip() or None
    email = str(body.get("email") or "").strip() or None
    if not (external_id or email):
        return _json(422, "need_external_id_or_email",
                     detail="send external_id (your CRM id) or email, so later updates can find this pass")

    member, created = automations.provision_member(
        db, store, external_id=external_id, email=email,
        first_name=str(body.get("first_name") or "")[:100], last_name=str(body.get("last_name") or "")[:100])
    ep.last_called_at = utcnow()
    events.record(db, store_id=store.id, member_id=member.id, platform="webhook", action="inbound",
                  outcome="confirmed" if created else "info", detail=f"provision: {'created' if created else 'existing'}",
                  data={"endpoint": ep.slug, "reason": "provisioned"})
    db.commit()
    return JSONResponse(status_code=201 if created else 200, content={
        "ok": True, "created": created, "member_id": member.id, "serial": member.serial_number,
        "external_id": member.external_customer_id, "install_url": _install_url(member.serial_number)})
