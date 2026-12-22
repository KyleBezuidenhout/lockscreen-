"""Sign-in, invite links, and the Superwave admin's list of clients."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth
from ..agents.oauth import disconnect
from ..auth import Me, admin_only, same_origin, signed_in
from ..db import get_db
from ..models import AgentAccess, Invite, LoginSession, Member, PassTemplate, Store, User
from ..tenancy import create_client, get_template

router = APIRouter(prefix="/api", tags=["accounts"], dependencies=[Depends(same_origin)])


def me_dict(db: Session, me: Me) -> dict:
    store_id = me.session.acting_store_id if me.user.is_admin else me.user.store_id
    store = db.get(Store, store_id) if store_id else None
    return {"email": me.user.email, "name": me.user.name, "is_admin": me.user.is_admin,
            "client": {"id": store.id, "name": get_template(db, store.id).brand_name, "status": store.status,
                       "onboarded": store.onboarded_at is not None} if store else None}


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    auth.throttle(f"login-ip:{auth.client_ip(request)}", 50)
    email = auth.normalize_email(body.email)
    auth.throttle(f"login:{email}:{auth.client_ip(request)}", 10)
    auth.throttle(f"login:{email}", 200)  # high, so a stranger guessing cannot easily lock the owner out
    auth.start_session(db, auth.authenticate(db, body.email, body.password), response)
    return {"ok": True}


@router.post("/auth/logout")
def logout(response: Response, me: Me = Depends(signed_in), db: Session = Depends(get_db)):
    db.delete(me.session)
    db.commit()
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def who_am_i(me: Me = Depends(signed_in), db: Session = Depends(get_db)):
    return me_dict(db, me)


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class AcceptIn(TokenIn):
    name: str = Field(default="", max_length=200)
    password: str = Field(min_length=auth.MIN_PASSWORD, max_length=200)


@router.post("/auth/invite")
def read_invite(body: TokenIn, request: Request, db: Session = Depends(get_db)):
    auth.throttle(f"invite:{auth.client_ip(request)}", 60)
    i = auth.open_invite(db, body.token)
    return {"kind": i.kind, "email": i.email, "business_name": i.business_name}


@router.post("/auth/invite/accept")
def accept_invite(body: AcceptIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """The email comes from the invite, never from the form, so a link only opens the invited account."""
    auth.throttle(f"invite:{auth.client_ip(request)}", 60)
    i = auth.open_invite(db, body.token, lock=True)
    if i.kind == "admin" and not auth.is_admin_email(i.email):
        raise HTTPException(404, "This link has expired or was already used.")
    user = db.scalar(select(User).where(User.email == i.email))
    if user is None:
        if i.kind == "reset":
            raise HTTPException(404, "This link has expired or was already used.")
        store = None if i.kind == "admin" else create_client(db, i.business_name or i.email.split("@")[1])
        user = User(email=i.email, name=body.name.strip(), is_admin=i.kind == "admin",
                    store_id=store.id if store else None, password_hash="")
        db.add(user)
    elif i.kind == "client":
        raise HTTPException(409, "This email already has an account. Sign in instead.")
    user.password_hash = auth.hash_password(body.password)
    i.accepted_at = auth.now()
    db.flush()
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    disconnect(db, AgentAccess.user_id == user.id)  # a new password ends everything the old one opened
    auth.start_session(db, user, response)
    return {"ok": True}


# ---------------------------------------------------------------- Superwave admin
admin = APIRouter(prefix="/admin", dependencies=[Depends(admin_only)])


class InviteIn(BaseModel):
    email: EmailStr
    business_name: str = Field(min_length=1, max_length=80)


def _store(db: Session, store_id: int) -> Store:
    s = db.get(Store, store_id)
    if s is None:
        raise HTTPException(404, "client not found")
    return s


@admin.get("/clients")
def list_clients(db: Session = Depends(get_db)):
    users = {u.store_id: u for u in db.scalars(select(User).where(User.store_id.is_not(None)))}
    counts = dict(db.execute(select(Member.store_id, func.count()).group_by(Member.store_id)).all())
    rows = db.execute(select(Store, PassTemplate).join(PassTemplate, PassTemplate.store_id == Store.id)
                      .order_by(Store.id)).all()
    pending = db.scalars(select(Invite).where(Invite.kind == "client", Invite.accepted_at.is_(None),
                                              Invite.revoked_at.is_(None)).order_by(Invite.id.desc())).all()
    return {
        "clients": [{"id": s.id, "name": t.brand_name, "email": users[s.id].email if s.id in users else None,
                     "status": s.status, "onboarded": s.onboarded_at is not None, "customers": counts.get(s.id, 0),
                     "published_at": t.published_at.isoformat() if t.published_at else None,
                     "google_live": t.google_class_synced_version is not None, "google_error": t.google_error}
                    for s, t in rows],
        "invites": [{"id": i.id, "email": i.email, "business_name": i.business_name,
                     "expires_at": i.expires_at.isoformat(), "expired": i.expires_at < auth.now()} for i in pending],
    }


@admin.post("/invites", status_code=201)
def invite_client(body: InviteIn, db: Session = Depends(get_db)):
    """The link is returned once and cannot be read back. Inviting the same address again replaces it."""
    email = auth.normalize_email(body.email)
    if auth.is_admin_email(email) or db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "That email already has an account")
    i, link = auth.issue_invite(db, "client", email, body.business_name)
    return {"id": i.id, "email": i.email, "link": link, "expires_at": i.expires_at.isoformat()}


@admin.delete("/invites/{invite_id}")
def revoke_invite(invite_id: int, db: Session = Depends(get_db)):
    i = db.get(Invite, invite_id)
    if i is None or i.accepted_at:
        raise HTTPException(404, "invite not found")
    i.revoked_at = auth.now()
    db.commit()
    return {"ok": True}


@admin.post("/clients/{store_id}/open")
def open_client(store_id: int, me: Me = Depends(admin_only), db: Session = Depends(get_db)):
    me.session.acting_store_id = _store(db, store_id).id
    db.commit()
    return me_dict(db, me)


@admin.post("/close")
def close_client(me: Me = Depends(admin_only), db: Session = Depends(get_db)):
    me.session.acting_store_id = None
    db.commit()
    return me_dict(db, me)


class StatusIn(BaseModel):
    active: bool


@admin.post("/clients/{store_id}/status")
def set_status(store_id: int, body: StatusIn, db: Session = Depends(get_db)):
    """Pausing blocks the client's login, new installs and every push. Saved passes stay in wallets."""
    s = _store(db, store_id)
    s.status = "active" if body.active else "suspended"
    db.commit()
    return {"status": s.status}


@admin.post("/clients/{store_id}/reset-link")
def reset_link(store_id: int, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.store_id == _store(db, store_id).id))
    if user is None:
        raise HTTPException(404, "This client has no login yet")
    i, link = auth.issue_invite(db, "reset", user.email)
    return {"email": user.email, "link": link, "expires_at": i.expires_at.isoformat()}


router.include_router(admin)
