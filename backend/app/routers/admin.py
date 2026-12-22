"""Internal admin API used by the React app. NO AUTH by design: serve it on 127.0.0.1 only and
never expose this app through the tunnel (only the public app on port 8001 goes there)."""
import re
import time
from datetime import datetime, timezone

import segno
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AppleRegistration, DeliveryEvent, LedgerEntry, Member, PushJob, WalletPass
from ..services import assets, push
from ..services.apple_pass import AppleNotConfigured
from ..services.ledger import LedgerError, post_entry, reconcile, record_test_order
from ..services.pass_view import build_pass_view, tier_for
from ..services.wallet import google_save_link, refresh_google_install_state
from ..tenancy import get_store, get_template
from .public import issue_pkpass

router = APIRouter(prefix="/api", tags=["admin"])
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _member(db: Session, member_id: int) -> Member:
    m = db.get(Member, member_id)
    if m is None:
        raise HTTPException(404, "member not found")
    return m


def _public_join_url(serial: str) -> str | None:
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/join/{serial}" if base else None


def member_summary(db: Session, m: Member) -> dict:
    t = get_template(db)
    return {"id": m.id, "email": m.email, "first_name": m.first_name, "last_name": m.last_name,
            "name": m.display_name, "serial_number": m.serial_number, "points_balance": m.points_balance,
            "lifetime_points": m.lifetime_points, "tier": tier_for(m.lifetime_points, t.tier_thresholds or {}),
            "pass_message": m.pass_message, "created_at": _iso(m.created_at),
            "updates_suppressed": m.updates_suppressed,
            "updates_suppressed_at": _iso(m.updates_suppressed_at)}


def event_dict(e: DeliveryEvent) -> dict:
    return {"id": e.id, "job_id": e.job_id, "member_id": e.member_id, "platform": e.platform, "action": e.action,
            "outcome": e.outcome, "detail": e.detail, "created_at": _iso(e.created_at)}


# ---------------------------------------------------------------- status
@router.get("/status")
def status(db: Session = Depends(get_db)):
    s = get_settings()
    store = get_store(db)
    return {"store": {"id": store.id, "name": store.name, "domain": store.domain},
            "google_configured": s.google_configured, "apple_configured": s.apple_configured,
            "public_base_url": s.public_base_url or None,
            "public_base_url_https": s.public_base_url.startswith("https://"),
            "app_secret_set": len(s.app_secret_key) >= 32, "points_per_currency_unit": s.points_per_currency_unit}


# ---------------------------------------------------------------- pass template
class PassLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    relevantText: str | None = Field(default=None, max_length=100)


