"""Connecting an agent. The agent sends the person to the studio, where they are already signed in,
and they choose what it may do. The agent never sees a password.

Requests waiting for an answer and one-time codes live in memory: they last minutes, and there is
one process. Tokens are stored only as SHA-256.
"""
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlparse

import anyio.to_thread
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..auth import digest, is_admin_email, now
from ..config import get_settings
from ..db import session_scope
from ..models import AgentAccess, AgentClient, AgentToken, Store, User
from ..security import decrypt, encrypt

SCOPE, OFFLINE = "passes", "offline_access"
ACCESS, REFRESH, GRACE = timedelta(hours=1), timedelta(days=90), timedelta(seconds=60)
REQUEST_SECONDS, CODE_SECONDS, MAX_WAITING = 600, 60, 1000
LOOPBACK = ("localhost", "127.0.0.1", "::1")
APP_SCHEMES = ("cursor", "vscode")  # desktop apps that open through their own address


def mcp_url() -> str | None:
    base = get_settings().public_https_base
    return f"{base}/mcp" if base else None


def is_local(uri: AnyUrl | str) -> bool:
    return urlparse(str(uri)).hostname in LOOPBACK


def _allowed(uri: AnyUrl) -> bool:
    """The studio sends the browser here after approval, so nothing that could run as a script."""
    u = urlparse(str(uri))
    return bool(u.hostname) and not u.username and (
        u.scheme == "https" or u.scheme in APP_SCHEMES or (u.scheme == "http" and is_local(uri)))


