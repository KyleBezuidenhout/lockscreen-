"""Studio side of inbound webhooks: clients create endpoints, write rules through the guided form,
and set their per-pass notify cap. The guided form is driven by the catalog this router returns, so
every option the client picks maps to a value the engine already understands.
"""
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import ready_workspace
from ..config import get_settings
from ..db import get_db
from ..models import CrmEvent, CrmTarget, Store, WebhookEndpoint, WebhookRule
from ..security import decrypt, encrypt, new_webhook_secret
from ..services import automations, crm
from ..services.pass_view import live_design
from ..services.updates import notified_today, plan, store_cap
from ..services.wallet import saved_member_ids
from ..tenancy import get_template

router = APIRouter(prefix="/api/automations", tags=["automations"], dependencies=[Depends(ready_workspace)])
MAX_ENDPOINTS = 10


class EndpointIn(BaseModel):
    name: str = Field(default="", max_length=80)
    enabled: bool = True
    reject_on_limit: bool = True
    idempotency_path: str = Field(default="", max_length=200)


class RuleIn(BaseModel):
    name: str = Field(default="", max_length=80)
    position: int = Field(default=0, ge=0, le=999)
    enabled: bool = True
    config: dict


class SettingsIn(BaseModel):
    notify_cap: int = Field(ge=1, le=10)


class CrmIn(BaseModel):
    url: str = Field(max_length=2000)
    enabled: bool = True

    @field_validator("url")
    @classmethod
    def plain_https(cls, v: str) -> str:
        v = v.strip()
        try:
            u = urlparse(v)
            ok = u.scheme == "https" and u.hostname and not u.username and u.port in (None, 443)
        except ValueError:
            ok = False
        if not ok:
            raise ValueError("Use the full address, starting with https://")
        return v


class TestIn(BaseModel):
    payload: dict


def _hook_url(slug: str) -> str:
    base = get_settings().public_https_base
    return f"{base}/hook/{slug}" if base else f"/hook/{slug}"


def _endpoint_view(ep: WebhookEndpoint, *, secret: str | None = None) -> dict:
    out = {"id": ep.id, "name": ep.name, "slug": ep.slug, "url": _hook_url(ep.slug), "enabled": ep.enabled,
           "reject_on_limit": ep.reject_on_limit, "idempotency_path": ep.idempotency_path or "",
           "last_called_at": ep.last_called_at.isoformat() if ep.last_called_at else None,
           "created_at": ep.created_at.isoformat()}
    if secret is not None:  # only right after create or rotate; never stored in the clear or re-shown
        out["secret"] = secret
    return out


def _rule_view(r: WebhookRule) -> dict:
    return {"id": r.id, "endpoint_id": r.endpoint_id, "name": r.name, "position": r.position,
            "enabled": r.enabled, "config": r.config}


def _own_endpoint(db: Session, store: Store, endpoint_id: int) -> WebhookEndpoint:
    ep = db.get(WebhookEndpoint, endpoint_id)
    if ep is None or ep.store_id != store.id:
        raise HTTPException(404, "Unknown webhook")
    return ep


def _own_rule(db: Session, store: Store, rule_id: int) -> WebhookRule:
    r = db.get(WebhookRule, rule_id)
    if r is None or r.store_id != store.id:
        raise HTTPException(404, "Unknown rule")
    return r


def _clean_config(raw: dict) -> dict:
    try:
        return automations.validate_config(raw)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"].replace("Value error, ", ""))


def _catalog(db: Session, store: Store) -> dict:
    t = get_template(db, store.id)
    levels = [n for n, _ in sorted((t.tier_thresholds or {}).items(), key=lambda x: x[1])]
    return {
        "match_ops": [["equals", "is"], ["not_equals", "is not"], ["one_of", "is one of"],
                      ["contains", "contains"], ["gt", "greater than"], ["lt", "less than"],
                      ["exists", "is present"], ["missing", "is empty"]],
        "identify_by": [["email", "Email address"], ["external_id", "Your customer ID"], ["serial", "Pass serial"]],
        "change_kinds": [["none", "Only send a message"], ["level", "Set their level / status"],
                         ["set", "Set points to a number"], ["add", "Add points"]],
        "levels": levels, "points_label": t.balance_label, "level_label": t.tier_label,
        "member_tokens": ["first_name", "name", "points", "level", "to_next", "since", "member_id"],
        "published": t.published_at is not None,
        "design": live_design(t).model_dump() if t.published_at else None,  # so a rule can show the pass it changes
    }


