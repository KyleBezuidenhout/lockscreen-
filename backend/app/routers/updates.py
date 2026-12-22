"""The Update window: change customers' progress and notify them, in one step."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Me, ready_workspace, signed_in
from ..db import get_db
from ..models import Member, PushJob, SavedMessage, Store
from ..services import push, updates
from ..services.updates import Text, UpdateIn
from ..services.wallet import saved_member_ids
from ..tenancy import get_template

router = APIRouter(prefix="/api/updates", tags=["updates"], dependencies=[Depends(ready_workspace)])
MAX_SAVED = 50


class SendIn(UpdateIn):
    key: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")  # one per opened window, so a double click sends once


class SavedIn(Text):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Give it a name")
        return v.strip()


def _members(db: Session, store: Store, ids: list[int], lock: bool = False) -> list[Member]:
    q = select(Member).where(Member.store_id == store.id, Member.id.in_(ids)).order_by(Member.id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    found = list(db.scalars(q))
    if len(found) != len(set(ids)):
        raise HTTPException(404, "One of those customers no longer exists")
    return found


def _saved(db: Session, store: Store) -> list[dict]:
    rows = db.scalars(select(SavedMessage).where(SavedMessage.store_id == store.id).order_by(SavedMessage.name))
    return [{"id": s.id, "name": s.name, "title": s.title, "message": s.message, "link": s.link} for s in rows]


@router.get("")
def setup(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """What the published pass calls things. The draft does not count: customers do not have it."""
    t = get_template(db, store.id)
    return {"published": t.published_at is not None, "title": t.program_name, "brand": t.brand_name,
            "points_label": t.balance_label, "level_label": t.tier_label, "percent": updates.is_percent(t),
            "levels": [{"name": n, "points": p} for n, p in sorted((t.tier_thresholds or {}).items(), key=lambda x: x[1])],
            "saved": _saved(db, store)}


@router.post("/preview")
def preview(body: UpdateIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """Changes nothing."""
    members = _members(db, store, body.member_ids)
    out = updates.plan(db, store, get_template(db, store.id), body, members, saved_member_ids(db, store.id))
    out["people"] = [{k: v for k, v in p.items() if k != "_lifetime"} for p in out["people"][:50]]
    return out


@router.post("", status_code=202)
def send(body: SendIn, me: Me = Depends(signed_in), store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    again = select(PushJob).where(PushJob.store_id == store.id, PushJob.key == body.key)
    if done := db.scalar(again):
        return {"job_id": done.id}
    members, t = _members(db, store, body.member_ids, lock=True), get_template(db, store.id)
    checks = updates.plan(db, store, t, body, members, saved_member_ids(db, store.id))["checks"]
    if checks and checks[0]["level"] == "error":
        raise HTTPException(422, checks[0]["message"])
    try:
        job = updates.commit(db, store, t, body, body.key, members, me.user.id)
    except IntegrityError:
        db.rollback()
        if done := db.scalar(again):
            return {"job_id": done.id}
        raise
    push.submit(job.id)
    return {"job_id": job.id}


@router.post("/saved", status_code=201)
def save_message(body: SavedIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """Saving under a name that exists replaces it."""
    s = db.scalar(select(SavedMessage).where(SavedMessage.store_id == store.id, SavedMessage.name == body.name))
    if s is None:
        if len(_saved(db, store)) >= MAX_SAVED:
            raise HTTPException(409, f"You can keep {MAX_SAVED} messages. Delete one first")
        s = SavedMessage(store_id=store.id, name=body.name)
        db.add(s)
    s.title, s.message, s.link = body.title, body.message, body.link.model_dump() if body.link else None
    db.commit()
    return _saved(db, store)


@router.delete("/saved/{saved_id}")
def delete_message(saved_id: int, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    s = db.get(SavedMessage, saved_id)
    if s is None or s.store_id != store.id:
        raise HTTPException(404, "Unknown message")
    db.delete(s)
    db.commit()
    return _saved(db, store)