class Client(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        """Apps on someone's own computer pick a new port every time (RFC 8252)."""
        if redirect_uri is not None and is_local(redirect_uri):
            def bare(u):
                p = urlparse(str(u))
                return p.scheme, p.hostname, p.path, p.query
            if any(is_local(u) and bare(u) == bare(redirect_uri) for u in self.redirect_uris or []):
                return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


@dataclass
class Waiting:
    client_id: str
    name: str
    params: AuthorizationParams
    expires: float

    @property
    def host(self) -> str:
        return urlparse(str(self.params.redirect_uri)).hostname or ""


@dataclass
class Grant:
    code: AuthorizationCode
    asked: Waiting
    store_id: int
    user_id: int
    can_publish: bool
    can_notify: bool


_waiting: OrderedDict[str, Waiting] = OrderedDict()
_grants: OrderedDict[str, Grant] = OrderedDict()


def reset() -> None:
    _waiting.clear()
    _grants.clear()


def _put(box: OrderedDict, key: str, value) -> None:
    box[key] = value
    while len(box) > MAX_WAITING:
        box.popitem(last=False)


# ---------------------------------------------------------------- the person's answer, from the studio
def waiting(request_id: str) -> Waiting | None:
    w = _waiting.get(request_id)
    return w if w and w.expires > time.time() else None


def approve(request_id: str, *, store_id: int, user_id: int, can_publish: bool, can_notify: bool) -> str | None:
    w = waiting(request_id)
    if w is None or _waiting.pop(request_id, None) is None:
        return None
    code, p = secrets.token_urlsafe(32), w.params
    _put(_grants, digest(code), Grant(
        AuthorizationCode(code=code, scopes=[SCOPE], expires_at=time.time() + CODE_SECONDS, client_id=w.client_id,
                          code_challenge=p.code_challenge, redirect_uri=p.redirect_uri,
                          redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly, resource=mcp_url()),
        w, store_id, user_id, can_publish, can_notify))
    return construct_redirect_uri(str(p.redirect_uri), code=code, state=p.state)


def deny(request_id: str) -> str | None:
    w = waiting(request_id)
    if w is None or _waiting.pop(request_id, None) is None:
        return None
    return construct_redirect_uri(str(w.params.redirect_uri), error="access_denied", state=w.params.state)


# ---------------------------------------------------------------- connections
def disconnect(db: Session, *where) -> None:
    ids = list(db.scalars(select(AgentAccess.id).where(AgentAccess.revoked_at.is_(None), *where)))
    db.execute(update(AgentAccess).where(AgentAccess.id.in_(ids)).values(revoked_at=now()))
    db.execute(delete(AgentToken).where(AgentToken.access_id.in_(ids)))


def usable(db: Session, access_id: int) -> AgentAccess | None:
    """Checked on every call, so pausing a client or removing a login also stops its agents."""
    a = db.get(AgentAccess, access_id)
    if a is None or a.revoked_at:
        return None
    user, store = db.get(User, a.user_id), db.get(Store, a.store_id)
    if user is None or store.status != "active":
        return None
    return a if (is_admin_email(user.email) if user.is_admin else user.store_id == a.store_id) else None


def _issue(db: Session, access_id: int) -> OAuthToken:
    pair = {"access": (secrets.token_urlsafe(32), ACCESS), "refresh": (secrets.token_urlsafe(32), REFRESH)}
    db.execute(delete(AgentToken).where(AgentToken.expires_at < now()))
    for kind, (token, lasts) in pair.items():
        db.add(AgentToken(token_hash=digest(token), access_id=access_id, kind=kind, expires_at=now() + lasts))
    return OAuthToken(access_token=pair["access"][0], refresh_token=pair["refresh"][0], scope=SCOPE,
                      expires_in=int(ACCESS.total_seconds()))


def _find(db: Session, token: str, kind: str) -> tuple[AgentToken, AgentAccess] | None:
    t = db.get(AgentToken, digest(token))
    if t is None or t.kind != kind or t.expires_at < now():
        return None
    a = usable(db, t.access_id)
    return (t, a) if a else None


def _register(info: OAuthClientInformationFull) -> None:
    if not info.redirect_uris or not all(_allowed(u) for u in info.redirect_uris):
        raise RegistrationError("invalid_redirect_uri", "Use https, or http on this computer")
    info.scope = f"{SCOPE} {OFFLINE}"
    with session_scope() as db:
        used = select(AgentAccess.client_id)
        db.execute(delete(AgentClient).where(AgentClient.created_at < now() - timedelta(days=1),
                                             AgentClient.id.not_in(used)))
        db.add(AgentClient(id=info.client_id, info=encrypt(info.model_dump_json(exclude_none=True))))


def _client(client_id: str) -> Client | None:
    with session_scope() as db:
        c = db.get(AgentClient, client_id) if len(client_id) <= 64 and "\x00" not in client_id else None
        return Client.model_validate_json(decrypt(c.info)) if c else None


def _redeem(code: AuthorizationCode) -> OAuthToken:
    g = _grants.pop(digest(code.code), None)  # works once
    if g is None:
        raise TokenError("invalid_grant", "authorization code does not exist")
    with session_scope() as db:
        disconnect(db, AgentAccess.client_id == g.asked.client_id, AgentAccess.store_id == g.store_id,
                   AgentAccess.user_id == g.user_id)
        a = AgentAccess(store_id=g.store_id, user_id=g.user_id, client_id=g.asked.client_id, name=g.asked.name,
                        host=g.asked.host[:200], can_publish=g.can_publish, can_notify=g.can_notify)
        db.add(a)
        db.flush()
        if usable(db, a.id) is None:
            raise TokenError("invalid_grant", "this account cannot connect agents")
        return _issue(db, a.id)


def _load_refresh(client_id: str, token: str) -> RefreshToken | None:
    with session_scope() as db:
        found = _find(db, token, "refresh")
        if found is None or found[1].client_id != client_id:
            return None
        return RefreshToken(token=token, client_id=client_id, scopes=[SCOPE], resource=mcp_url(),
                            expires_at=int(found[0].expires_at.timestamp()), subject=str(found[1].id))


def _refresh(token: str) -> OAuthToken:
    with session_scope() as db:
        found = _find(db, token, "refresh")
        if found is None:
            raise TokenError("invalid_grant", "refresh token does not exist")
        # A short overlap, so an answer lost on the way does not end the connection.
        found[0].expires_at = min(found[0].expires_at, now() + GRACE)
        return _issue(db, found[1].id)


def _verify(token: str) -> AccessToken | None:
    with session_scope() as db:
        found = _find(db, token, "access")
        if found is None:
            return None
        t, a = found
        if a.last_used_at is None or a.last_used_at < now() - timedelta(minutes=1):
            a.last_used_at = now()
        return AccessToken(token=token, client_id=a.client_id, scopes=[SCOPE], subject=str(a.id), resource=mcp_url(),
                           expires_at=int(t.expires_at.timestamp()))


def _revoke(token: str) -> None:
    with session_scope() as db:
        if t := db.get(AgentToken, digest(token)):
            disconnect(db, AgentAccess.id == t.access_id)


in_thread = anyio.to_thread.run_sync


class Provider:
    """What the MCP library calls. It checks codes, redirect addresses and PKCE itself."""

    async def get_client(self, client_id: str) -> Client | None:
        return await in_thread(_client, client_id)

    async def register_client(self, info: OAuthClientInformationFull) -> None:
        await in_thread(_register, info)

    async def authorize(self, client: Client, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") != mcp_url():
            raise AuthorizeError("invalid_target", "Unknown resource")
        request_id = secrets.token_urlsafe(24)
        name = " ".join((client.client_name or "").split())[:80] or "An app"
        _put(_waiting, request_id, Waiting(client.client_id, name, params, time.time() + REQUEST_SECONDS))
        return f"{get_settings().app_base_url.rstrip('/')}/#/connect/{request_id}"

    async def load_authorization_code(self, client: Client, code: str) -> AuthorizationCode | None:
        g = _grants.get(digest(code))
        return g.code if g and g.asked.client_id == client.client_id else None

    async def exchange_authorization_code(self, client: Client, code: AuthorizationCode) -> OAuthToken:
        return await in_thread(_redeem, code)

    async def load_refresh_token(self, client: Client, token: str) -> RefreshToken | None:
        return await in_thread(_load_refresh, client.client_id, token)

    async def exchange_refresh_token(self, client: Client, token: RefreshToken, scopes: list[str]) -> OAuthToken:
        return await in_thread(_refresh, token.token)

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await in_thread(_verify, token)

    async def verify_token(self, token: str) -> AccessToken | None:
        return await in_thread(_verify, token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await in_thread(_revoke, token.token)