@router.get("")
def overview(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    eps = db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.store_id == store.id)
                     .order_by(WebhookEndpoint.created_at)).all()
    rules = db.scalars(select(WebhookRule).where(WebhookRule.store_id == store.id)
                       .order_by(WebhookRule.endpoint_id, WebhookRule.position, WebhookRule.id)).all()
    return {"endpoints": [_endpoint_view(e) for e in eps], "rules": [_rule_view(r) for r in rules],
            "settings": {"notify_cap": store.notify_cap, "google_ceiling": 3},
            "catalog": _catalog(db, store), "crm": _crm_view(db, crm.target_for(db, store.id))}


# ---------------------------------------------------------------- telling their system who has a pass
def _crm_view(db: Session, t: CrmTarget | None, *, secret: str | None = None) -> dict | None:
    if t is None:
        return None
    out = {"url": decrypt(t.url_enc), "enabled": t.enabled, **crm.summary(db, t.store_id)}
    return out | ({"secret": secret} if secret else {})


def _own_crm(db: Session, store: Store) -> CrmTarget:
    t = crm.target_for(db, store.id)
    if t is None:
        raise HTTPException(404, "Connect your CRM first")
    return t


@router.put("/crm")
def save_crm(body: CrmIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    t, secret = crm.target_for(db, store.id), None
    if t is None:
        secret = new_webhook_secret()
        t = CrmTarget(store_id=store.id, url_enc=encrypt(body.url), secret_enc=encrypt(secret), enabled=body.enabled)
        db.add(t)
        crm.connect(db, store.id)
    else:
        resumed = body.enabled and not t.enabled
        t.url_enc, t.enabled = encrypt(body.url), body.enabled
        db.flush()
        if resumed:
            crm.catch_up(db, store.id)
    db.commit()
    return _crm_view(db, t, secret=secret)


@router.post("/crm/secret")
def rotate_crm_secret(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    t, secret = _own_crm(db, store), new_webhook_secret()
    t.secret_enc = encrypt(secret)
    db.commit()
    return _crm_view(db, t, secret=secret)


@router.post("/crm/test")
def test_crm(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """Sends one made-up customer now and says how their system answered."""
    error = crm.post(_own_crm(db, store), crm.sample())
    return {"ok": not error, "error": error, "sent": crm.sample()}


@router.post("/crm/send-all")
def send_all_to_crm(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    if not _own_crm(db, store).enabled:
        raise HTTPException(409, "Turn this on first")
    n = crm.send_all(db, store.id)
    db.commit()
    return {"queued": n}


@router.post("/crm/retry")
def retry_crm(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    _own_crm(db, store)
    n = crm.retry(db, store.id)
    db.commit()
    return {"queued": n}


@router.delete("/crm")
def delete_crm(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    t = _own_crm(db, store)
    db.execute(delete(CrmEvent).where(CrmEvent.store_id == store.id, CrmEvent.status != "sent"))
    db.delete(t)
    db.commit()
    return {"ok": True}


@router.put("/settings")
def set_settings(body: SettingsIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    store.notify_cap = body.notify_cap
    db.commit()
    return {"notify_cap": store.notify_cap, "google_ceiling": 3}


@router.post("/endpoints", status_code=201)
def create_endpoint(body: EndpointIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    if db.scalar(select(func.count()).select_from(WebhookEndpoint).where(WebhookEndpoint.store_id == store.id)) >= MAX_ENDPOINTS:
        raise HTTPException(409, f"You can keep {MAX_ENDPOINTS} webhooks. Delete one first")
    secret = new_webhook_secret()
    ep = WebhookEndpoint(store_id=store.id, name=body.name.strip(), reject_on_limit=body.reject_on_limit,
                         enabled=body.enabled, idempotency_path=body.idempotency_path.strip() or None,
                         secret_enc=encrypt(secret))
    db.add(ep)
    db.commit()
    return _endpoint_view(ep, secret=secret)


@router.put("/endpoints/{endpoint_id}")
def update_endpoint(endpoint_id: int, body: EndpointIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    ep = _own_endpoint(db, store, endpoint_id)
    ep.name, ep.enabled, ep.reject_on_limit = body.name.strip(), body.enabled, body.reject_on_limit
    ep.idempotency_path = body.idempotency_path.strip() or None
    db.commit()
    return _endpoint_view(ep)


@router.post("/endpoints/{endpoint_id}/secret")
def rotate_secret(endpoint_id: int, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    ep = _own_endpoint(db, store, endpoint_id)
    secret = new_webhook_secret()
    ep.secret_enc = encrypt(secret)
    db.commit()
    return _endpoint_view(ep, secret=secret)


@router.delete("/endpoints/{endpoint_id}")
def delete_endpoint(endpoint_id: int, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    ep = _own_endpoint(db, store, endpoint_id)
    db.execute(delete(WebhookRule).where(WebhookRule.endpoint_id == ep.id))
    db.delete(ep)
    db.commit()
    return {"ok": True}


@router.post("/endpoints/{endpoint_id}/rules", status_code=201)
def create_rule(endpoint_id: int, body: RuleIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    ep = _own_endpoint(db, store, endpoint_id)
    if db.scalar(select(func.count()).select_from(WebhookRule).where(WebhookRule.endpoint_id == ep.id)) >= automations.MAX_RULES:
        raise HTTPException(409, f"You can keep {automations.MAX_RULES} rules on one webhook")
    r = WebhookRule(store_id=store.id, endpoint_id=ep.id, name=body.name.strip(), position=body.position,
                    enabled=body.enabled, config=_clean_config(body.config))
    db.add(r)
    db.commit()
    return _rule_view(r)


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    r = _own_rule(db, store, rule_id)
    r.name, r.position, r.enabled = body.name.strip(), body.position, body.enabled
    r.config = _clean_config(body.config)
    db.commit()
    return _rule_view(r)


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    r = _own_rule(db, store, rule_id)
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.post("/endpoints/{endpoint_id}/test")
def test_fire(endpoint_id: int, body: TestIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """Dry run against a sample payload: which rule matches, which customer it finds, what would change.
    Sends nothing and writes nothing."""
    ep = _own_endpoint(db, store, endpoint_id)
    rules = db.scalars(select(WebhookRule).where(WebhookRule.endpoint_id == ep.id, WebhookRule.enabled.is_(True))
                       .order_by(WebhookRule.position, WebhookRule.id)).all()
    for r in rules:
        cfg = automations.RuleConfig.model_validate(r.config)
        if not automations.matches(cfg, body.payload):
            continue
        member = automations.find_member(db, store.id, cfg.identify, body.payload)
        if member is None:
            return {"matched_rule": r.name, "member": None, "reason": "no_member"}
        try:
            upd = automations.build_update(cfg, member, body.payload)
        except automations.BuildError as exc:
            return {"matched_rule": r.name, "member": member.display_name, "reason": str(exc)}
        saved = saved_member_ids(db, store.id)
        look = plan(db, store, get_template(db, store.id), upd, [member], saved)
        if wrong := next((x for x in look["checks"] if x["level"] == "error"), None):
            return {"matched_rule": r.name, "member": member.display_name, "reason": "invalid_update", "detail": wrong["message"]}
        at, cap = notified_today(db, [member.id])[member.id], store_cap(db, store.id)
        on_phone = member.id in saved
        return {"matched_rule": r.name, "member": {"id": member.id, "name": member.display_name, "email": member.email},
                "change": upd.change.model_dump(), "message": look["sample"]["message"], "notify": upd.notify, "on_phone": on_phone,
                "would_fire": bool(upd.notify and on_phone and at < cap and not member.updates_suppressed),
                "notified_today": at, "cap": cap}
    return {"matched_rule": None, "member": None, "reason": "no_rule_matched"}
