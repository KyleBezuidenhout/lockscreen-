"""Google Wallet save/delete callbacks.

Mounted on the PUBLIC app: Google calls {PUBLIC_BASE_URL}/google/v1/callback/{token}, which is the
URL we put in `callbackOptions.url` on the loyalty class. The token is derived from APP_SECRET_KEY,
so an unknown token is simply 404 - the path is the primary authentication.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import GoogleCallbackNonce, WalletPass
from ..security import check_google_callback_token
from ..services import crm, events
from ..services.google_callback import CallbackError, CallbackMessage, parse

router = APIRouter(prefix="/google/v1", tags=["google-callbacks"])


def _apply(db: Session, raw: bytes, user_agent: str) -> int:
    s = get_settings()
    try:
        msg: CallbackMessage = parse(raw, s)
    except CallbackError as exc:
        events.record(db, platform="google", action="callback", outcome="failed",
                      detail=f"Unusable callback body: {exc}")
        db.commit()
        return 400

    if not msg.verified and s.google_callback_require_signature:
        events.record(db, platform="google", action="callback", outcome="failed",
                      data={"object_id": msg.object_id, "event_type": msg.event_type},
                      detail=f"Rejected unverified callback ({msg.reason}); "
                             "GOOGLE_CALLBACK_REQUIRE_SIGNATURE is on")
        db.commit()
        return 401

    if msg.expired:
        events.record(db, platform="google", action="callback", outcome="failed",
                      data={"object_id": msg.object_id, "event_type": msg.event_type},
                      detail="Callback is past its expTimeMillis and was not applied")
        db.commit()
        return 200  # do not make Google retry a message that can never become valid

    # Google delivers best-effort and may repeat a callback, so it tells us to dedupe on nonce.
    # The nonce row goes in the SAME transaction as the state change: if that fails, the nonce is
    # rolled back with it and Google's retry is handled afresh rather than silently swallowed.
    if msg.nonce:
        db.add(GoogleCallbackNonce(nonce=msg.nonce))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            events.record(db, platform="google", action="callback", outcome="info",
                          data={"object_id": msg.object_id, "event_type": msg.event_type},
                          detail=f"Duplicate callback ignored (nonce {msg.nonce[:12]} already seen)")
            db.commit()
            return 200

    p = db.execute(select(WalletPass).where(WalletPass.platform == "google",
                                            WalletPass.identifier == msg.object_id)).scalar_one_or_none()
    trust = "verified" if msg.verified else f"UNVERIFIED ({msg.reason})"
    if p is None:
        events.record(db, platform="google", action="callback", outcome="info",
                      data={"object_id": msg.object_id, "event_type": msg.event_type},
                      detail=f"Callback '{msg.event_type}' for an object we do not have "
                             f"({msg.object_id}); {trust}")
        db.commit()
        return 200

    now = datetime.now(timezone.utc)
    if msg.event_type == "del":
        p.google_has_users = False
        p.google_removed_at = now
        events.record(db, platform="google", action="object_removed", outcome="info", member_id=p.member_id,
                      data={"object_id": msg.object_id, "user_agent": user_agent[:100]},
                      detail=f"Holder deleted the pass from Google Wallet; notifications stop here ({trust})")
    else:
        p.google_has_users = True
        p.google_removed_at = None
        events.record(db, platform="google", action="object_saved", outcome="confirmed", member_id=p.member_id,
                      data={"object_id": msg.object_id, "user_agent": user_agent[:100]},
                      detail=f"Holder saved the pass to Google Wallet ({trust})")
    crm.changed(db, p.member_id)
    db.commit()
    return 200


@router.post("/callback/{token}")
async def google_callback(token: str, request: Request, db: Session = Depends(get_db)):
    if not get_settings().google_callbacks_enabled or not check_google_callback_token(token):
        return Response(status_code=404)
    raw = await request.body()
    user_agent = request.headers.get("user-agent", "")
    status = await run_in_threadpool(_apply, db, raw, user_agent)
    return Response(status_code=status)
