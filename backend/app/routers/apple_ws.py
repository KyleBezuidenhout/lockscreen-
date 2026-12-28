"""Apple Wallet web service (PassKit Web Service Reference, v1). Mounted at {webServiceURL}/v1/..."""
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime

from fastapi import APIRouter, Body, Depends, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AppleDevice, AppleRegistration, Member, WalletPass
from ..security import check_apple_auth, device_library_hash, encrypt
from ..services import crm, events
from ..services.apple_pass import build_pkpass
from ..services.pass_view import build_pass_view

router = APIRouter(prefix="/apple/v1", tags=["apple-web-service"])


def _tag(dt: datetime) -> int:
    return int(dt.timestamp())


def _apple_pass(db: Session, pass_type_id: str, serial: str) -> WalletPass | None:
    if pass_type_id != get_settings().apple_pass_type_id:
        return None
    return db.execute(select(WalletPass).where(WalletPass.platform == "apple",
                                               WalletPass.identifier == serial)).scalar_one_or_none()


@router.post("/devices/{device_library_id}/registrations/{pass_type_id}/{serial}")
def register_device(device_library_id: str, pass_type_id: str, serial: str, payload: dict = Body(default={}),
                    authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    p = _apple_pass(db, pass_type_id, serial)
    if p is None or not check_apple_auth(serial, authorization):
        return Response(status_code=401)
    push_token = (payload or {}).get("pushToken")
    if not push_token or not isinstance(push_token, str):
        return Response(status_code=400)
    dhash = device_library_hash(device_library_id)
    device = db.execute(select(AppleDevice).where(AppleDevice.device_library_hash == dhash)).scalar_one_or_none()
    if device is None:
        device = AppleDevice(device_library_hash=dhash, push_token_enc=encrypt(push_token))
        db.add(device)
        db.flush()
    else:
        device.push_token_enc = encrypt(push_token)
        device.updated_at = datetime.now(timezone.utc)
    reg = db.execute(select(AppleRegistration).where(AppleRegistration.device_id == device.id,
                                                     AppleRegistration.pass_id == p.id)).scalar_one_or_none()
    status = 200
    if reg is None:
        db.add(AppleRegistration(device_id=device.id, pass_id=p.id))
        status = 201
        events.record(db, platform="apple", action="device_registered", outcome="confirmed", member_id=p.member_id,
                      data={"device_id": device.id},
                      detail=f"Device #{device.id} registered for updates (pass is installed in Apple Wallet)")
    crm.changed(db, p.member_id)
    db.commit()
    return Response(status_code=status)


@router.get("/devices/{device_library_id}/registrations/{pass_type_id}")
def updated_serials(device_library_id: str, pass_type_id: str, passesUpdatedSince: str | None = None,
                    db: Session = Depends(get_db)):
    if pass_type_id != get_settings().apple_pass_type_id:
        return Response(status_code=404)
    device = db.execute(select(AppleDevice).where(
        AppleDevice.device_library_hash == device_library_hash(device_library_id))).scalar_one_or_none()
    if device is None:
        return Response(status_code=404)
    since = int(passesUpdatedSince) if passesUpdatedSince and passesUpdatedSince.isdigit() else None
    passes = db.execute(select(WalletPass).join(AppleRegistration, AppleRegistration.pass_id == WalletPass.id)
                        .where(AppleRegistration.device_id == device.id)).scalars().all()
    changed = [p for p in passes if since is None or _tag(p.content_updated_at) > since]
    if not changed:
        return Response(status_code=204)
    return {"serialNumbers": [p.identifier for p in changed],
            "lastUpdated": str(max(_tag(p.content_updated_at) for p in changed))}


@router.delete("/devices/{device_library_id}/registrations/{pass_type_id}/{serial}")
def unregister_device(device_library_id: str, pass_type_id: str, serial: str,
                      authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    p = _apple_pass(db, pass_type_id, serial)
    if p is None or not check_apple_auth(serial, authorization):
        return Response(status_code=401)
    device = db.execute(select(AppleDevice).where(
        AppleDevice.device_library_hash == device_library_hash(device_library_id))).scalar_one_or_none()
    if device is not None:
        reg = db.execute(select(AppleRegistration).where(AppleRegistration.device_id == device.id,
                                                         AppleRegistration.pass_id == p.id)).scalar_one_or_none()
        if reg is not None:
            db.delete(reg)
            db.flush()
            events.record(db, platform="apple", action="device_unregistered", outcome="info", member_id=p.member_id,
                          data={"device_id": device.id}, detail=f"Device #{device.id} removed the pass")
        if not db.execute(select(AppleRegistration).where(AppleRegistration.device_id == device.id)).first():
            db.delete(device)
        crm.changed(db, p.member_id)
        db.commit()
    return Response(status_code=200)


@router.get("/passes/{pass_type_id}/{serial}")
def latest_pass(pass_type_id: str, serial: str, request: Request, authorization: str | None = Header(default=None),
                db: Session = Depends(get_db)):
    p = _apple_pass(db, pass_type_id, serial)
    if p is None or not check_apple_auth(serial, authorization):
        return Response(status_code=401)
    modified = p.content_updated_at.replace(microsecond=0)
    ims = request.headers.get("if-modified-since")
    if ims:
        try:
            if modified <= parsedate_to_datetime(ims):
                return Response(status_code=304)
        except (TypeError, ValueError):
            pass
    view = build_pass_view(db, p.member_id)
    data = build_pkpass(view)
    p.confirmed_balance = view.balance
    p.confirmed_at = datetime.now(timezone.utc)
    events.record(db, platform="apple", action="device_fetched_pass", outcome="confirmed", member_id=p.member_id,
                  detail=f"A registered device downloaded the updated pass (balance={view.balance}, tier={view.tier})")
    db.commit()
    return Response(content=data, media_type="application/vnd.apple.pkpass",
                    headers={"Last-Modified": format_datetime(modified, usegmt=True)})


@router.post("/log")
def device_log(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    logs = [str(x)[:1000] for x in (payload or {}).get("logs", [])][:50]
    if logs:
        events.record(db, platform="apple", action="device_log", outcome="info", detail="\n".join(logs))
        db.commit()
    return Response(status_code=200)