class TemplateIn(BaseModel):
    brand_name: str = Field(min_length=1, max_length=100)
    program_name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=200)
    background_color: str
    foreground_color: str
    label_color: str
    balance_label: str = Field(min_length=1, max_length=40)
    tier_label: str = Field(min_length=1, max_length=40)
    show_member_name: bool = True
    show_member_since: bool = True
    tier_thresholds: dict[str, int]
    # Passive lock-screen geofences. Empty list = off.
    pass_locations: list[PassLocation] = Field(default_factory=list, max_length=10)
    pass_max_distance: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("background_color", "foreground_color", "label_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not HEX.match(v):
            raise ValueError("must be a #rrggbb color")
        return v.lower()

    @field_validator("tier_thresholds")
    @classmethod
    def _tiers(cls, v: dict[str, int]) -> dict[str, int]:
        if not v or min(v.values()) != 0 or any(x < 0 for x in v.values()):
            raise ValueError("tiers need one tier starting at 0 and no negative thresholds")
        return v


def template_dict(t) -> dict:
    return {k: getattr(t, k) for k in ("brand_name", "program_name", "description", "background_color",
                                       "foreground_color", "label_color", "balance_label", "tier_label",
                                       "show_member_name", "show_member_since", "tier_thresholds",
                                       "pass_locations", "pass_max_distance", "logo_asset",
                                       "icon_asset", "version")} | {"updated_at": _iso(t.updated_at)}


@router.get("/pass-template")
def get_pass_template(db: Session = Depends(get_db)):
    return template_dict(get_template(db))


@router.put("/pass-template")
def save_pass_template(body: TemplateIn, db: Session = Depends(get_db)):
    t = get_template(db)
    for k, v in body.model_dump(mode="json").items():
        setattr(t, k, v)
    t.version += 1
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    return template_dict(t)


@router.post("/pass-template/assets/{kind}")
async def upload_asset(kind: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if kind not in ("logo", "icon"):
        raise HTTPException(400, "kind must be logo or icon")
    try:
        name = assets.save_upload(kind, await file.read())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    t = get_template(db)
    setattr(t, f"{kind}_asset", name)
    t.version += 1
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    return template_dict(t)


@router.get("/pass-template/preview/{kind}.png")
def preview_asset(kind: str, db: Session = Depends(get_db)):
    t = get_template(db)
    size = (160 * 2, 50 * 2) if kind == "logo" else (58, 58)
    png = assets.render("logo" if kind == "logo" else "icon", logo_asset=t.logo_asset, icon_asset=t.icon_asset,
                        brand=t.brand_name, bg=t.background_color, fg=t.foreground_color, size=size)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- members
class MemberIn(BaseModel):
    email: EmailStr
    first_name: str = Field(default="", max_length=100)
    last_name: str = Field(default="", max_length=100)
    external_customer_id: str | None = Field(default=None, max_length=100)


@router.get("/members")
def list_members(db: Session = Depends(get_db)):
    store = get_store(db)
    ms = db.execute(select(Member).where(Member.store_id == store.id).order_by(desc(Member.id))).scalars().all()
    return [member_summary(db, m) for m in ms]


@router.post("/members", status_code=201)
def create_member(body: MemberIn, db: Session = Depends(get_db)):
    store = get_store(db)
    m = Member(store_id=store.id, email=body.email.lower(), first_name=body.first_name, last_name=body.last_name,
               external_customer_id=body.external_customer_id)
    db.add(m)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a member with that email already exists")
    return member_summary(db, m)


@router.get("/members/{member_id}")
def member_detail(member_id: int, db: Session = Depends(get_db)):
    m = _member(db, member_id)
    passes = db.execute(select(WalletPass).where(WalletPass.member_id == m.id)).scalars().all()
    pass_info = {}
    for p in passes:
        devices = db.execute(select(AppleRegistration).where(AppleRegistration.pass_id == p.id)).scalars().all()
        pass_info[p.platform] = {"identifier": p.identifier, "confirmed_balance": p.confirmed_balance,
                                 "confirmed_at": _iso(p.confirmed_at), "content_updated_at": _iso(p.content_updated_at),
                                 "google_has_users": p.google_has_users, "registered_devices": len(devices),
                                 "google_removed_at": _iso(p.google_removed_at)}
    rec = reconcile(db, m.id)
    ledger = db.execute(select(LedgerEntry).where(LedgerEntry.member_id == m.id)
                        .order_by(desc(LedgerEntry.id)).limit(50)).scalars().all()
    evs = db.execute(select(DeliveryEvent).where(DeliveryEvent.member_id == m.id)
                     .order_by(desc(DeliveryEvent.id)).limit(40)).scalars().all()
    join = _public_join_url(m.serial_number)
    return member_summary(db, m) | {
        "passes": pass_info,
        "reconciliation": rec.__dict__,
        "ledger": [{"id": e.id, "kind": e.kind, "points": e.points, "balance_after": e.balance_after,
                    "idempotency_key": e.idempotency_key, "source_type": e.source_type, "source_id": e.source_id,
                    "note": e.note, "created_at": _iso(e.created_at)} for e in ledger],
        "events": [event_dict(e) for e in evs],
        "install": {"join_url": join, "qr_svg": f"/api/members/{m.id}/qr.svg" if join else None,
                    "apple_pkpass": f"/api/members/{m.id}/apple.pkpass"},
        "pass_view": build_pass_view(db, m.id).__dict__,
    }


@router.get("/members/{member_id}/qr.svg")
def member_qr(member_id: int, db: Session = Depends(get_db)):
    m = _member(db, member_id)
    join = _public_join_url(m.serial_number)
    if not join:
        raise HTTPException(409, "PUBLIC_BASE_URL is not set")
    return Response(segno.make(join, error="m").svg_inline(scale=6, border=2), media_type="image/svg+xml")


@router.get("/members/{member_id}/apple.pkpass")
def member_pkpass(member_id: int, db: Session = Depends(get_db)):
    m = _member(db, member_id)
    try:
        data = issue_pkpass(db, m, "admin download")
    except AppleNotConfigured as exc:
        raise HTTPException(503, str(exc))
    return Response(data, media_type="application/vnd.apple.pkpass",
                    headers={"Content-Disposition": f'attachment; filename="{m.serial_number[:8]}.pkpass"'})


@router.post("/members/{member_id}/google/save-link")
def member_google_link(member_id: int, db: Session = Depends(get_db)):
    _member(db, member_id)
    if not get_settings().google_configured:
        raise HTTPException(503, "Google Wallet not configured")
    url, reason = google_save_link(db, member_id)
    if url is None:
        raise HTTPException(502, reason)
    return {"save_url": url}


@router.post("/members/{member_id}/google/refresh")
def member_google_refresh(member_id: int, db: Session = Depends(get_db)):
    _member(db, member_id)
    return {"has_users": refresh_google_install_state(db, member_id)}


# ---------------------------------------------------------------- ledger
class OrderIn(BaseModel):
    external_order_id: str | None = Field(default=None, max_length=100)
    total: float = Field(gt=0, le=1_000_000)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    push: bool = False


@router.post("/members/{member_id}/orders")
def add_test_order(member_id: int, body: OrderIn, db: Session = Depends(get_db)):
    _member(db, member_id)
    order_id = body.external_order_id or f"TEST-{int(time.time() * 1000)}"
    try:
        r = record_test_order(db, member_id=member_id, external_order_id=order_id,
                              total_cents=int(round(body.total * 100)), currency=body.currency.upper(),
                              points_per_unit=get_settings().points_per_currency_unit)
        db.commit()
    except LedgerError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc))
    m = db.get(Member, member_id, populate_existing=True)
    job = push.enqueue(db, [member_id], None) if body.push and not r.replayed else None
    return {"order_id": order_id, "replayed": r.replayed,
            "points_awarded": 0 if (r.entry is None or r.replayed) else r.entry.entry.points,
            "ledger_entry_id": r.entry.entry.id if r.entry else None, "balance": m.points_balance,
            "push_job_id": job.id if job else None}


