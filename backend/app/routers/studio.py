"""Business setup and the pass design studio.

Edits are saved to a draft. Publishing copies the draft into the live design, creates or updates the
client's own Google class, and refreshes passes that are already saved: silently, or with one
notification to everyone who has the pass, whichever the person chose.
"""
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse

import segno
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Me, ready_workspace, signed_in, workspace
from ..config import get_settings
from ..db import get_db
from ..models import Member, PassTemplate, PastDesign, PushJob, SavedDesign, Store, WalletPass
from ..security import test_pass_token
from ..services import assets, push, updates, walletwallet
from ..services.design import Design, review
from ..services.pass_view import live_design
from ..services.wallet import google_holds, saved_member_ids, send_test_pass, sync_class
from ..tenancy import get_template

router = APIRouter(prefix="/api", tags=["studio"])


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _platform() -> str:
    return walletwallet.PLATFORM if walletwallet.on() else "google"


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
def studio_dict(db: Session, store: Store) -> dict:
    t = get_template(db, store.id)
    s = get_settings()
    installed = db.scalar(select(WalletPass.id).join(Member).where(
        Member.store_id == store.id, WalletPass.platform == _platform(), WalletPass.google_has_users).limit(1))
    design = Design.model_validate(t.draft) if t.draft else live_design(t)
    return {"design": design.model_dump(mode="json"), "has_draft": t.draft is not None, "version": t.version,
            "published_at": _iso(t.published_at), "checks": review(design), "website": store.website,
            "google": {"available": s.passes_configured,
                       "live": t.published_at is not None and t.google_class_synced_version == t.version,
                       "error": t.google_error, "installed": installed is not None},
            # Flips on by itself once the App Store Connect key is added.
            "apple": {"available": s.walletwallet_configured or s.asc_configured or s.apple_configured}}


def _check_assets(store: Store, t: PassTemplate, d: Design) -> None:
    known = live_design(t).asset_names()
    if any(n not in known and not assets.owned_by(store.id, n) for n in d.asset_names()):
        raise HTTPException(422, "Upload that image again")


def _keep_draft(t: PassTemplate, d: Design) -> None:
    t.draft = None if t.published_at and d == live_design(t) else d.model_dump(mode="json")


MAX_OLD_DRAFTS = 30


def _remember(db: Session, t: PassTemplate, d: Design, version: int | None, when: datetime | None = None) -> None:
    """Add to My passes, unless this exact version or draft is already there."""
    design = d.model_dump(mode="json")
    mine = select(PastDesign).where(PastDesign.store_id == t.store_id).order_by(PastDesign.id.desc())
    if version is not None:
        if db.scalar(mine.where(PastDesign.version == version).limit(1)):
            return
    else:
        drafts = list(db.scalars(mine.where(PastDesign.version.is_(None))))
        for old in drafts:
            if old.design == design:
                old.created_at = datetime.now(timezone.utc)
                return
        for old in drafts[MAX_OLD_DRAFTS - 1:]:
            db.delete(old)
    db.add(PastDesign(store_id=t.store_id, version=version, design=design,
                      created_at=when or datetime.now(timezone.utc)))


def _set_aside(db: Session, t: PassTemplate) -> None:
    """Called whenever something else is about to replace the draft."""
    if t.draft:
        _remember(db, t, Design.model_validate(t.draft), None)


def _ready(d: Design) -> None:
    problem = next((c for c in review(d) if c["level"] == "error"), None)
    if problem:
        raise HTTPException(422, problem["message"])


