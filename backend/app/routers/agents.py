"""The studio's side of connecting an agent: answer a request, and manage what is connected."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import oauth
from ..auth import Me, signed_in, workspace
from ..db import get_db
from ..models import AgentAccess, PassTemplate, Store

router = APIRouter(prefix="/api/agents", tags=["agents"])
GONE = "This request has expired. Go back to the app and connect again."


class May(BaseModel):
    can_publish: bool = False
    can_notify: bool = False


class ApproveIn(May):
    store_id: int


def _stores(db: Session, me: Me) -> list[tuple[Store, str]]:
    q = (select(Store, PassTemplate.brand_name).join(PassTemplate, PassTemplate.store_id == Store.id)
         .where(Store.status == "active", Store.onboarded_at.is_not(None)).order_by(Store.id))
    return list(db.execute(q if me.user.is_admin else q.where(Store.id == me.user.store_id)).all())


@router.get("/requests/{request_id}")
def read_request(request_id: str, me: Me = Depends(signed_in), db: Session = Depends(get_db)):
    w = oauth.waiting(request_id)
    if w is None:
        raise HTTPException(404, GONE)
    return {"name": w.name, "host": w.host, "local": oauth.is_local(w.params.redirect_uri),
            "clients": [{"id": s.id, "name": name} for s, name in _stores(db, me)],
            "open": me.session.acting_store_id if me.user.is_admin else me.user.store_id}


@router.post("/requests/{request_id}/approve")
def approve(request_id: str, body: ApproveIn, me: Me = Depends(signed_in), db: Session = Depends(get_db)):
    if body.store_id not in {s.id for s, _ in _stores(db, me)}:
        raise HTTPException(404, "Pick a client that is active and set up")
    to = oauth.approve(request_id, store_id=body.store_id, user_id=me.user.id, can_publish=body.can_publish,
                       can_notify=body.can_notify)
    if to is None:
        raise HTTPException(404, GONE)
    return {"redirect": to}


@router.post("/requests/{request_id}/deny")
def deny(request_id: str, me: Me = Depends(signed_in)):
    to = oauth.deny(request_id)
    if to is None:
        raise HTTPException(404, GONE)
    return {"redirect": to}


@router.get("")
def connections(store: Store = Depends(workspace), db: Session = Depends(get_db)):
    rows = db.scalars(select(AgentAccess).where(AgentAccess.store_id == store.id, AgentAccess.revoked_at.is_(None))
                      .order_by(AgentAccess.id.desc()))
    return {"url": oauth.mcp_url(), "connections": [
        {"id": a.id, "name": a.name, "host": a.host, "can_publish": a.can_publish, "can_notify": a.can_notify,
         "created_at": a.created_at.isoformat(),
         "last_used_at": a.last_used_at.isoformat() if a.last_used_at else None} for a in rows]}


def _mine(db: Session, store: Store, access_id: int) -> AgentAccess:
    a = db.get(AgentAccess, access_id)
    if a is None or a.store_id != store.id or a.revoked_at:
        raise HTTPException(404, "That agent is no longer connected")
    return a


@router.put("/{access_id}")
def change(access_id: int, body: May, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    a = _mine(db, store, access_id)
    a.can_publish, a.can_notify = body.can_publish, body.can_notify
    db.commit()
    return connections(store, db)


@router.delete("/{access_id}")
def remove(access_id: int, store: Store = Depends(workspace), db: Session = Depends(get_db)):
    oauth.disconnect(db, AgentAccess.id == _mine(db, store, access_id).id)
    db.commit()
    return connections(store, db)