class RedeemIn(BaseModel):
    points: int = Field(gt=0)
    idempotency_key: str = Field(min_length=1, max_length=150)
    note: str = Field(default="", max_length=200)


@router.post("/members/{member_id}/redeem")
def redeem(member_id: int, body: RedeemIn, db: Session = Depends(get_db)):
    _member(db, member_id)
    try:
        r = post_entry(db, member_id=member_id, kind="redeem", points=-body.points,
                       idempotency_key=f"redeem:{body.idempotency_key}", source_type="manual_redeem",
                       source_id=body.idempotency_key, note=body.note)
        db.commit()
    except LedgerError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc))
    m = db.get(Member, member_id, populate_existing=True)
    return {"replayed": r.replayed, "ledger_entry_id": r.entry.id, "balance": m.points_balance}


@router.get("/members/{member_id}/reconcile")
def member_reconcile(member_id: int, db: Session = Depends(get_db)):
    _member(db, member_id)
    return reconcile(db, member_id).__dict__


# ---------------------------------------------------------------- push
class PushIn(BaseModel):
    member_ids: list[int] = Field(min_length=1, max_length=500)
    message: str | None = Field(default=None, max_length=300)
    # Passive lock-screen date carried on the pass itself. Set it to a moment that matters to the
    # holder (a payout date, a document deadline) and iOS surfaces the pass near then, free of charge.
    # Omit to leave the current value alone; send clear_relevant_date to remove it.
    relevant_date: datetime | None = None
    clear_relevant_date: bool = False


@router.post("/push", status_code=202)
def push_update(body: PushIn, db: Session = Depends(get_db)):
    found = set(db.execute(select(Member.id).where(Member.id.in_(body.member_ids))).scalars())
    missing = [i for i in body.member_ids if i not in found]
    if missing:
        raise HTTPException(404, f"unknown members: {missing}")
    if body.relevant_date is not None or body.clear_relevant_date:
        when = body.relevant_date
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        for m in db.execute(select(Member).where(Member.id.in_(body.member_ids))).scalars():
            m.pass_relevant_date = None if body.clear_relevant_date else when
        db.commit()
    job = push.enqueue(db, body.member_ids, (body.message or "").strip() or None)
    return {"job_id": job.id, "status": job.status}


@router.get("/push/{job_id}")
def push_status(job_id: int, db: Session = Depends(get_db)):
    job = db.get(PushJob, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    evs = db.execute(select(DeliveryEvent).where(DeliveryEvent.job_id == job_id)
                     .order_by(DeliveryEvent.id)).scalars().all()
    return {"id": job.id, "status": job.status, "member_ids": job.member_ids, "message": job.message,
            "summary": job.summary, "created_at": _iso(job.created_at), "finished_at": _iso(job.finished_at),
            "events": [event_dict(e) for e in evs]}


@router.get("/events")
def list_events(member_id: int | None = None, limit: int = 100, db: Session = Depends(get_db)):
    q = select(DeliveryEvent).order_by(desc(DeliveryEvent.id)).limit(min(limit, 500))
    if member_id is not None:
        q = q.where(DeliveryEvent.member_id == member_id)
    return [event_dict(e) for e in db.execute(q).scalars()]
