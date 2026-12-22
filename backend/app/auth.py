"""Who is calling, and which client's workspace they are in.

There is no public signup. An account exists only because ADMIN_EMAIL issued an invite for that
exact address. Passwords are scrypt hashes; session and invite tokens are stored only as SHA-256.
"""
import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import Invite, LoginSession, Store, User

COOKIE = "wallet_session"
SESSION_DAYS = 14
INVITE_DAYS = {"client": 7, "reset": 1, "admin": 1}
MIN_PASSWORD = 10


def now() -> datetime:
    return datetime.now(timezone.utc)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_admin_email(email: str) -> bool:
    admin = normalize_email(get_settings().admin_email)
    return bool(admin) and normalize_email(email) == admin


# ---------------------------------------------------------------- passwords
def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(_scrypt(password, salt)).decode()}"


def check_password(password: str, stored: str) -> bool:
    _, salt, expected = stored.split("$")
    return hmac.compare_digest(_scrypt(password, base64.b64decode(salt)), base64.b64decode(expected))


_DUMMY = hash_password(secrets.token_urlsafe(16))


# ---------------------------------------------------------------- rate limit (one process, in memory)
_attempts: dict[str, deque] = defaultdict(deque)


def throttle(key: str, limit: int, seconds: int = 900) -> None:
    q, t = _attempts[key], time.monotonic()
    while q and q[0] < t - seconds:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
    q.append(t)


def reset_throttle() -> None:
    _attempts.clear()


def client_ip(request: Request) -> str:
    if get_settings().trust_real_ip and (ip := request.headers.get("x-real-ip")):
        return ip
    return request.client.host if request.client else "?"


# ---------------------------------------------------------------- login
def authenticate(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    # Hash either way, so response time does not reveal which addresses have accounts.
    ok = check_password(password, user.password_hash if user else _DUMMY)
    if user is None or not ok:
        raise HTTPException(401, "That email and password do not match an account.")
    return user


def start_session(db: Session, user: User, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    db.add(LoginSession(token_hash=digest(token), user_id=user.id, expires_at=now() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/",
                        secure=get_settings().hosted)


# ---------------------------------------------------------------- invites
def issue_invite(db: Session, kind: str, email: str, business_name: str = "") -> tuple[Invite, str]:
    """Any earlier unused link of the same kind for this address stops working."""
    email, token = normalize_email(email), secrets.token_urlsafe(32)
    for old in db.scalars(select(Invite).where(Invite.email == email, Invite.kind == kind,
                                               Invite.accepted_at.is_(None), Invite.revoked_at.is_(None))):
        old.revoked_at = now()
    invite = Invite(kind=kind, email=email, business_name=business_name.strip(), token_hash=digest(token),
                    expires_at=now() + timedelta(days=INVITE_DAYS[kind]))
    db.add(invite)
    db.commit()
    # In the URL fragment, so the token is never sent in a request line or written to a server log.
    return invite, f"{get_settings().app_base_url.rstrip('/')}/#/invite/{token}"


def open_invite(db: Session, token: str, *, lock: bool = False) -> Invite:
    q = select(Invite).where(Invite.token_hash == digest(token))
    invite = db.scalar(q.with_for_update() if lock else q)
    if invite is None or invite.accepted_at or invite.revoked_at or invite.expires_at < now():
        raise HTTPException(404, "This link has expired or was already used. Ask Superwave for a new one.")
    return invite


# ---------------------------------------------------------------- request dependencies
@dataclass
class Me:
    user: User
    session: LoginSession


def same_origin(request: Request) -> None:
    """CSRF: browsers always send Origin on cross-site writes, and SameSite=Lax backs this up."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
        if origin.rstrip("/") not in {o.rstrip("/") for o in get_settings().cors_origin_list}:
            raise HTTPException(403, "Request came from another site")


def signed_in(request: Request, db: Session = Depends(get_db)) -> Me:
    same_origin(request)
    token = request.cookies.get(COOKIE)
    s = db.scalar(select(LoginSession).where(LoginSession.token_hash == digest(token))) if token else None
    if s is None or s.expires_at < now():
        raise HTTPException(401, "Sign in to continue")
    user = db.get(User, s.user_id)
    if user.is_admin and not is_admin_email(user.email):
        raise HTTPException(401, "Sign in to continue")
    return Me(user, s)


def admin_only(me: Me = Depends(signed_in)) -> Me:
    if not me.user.is_admin:
        raise HTTPException(404, "Not found")
    return me


def workspace(me: Me = Depends(signed_in), db: Session = Depends(get_db)) -> Store:
    store_id = me.session.acting_store_id if me.user.is_admin else me.user.store_id
    if store_id is None:
        raise HTTPException(409, "Open a client first")
    store = db.get(Store, store_id)
    if store.status != "active" and not me.user.is_admin:
        raise HTTPException(403, "This account is paused. Contact Superwave.")
    return store


def ready_workspace(store: Store = Depends(workspace)) -> Store:
    """Customers and pushes stay locked until setup, which includes the consent confirmation."""
    if store.onboarded_at is None:
        raise HTTPException(409, "Finish setting up your business first")
    return store
