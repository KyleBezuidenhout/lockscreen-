"""Business setup and the pass design studio.

Edits are saved to a draft. Publishing copies the draft into the live design, creates or updates the
client's own Google class, and quietly refreshes passes that are already saved.
"""
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import segno
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Me, ready_workspace, signed_in, workspace
from ..config import get_settings
from ..db import get_db
from ..models import Member, PassTemplate, Store, WalletPass
from ..services import assets, push
from ..services.wallet import sync_class
from ..tenancy import get_template

router = APIRouter(prefix="/api", tags=["studio"])
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ---------------------------------------------------------------- business setup
class BusinessIn(BaseModel):
    brand_name: str = Field(min_length=1, max_length=100)
    website: str = Field(min_length=1, max_length=300)
    support_email: EmailStr
    about: str = Field(default="", max_length=600)
    consent: bool = False

    @field_validator("website")
    @classmethod
    def _web(cls, v: str) -> str:
        v = v.strip()
        url = urlparse(v if "://" in v else f"https://{v}")
        if url.scheme not in ("http", "https") or "." not in (url.hostname or "") or url.username:
            raise ValueError("enter a website like example.com")
        return url.geturl()


@router.get("/business")
def get_business(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    return {"brand_name": get_template(db, store.id).brand_name, "website": store.website,
            "support_email": store.support_email, "about": store.about,
            "consent": store.consent_confirmed_at is not None, "onboarded": store.onboarded_at is not None}


@router.put("/business")
def save_business(body: BusinessIn, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    if not body.consent and store.consent_confirmed_at is None:
        raise HTTPException(422, "Confirm that your customers have agreed to get updates")
    now = datetime.now(timezone.utc)
    store.website, store.support_email, store.about = body.website, body.support_email.lower(), body.about.strip()
    store.domain = (urlparse(body.website).hostname or "")[:200]
    store.consent_confirmed_at = store.consent_confirmed_at or now
    if store.onboarded_at is None:
        store.onboarded_at = now
        t = get_template(db, store.id)
        store.name = t.brand_name = body.brand_name.strip()
        t.program_name, t.description = f"{t.brand_name} Rewards"[:100], f"{t.brand_name} pass"[:200]
    db.commit()
    return get_business(store, db)


# ---------------------------------------------------------------- design
class PassLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    relevantText: str | None = Field(default=None, max_length=100)


class CustomField(BaseModel):
    label: str = Field(min_length=1, max_length=30)
    value: str = Field(min_length=1, max_length=60)


class Design(BaseModel):
    brand_name: str = Field(min_length=1, max_length=100)
    program_name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=200)
    background_color: str
    foreground_color: str = "#ffffff"  # Apple only: Google picks its own text color
    label_color: str = "#ffffff"       # Apple only
    balance_label: str = Field(min_length=1, max_length=40)
    tier_label: str = Field(min_length=1, max_length=40)
    show_balance: bool = True
    show_tier: bool = True
    show_member_name: bool = True
    show_member_since: bool = True
    tier_thresholds: dict[str, int] = Field(max_length=8)
    custom_fields: list[CustomField] = Field(default_factory=list, max_length=3)
    logo_asset: str | None = None
    icon_asset: str | None = None
    hero_asset: str | None = None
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
        if not v or min(v.values()) != 0 or any(not k.strip() or len(k) > 40 for k in v):
            raise ValueError("levels need a name each, and one level starting at 0")
        return v


def live_design(t: PassTemplate) -> dict:
    return {k: getattr(t, k) for k in Design.model_fields}


def studio_dict(db: Session, store: Store) -> dict:
    t = get_template(db, store.id)
    s = get_settings()
    installed = db.scalar(select(WalletPass.id).join(Member).where(
        Member.store_id == store.id, WalletPass.platform == "google", WalletPass.google_has_users).limit(1))
    return {"design": t.draft or live_design(t), "has_draft": t.draft is not None, "version": t.version,
            "published_at": _iso(t.published_at),
            "google": {"available": s.google_configured,
                       "live": t.published_at is not None and t.google_class_synced_version == t.version,
                       "error": t.google_error, "installed": installed is not None},
            # Flips on by itself once the App Store Connect key is added.
            "apple": {"available": s.asc_configured or s.apple_configured}}


def _check_assets(store: Store, t: PassTemplate, d: Design) -> None:
    for k in ("logo_asset", "icon_asset", "hero_asset"):
        name = getattr(d, k)
        if name != getattr(t, k) and not assets.owned_by(store.id, name):
            raise HTTPException(422, "Upload that image again")


@router.get("/studio")
def get_studio(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    return studio_dict(db, store)


@router.put("/studio/draft")
def save_draft(body: Design, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    t = get_template(db, store.id)
    _check_assets(store, t, body)
    design = body.model_dump(mode="json")
    t.draft = None if t.published_at and design == live_design(t) else design
    db.commit()
    return studio_dict(db, store)


@router.delete("/studio/draft")
def discard_draft(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    get_template(db, store.id).draft = None
    db.commit()
    return studio_dict(db, store)


@router.post("/studio/publish")
def publish(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    t = db.scalar(select(PassTemplate).where(PassTemplate.store_id == store.id).with_for_update())
    if store.status != "active":
        raise HTTPException(403, "This client is paused")
    if t.draft is not None or t.published_at is None:
        try:
            d = Design.model_validate(t.draft or live_design(t))
        except ValidationError as exc:
            raise HTTPException(422, f"Check the design: {exc.errors()[0]['msg']}")
        _check_assets(store, t, d)
        for k, v in d.model_dump(mode="json").items():
            setattr(t, k, v)
        t.draft = None
        t.version += 1
        t.updated_at = t.published_at = datetime.now(timezone.utc)
    db.commit()
    if get_settings().google_configured and not sync_class(db, t):
        ids = list(db.scalars(select(Member.id).join(WalletPass).where(
            Member.store_id == store.id, WalletPass.platform == "google")))
        if ids:
            push.enqueue(db, store.id, ids, None, silent=True)
    return studio_dict(db, store)


@router.post("/studio/assets/{kind}")
def upload_asset(kind: str, file: UploadFile = File(...), store: Store = Depends(workspace)):
    """Stores the image only. It reaches a pass once a design that uses it is published."""
    if kind not in ("logo", "hero"):
        raise HTTPException(404, "unknown image type")
    data = file.file.read(assets.MAX_UPLOAD_BYTES + 1)
    try:
        return {"name": assets.save_upload(store.id, kind, data)}
    except ValueError as exc:
        raise HTTPException(400, f"Could not use that image: {exc}")


@router.get("/studio/assets/{name}")
def read_asset(name: str, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    t = get_template(db, store.id)
    if not assets.owned_by(store.id, name) and name not in (t.logo_asset, t.icon_asset, t.hero_asset):
        raise HTTPException(404, "not found")
    img = assets.load_asset(name)
    if img is None:
        raise HTTPException(404, "not found")
    return Response(assets.png_bytes(img), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@router.post("/studio/test-pass")
def test_pass(me: Me = Depends(signed_in), store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """A real pass for the person signed in, so they can see their design on their own phone."""
    base = get_settings().public_https_base
    if get_template(db, store.id).published_at is None:
        raise HTTPException(409, "Publish your design first")
    if base is None:
        raise HTTPException(503, "Phones cannot reach the platform yet: PUBLIC_BASE_URL is not set")
    q = select(Member).where(Member.store_id == store.id, Member.email == me.user.email)
    m = db.scalar(q)
    if m is None:
        m = Member(store_id=store.id, email=me.user.email, first_name=me.user.name or "Test")
        db.add(m)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            m = db.scalar(q)
    url = f"{base}/join/{m.serial_number}"
    return {"url": url, "qr": segno.make(url, error="m").svg_inline(scale=6, border=2)}