@router.get("/studio")
def get_studio(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    return studio_dict(db, store)


@router.put("/studio/draft")
def save_draft(body: Design, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """Half-finished blocks are fine here. Publishing and testing are where they must be complete."""
    t = get_template(db, store.id)
    _check_assets(store, t, body)
    _keep_draft(t, body)
    db.commit()
    return studio_dict(db, store)


@router.delete("/studio/draft")
def discard_draft(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    t = get_template(db, store.id)
    _set_aside(db, t)
    t.draft = None
    db.commit()
    return studio_dict(db, store)


class Notice(updates.Text):
    key: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")  # one per opened window, so a double click notifies once


class PublishIn(BaseModel):
    notify: Notice | None = None  # none: update silently


def _go_live(t: PassTemplate, d: Design) -> None:
    for k, v in d.model_dump(mode="json").items():
        setattr(t, k, v)
    # The Apple renderer still reads these.
    front = {b.type for r in d.layout.rows for b in r}
    t.show_balance, t.show_tier = "points" in front, "level" in front
    t.show_member_name, t.show_member_since = "name" in front, "since" in front
    t.hero_asset = d.layout.banner.asset if d.layout.banner else None
    t.custom_fields = [{"label": b.label, "value": b.value} for r in d.layout.rows for b in r if b.type == "text"]
    t.draft = None
    t.version += 1
    t.updated_at = t.published_at = datetime.now(timezone.utc)


def _holders(db: Session, store: Store) -> list[Member]:
    """Everyone who has the pass in their wallet right now."""
    return list(db.scalars(select(Member).where(Member.id.in_(saved_member_ids(db, store.id))).order_by(Member.id)))


def _to_everyone(text: updates.Text, people: list[Member]) -> updates.UpdateIn:
    # Built without the 500 people limit of the Update window: this is for all of them.
    return updates.UpdateIn.model_construct(member_ids=[m.id for m in people], change=updates.Change(), notify=True,
                                            title=text.title, message=text.message, link=text.link)


@router.post("/studio/publish/preview")
def preview_publish(body: updates.Text, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """How many people have the pass, and what a notification would look like once the draft is live. Changes nothing."""
    t, people = get_template(db, store.id), _holders(db, store)
    if not people:
        return {"people": 0, "notify": 0, "checks": [], "sample": None}
    if t.draft is not None:
        _go_live(t, Design.model_validate(t.draft))  # the message is checked against the new design, then undone
    out = updates.plan(db, store, t, _to_everyone(body, people), people, {m.id for m in people})
    db.rollback()
    return {"people": len(people), "notify": out["counts"].get("notify", 0), "checks": out["checks"], "sample": out["sample"]}


@router.post("/studio/publish")
def publish(body: PublishIn | None = None, me: Me = Depends(signed_in), store: Store = Depends(ready_workspace),
            db: Session = Depends(get_db)):
    return publish_design(db, store, body.notify if body else None, me.user.id)


def publish_design(db: Session, store: Store, notice: Notice | None = None, user_id: int = 0) -> dict:
    """With a notice, a message that cannot go out stops the whole thing, so nothing is half done."""
    t = db.scalar(select(PassTemplate).where(PassTemplate.store_id == store.id).with_for_update())
    if store.status != "active":
        raise HTTPException(403, "This client is paused")
    d = Design.model_validate(t.draft) if t.draft else live_design(t)
    _ready(d)
    if t.draft is not None or t.published_at is None:
        _check_assets(store, t, d)
        if t.published_at is not None:  # published before this list existed
            _remember(db, t, live_design(t), t.version, t.published_at)
        _go_live(t, d)
        _remember(db, t, d, t.version)
    told: list[Member] = []
    done = db.scalar(select(PushJob).where(PushJob.store_id == store.id, PushJob.key == notice.key)) if notice else None
    if notice and done is None:
        told = _holders(db, store)
        if not told:
            raise HTTPException(422, "Nobody has this pass in their wallet yet, so there is nobody to notify")
        checks = updates.plan(db, store, t, _to_everyone(notice, told), told, {m.id for m in told})["checks"]
        if checks and checks[0]["level"] == "error":
            raise HTTPException(422, checks[0]["message"])
    db.commit()
    check, job_id = None, done.id if done else None
    if get_settings().passes_configured and not sync_class(db, t):
        check = None if walletwallet.on() else google_holds(db, t)
        ids = list(db.scalars(select(Member.id).join(WalletPass).where(
            Member.store_id == store.id, WalletPass.platform == _platform())))
        if told:
            job = updates.commit(db, store, t, _to_everyone(notice, told), notice.key, told, user_id)
            push.submit(job.id)
            job_id = job.id
        rest = set(ids) - {m.id for m in told}
        if rest and done is None:
            push.enqueue(db, store.id, sorted(rest), None, silent=True)
    return studio_dict(db, store) | {"google_check": check, "job_id": job_id}


@router.post("/studio/assets/{kind}")
def upload_asset(kind: str, file: UploadFile = File(...), store: Store = Depends(workspace)):
    """Stores the image only. It reaches a pass once a design that uses it is published."""
    if kind not in assets.KINDS:
        raise HTTPException(404, "unknown image type")
    data = file.file.read(assets.MAX_UPLOAD_BYTES + 1)
    try:
        return {"name": assets.save_upload(store.id, kind, data)}
    except ValueError as exc:
        raise HTTPException(400, f"Could not use that image: {exc}")


@router.get("/studio/assets/{name}")
def read_asset(name: str, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    if not (assets.owned_by(store.id, name) or name in live_design(get_template(db, store.id)).asset_names()
            or any(name in Design.model_validate(s.design).asset_names() for s in _templates(db, store) if s.shared)):
        raise HTTPException(404, "not found")
    img = assets.load_asset(name)
    if img is None:
        raise HTTPException(404, "not found")
    return Response(assets.png_bytes(img), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@router.post("/studio/test-pass")
def test_pass(me: Me = Depends(signed_in), store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """The design as it is now, published or not, on the phone of the person signed in."""
    base = get_settings().public_https_base
    if base is None or not get_settings().passes_configured:
        raise HTTPException(503, "Phones cannot reach the platform yet: the wallet connection or PUBLIC_BASE_URL is not set")
    if store.status != "active":
        raise HTTPException(403, "This client is paused")
    t = get_template(db, store.id)
    d = Design.model_validate(t.draft) if t.draft else live_design(t)
    _ready(d)
    error = send_test_pass(db, t, d, me.user.id, me.user.name or "Test")
    db.commit()
    if error:
        raise HTTPException(502, f"This design was not accepted: {error}")
    url = f"{base}/t/{test_pass_token(store.id, me.user.id)}"
    return {"url": url, "qr": segno.make(url, error="m").svg_inline(scale=6, border=2)}


# ---------------------------------------------------------------- my passes
@router.get("/studio/passes")
def list_passes(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """One example of every version, newest first, with how many people have it saved right now, then
    drafts that were set aside. Any published change, even one letter, is its own version."""
    t = get_template(db, store.id)
    saved = saved_member_ids(db, store.id)
    on = Counter(db.scalars(select(WalletPass.design_version).join(Member).where(
        Member.store_id == store.id, WalletPass.platform == _platform(), WalletPass.member_id.in_(saved))))
    rows = db.scalars(select(PastDesign).where(PastDesign.store_id == store.id)
                      .order_by(PastDesign.created_at.desc(), PastDesign.id.desc()))
    out = [{"id": p.id, "version": p.version, "newest": False, "users": on[p.version] if p.version else 0,
            "at": _iso(p.created_at), "design": Design.model_validate(p.design).model_dump(mode="json")}
           for p in rows if p.version is None or t.published_at is None or p.version != t.version]
    if t.published_at is not None:
        out.insert(0, {"id": 0, "version": t.version, "newest": True, "users": on[t.version],
                       "at": _iso(t.published_at), "design": live_design(t).model_dump(mode="json")})
    total = sum(on.values())
    return {"passes": out, "users": total, "unknown": total - sum(p["users"] for p in out)}


@router.post("/studio/passes/keep")
def keep_draft(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """Before starting over in the studio, so the current draft can be found again."""
    _set_aside(db, get_template(db, store.id))
    db.commit()
    return {"ok": True}


@router.post("/studio/passes/{pass_id}/use")
def use_pass(pass_id: int, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """Open an old pass as the draft. Customers see nothing until it is published. 0 is the live one."""
    t = get_template(db, store.id)
    p = db.get(PastDesign, pass_id) if pass_id else None
    if pass_id and (p is None or p.store_id != store.id):
        raise HTTPException(404, "Unknown pass")
    d = Design.model_validate(p.design) if p else live_design(t)
    _set_aside(db, t)
    _keep_draft(t, d)
    db.commit()
    return studio_dict(db, store)


# ---------------------------------------------------------------- saved templates
MAX_TEMPLATES = 50


class TemplateDetails(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    shared: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("give it a name")
        return v.strip()


class TemplateIn(TemplateDetails):
    design: Design
    replace: bool = False


def _templates(db: Session, store: Store) -> list[SavedDesign]:
    return list(db.scalars(select(SavedDesign).where((SavedDesign.store_id == store.id) | SavedDesign.shared)
                           .order_by(SavedDesign.shared, SavedDesign.name)))


def _template(db: Session, store: Store, template_id: int) -> SavedDesign:
    s = db.get(SavedDesign, template_id)
    if s is None or not (s.store_id == store.id or s.shared):
        raise HTTPException(404, "Unknown template")
    return s


@router.get("/studio/templates")
def list_templates(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    return [{"id": s.id, "name": s.name, "shared": s.shared, "mine": s.store_id == store.id,
             "design": Design.model_validate(s.design).model_dump(mode="json")} for s in _templates(db, store)]


@router.post("/studio/templates")
def save_template(body: TemplateIn, me: Me = Depends(signed_in), store: Store = Depends(workspace),
                  db: Session = Depends(get_db)):
    if body.shared and not me.user.is_admin:
        raise HTTPException(403, "Only Superwave can share templates with every client")
    _check_assets(store, get_template(db, store.id), body.design)
    mine = select(SavedDesign).where(SavedDesign.store_id == store.id)
    s = db.scalar(mine.where(SavedDesign.name == body.name))
    if s is not None and not body.replace:
        raise HTTPException(409, "You already have a template with that name")
    if s is not None and s.shared and not me.user.is_admin:
        raise HTTPException(403, "Superwave shares that template with every client. Pick another name.")
    if s is None:
        if len(db.scalars(mine).all()) >= MAX_TEMPLATES:
            raise HTTPException(409, f"You can keep {MAX_TEMPLATES} templates. Delete one first.")
        s = SavedDesign(store_id=store.id, name=body.name)
        db.add(s)
    s.design, s.shared = body.design.model_dump(mode="json"), body.shared
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "You already have a template with that name")
    return list_templates(store, db)


@router.put("/studio/templates/{template_id}")
def edit_template(template_id: int, body: TemplateDetails, me: Me = Depends(signed_in),
                  store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """Rename it, or start or stop sharing it. The design stays as it was saved."""
    s = _template(db, store, template_id)
    if s.store_id != store.id or ((s.shared or body.shared) and not me.user.is_admin):
        raise HTTPException(403, "Only Superwave can change shared templates")
    s.name, s.shared = body.name, body.shared
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "You already have a template with that name")
    return list_templates(store, db)


@router.delete("/studio/templates/{template_id}")
def delete_template(template_id: int, me: Me = Depends(signed_in), store: Store = Depends(workspace),
                    db: Session = Depends(get_db)):
    s = _template(db, store, template_id)
    if s.store_id != store.id or (s.shared and not me.user.is_admin):
        raise HTTPException(403, "Only Superwave can delete this template")
    db.delete(s)
    db.commit()
    return list_templates(store, db)


@router.post("/studio/templates/{template_id}/use")
def use_template(template_id: int, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    """Becomes the draft. Another client's shared template lends its look and layout, never its brand."""
    s, t = _template(db, store, template_id), get_template(db, store.id)
    d = Design.model_validate(s.design)
    if s.store_id != store.id:
        now = Design.model_validate(t.draft) if t.draft else live_design(t)
        keep = ("brand_name", "program_name", "description", "logo_asset", "icon_asset", "pass_locations",
                "pass_max_distance")
        d = d.model_copy(update={k: getattr(now, k) for k in keep})
        for f in ("logo_style", "wide_logo", "logo_scale", "logo_color"):
            setattr(d.layout, f, getattr(now.layout, f))
        for i in d.layout.image_blocks():
            i.asset = assets.clone(store.id, i.asset)
    _set_aside(db, t)
    _keep_draft(t, d)
    db.commit()
    return studio_dict(db, store)
