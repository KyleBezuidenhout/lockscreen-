"""Platform sync: issue/update Google objects and signal Apple devices, recording what each
platform actually confirmed. Used by the push action and by the install endpoints."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AppleDevice, AppleRegistration, Member, PassTemplate, Store, WalletPass
from ..security import decrypt, google_callback_token
from ..tenancy import get_template
from . import events
from .google_wallet import GoogleResult, GoogleWalletClient
from .pass_view import PassView, build_pass_view

# Factories are module-level so tests can swap in fakes.
_google_client: GoogleWalletClient | None = None
_apns_client = None


def google_client() -> GoogleWalletClient:
    global _google_client
    if _google_client is None:
        _google_client = GoogleWalletClient()
    return _google_client


def apns_client():
    global _apns_client
    if _apns_client is None:
        from .apns import ApnsClient
        _apns_client = ApnsClient()
    return _apns_client


def reset_clients() -> None:
    global _google_client, _apns_client
    _google_client = None
    if _apns_client is not None and hasattr(_apns_client, "close"):
        _apns_client.close()
    _apns_client = None


def ensure_pass(db: Session, member: Member, platform: str) -> WalletPass:
    p = db.execute(select(WalletPass).where(WalletPass.member_id == member.id,
                                            WalletPass.platform == platform)).scalar_one_or_none()
    if p is None:
        s = get_settings()
        ident = member.serial_number if platform == "apple" else f"{s.google_issuer_id}.{member.serial_number}"
        p = WalletPass(member_id=member.id, platform=platform, identifier=ident)
        db.add(p)
        db.flush()
    return p


def get_pass(db: Session, member_id: int, platform: str) -> WalletPass | None:
    return db.execute(select(WalletPass).where(WalletPass.member_id == member_id,
                                               WalletPass.platform == platform)).scalar_one_or_none()


def saved_member_ids(db: Session, store_id: int) -> set[int]:
    """Customers Google or Apple has told us hold the pass right now."""
    q = select(WalletPass.member_id).join(Member, Member.id == WalletPass.member_id).where(Member.store_id == store_id)
    google = q.where(WalletPass.google_has_users.is_(True), WalletPass.google_removed_at.is_(None))
    apple = q.where(select(AppleRegistration.id).where(AppleRegistration.pass_id == WalletPass.id).exists())
    return set(db.scalars(google)) | set(db.scalars(apple))


def bump_apple_content(p: WalletPass) -> None:
    """Whole-second, strictly increasing timestamps: they double as the passesUpdatedSince tag and
    the HTTP Last-Modified value, which only has second precision."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    prev = p.content_updated_at.replace(microsecond=0) if p.content_updated_at else None
    p.content_updated_at = max(now, prev + timedelta(seconds=1)) if prev else now


def google_callback_url() -> str | None:
    """What we put in callbackOptions.url on the class. Needs the public HTTPS tunnel; the token
    makes the path unguessable so only Google, which we handed it to, can reach it."""
    s = get_settings()
    if not s.google_callbacks_enabled:
        return None
    base = s.public_https_base
    return f"{base}/google/v1/callback/{google_callback_token()}" if base else None


def google_logo_url(t: PassTemplate) -> str:
    """Google fetches this itself. Each client has its own address, keyed by its class."""
    s = get_settings()
    own = t.google_class_suffix in (None, s.google_class_suffix)
    if own and s.google_program_logo_url:
        return s.google_program_logo_url
    base = s.public_base_url.rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError("Google needs a public HTTPS logo URL: set PUBLIC_BASE_URL (tunnel) or "
                           "GOOGLE_PROGRAM_LOGO_URL")
    path = "google-logo.png" if own else f"{t.google_class_suffix}/logo.png"
    return f"{base}/brand/{path}?v={t.version}"


def google_hero_url(t: PassTemplate) -> str | None:
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/brand/{t.google_class_suffix}/banner.png?v={t.version}" if t.hero_asset else None


def class_view(db: Session, t: PassTemplate) -> PassView:
    """The class half of a pass, for publishing before a client has any customers."""
    return PassView(serial_number="", brand_name=t.brand_name, program_name=t.program_name,
                    description=t.description, background_color=t.background_color,
                    foreground_color=t.foreground_color, label_color=t.label_color, balance=0,
                    balance_label=t.balance_label, tier="", tier_label=t.tier_label,
                    member_name="-" if t.show_member_name else None,
                    member_since="-" if t.show_member_since else None, barcode_value="", message=None,
                    template_version=t.version, hero_asset=t.hero_asset, show_balance=t.show_balance,
                    show_tier=t.show_tier, custom_fields=list(t.custom_fields or []),
                    google_class_suffix=t.google_class_suffix, website=db.get(Store, t.store_id).website)


def sync_class(db: Session, t: PassTemplate, *, member_id: int | None = None, job_id: int | None = None) -> str:
    """Create or update this client's Google class from what is published. Safe to retry.
    Returns "" on success, else the reason."""
    callback_url = google_callback_url()
    version, client = t.version, google_client()
    try:
        logo = google_logo_url(t)
    except RuntimeError as exc:
        t.google_error = str(exc)
        events.record(db, platform="google", action="upsert_class", outcome="failed", member_id=member_id,
                      job_id=job_id, store_id=t.store_id, detail=str(exc))
        db.commit()
        return str(exc)
    res = client.upsert_class(class_view(db, t), logo, callback_url, google_hero_url(t))
    _record_google(db, res, member_id, job_id,
                   f"class {client.class_id_for(t.google_class_suffix)} v{version} "
                   f"(save/delete callbacks {'on' if callback_url else 'OFF - no HTTPS PUBLIC_BASE_URL'})",
                   store_id=t.store_id)
    if res.ok:
        t.google_class_synced_version, t.google_callback_synced_url = version, callback_url
    t.google_error = None if res.ok else (res.error or f"HTTP {res.status}")
    db.commit()
    return t.google_error or ""


def _record_google(db: Session, res: GoogleResult, member_id: int | None, job_id: int | None, what: str,
                   store_id: int | None = None) -> None:
    if res.ok:
        events.record(db, platform="google", action=res.action, outcome="confirmed", member_id=member_id,
                      job_id=job_id, store_id=store_id, detail=f"Google API {res.status}: {what}")
    else:
        kind = "quota exceeded" if res.quota_exceeded else "API error"
        events.record(db, platform="google", action=res.action, outcome="failed", member_id=member_id, job_id=job_id,
                      store_id=store_id, detail=f"Google {kind} (HTTP {res.status}): {res.error}. Nothing was delivered.")


def google_sync(db: Session, member_id: int, *, job_id: int | None = None, message: str | None = None,
                allow_notify: bool = True) -> dict:
    """Upsert class (if template changed) and object from committed ledger state; notify on relevant change.
    Returns {"updated": bool, "notified": bool, "has_users": bool|None}."""
    out = {"updated": False, "notified": False, "has_users": None}
    s = get_settings()
    if not s.google_configured:
        events.record(db, platform="google", action="sync", outcome="skipped", member_id=member_id, job_id=job_id,
                      detail="Google Wallet not configured (GOOGLE_ISSUER_ID / GOOGLE_SERVICE_ACCOUNT_FILE)")
        db.commit()
        return out
    member = db.get(Member, member_id)
    template = get_template(db, member.store_id)
    blocked = ("client is suspended" if db.get(Store, member.store_id).status != "active" else
               "" if template.published_at else "pass design has not been published yet")
    if blocked:
        events.record(db, platform="google", action="sync", outcome="skipped", member_id=member_id, job_id=job_id,
                      detail=f"Nothing sent: {blocked}")
        db.commit()
        return out
    p = ensure_pass(db, member, "google")
    view = build_pass_view(db, member_id, template)
    db.commit()  # release any row locks before network calls
    client = google_client()

    if (template.google_class_synced_version != template.version
            or template.google_callback_synced_url != google_callback_url()):
        if sync_class(db, template, member_id=member_id, job_id=job_id):
            return out

    res = client.upsert_object(view)
    _record_google(db, res, member_id, job_id, f"object balance={view.balance} tier={view.tier}")
    if not res.ok:
        db.commit()
        return out
    out["updated"] = True
    previous = p.confirmed_balance
    p.confirmed_balance = view.balance
    p.confirmed_at = datetime.now(timezone.utc)
    if "hasUsers" in res.data:
        p.google_has_users = bool(res.data["hasUsers"])
    out["has_users"] = p.google_has_users
    db.commit()

    balance_changed = previous is not None and previous != view.balance
    if allow_notify and member.updates_suppressed:
        events.record(db, platform="google", action="add_message", outcome="skipped", member_id=member_id,
                      job_id=job_id,
                      detail="Holder stopped notifications for this pass; object updated silently")
        db.commit()
        allow_notify = False
    if allow_notify and (message or balance_changed):
        body = message or f"Your balance is now {view.balance} {view.balance_label.lower()}."
        nres = client.add_message(view.serial_number, view.program_name, body, notify=True)
        if nres.ok:
            out["notified"] = True
            _record_google(db, nres, member_id, job_id, "TEXT_AND_NOTIFY accepted (Google decides final display)")
        else:
            _record_google(db, nres, member_id, job_id, "")
            if nres.quota_exceeded:
                # Pass content is already updated; keep the message on the pass without a notification.
                fallback = client.add_message(view.serial_number, view.program_name, body, notify=False)
                _record_google(db, fallback, member_id, job_id, "message added as TEXT (no notification)")
        db.commit()
    return out


def google_save_link(db: Session, member_id: int) -> tuple[str | None, str]:
    """Make sure the object exists at Google, then return a save link. (None, reason) on failure."""
    r = google_sync(db, member_id, allow_notify=False)
    if not r["updated"]:
        return None, "Google object could not be created/updated; see delivery events"
    member = db.get(Member, member_id)
    return google_client().save_url(member.serial_number), ""


def refresh_google_install_state(db: Session, member_id: int) -> bool | None:
    if not get_settings().google_configured:
        return None
    member = db.get(Member, member_id)
    p = get_pass(db, member_id, "google")
    if p is None:
        return None
    res = google_client().get_object(member.serial_number)
    if res.ok:
        p.google_has_users = bool(res.data.get("hasUsers"))
        db.commit()
    return p.google_has_users


def apple_signal(db: Session, member_id: int, *, job_id: int | None = None) -> dict:
    """Mark the Apple pass as changed and send an empty APNs push to every registered device."""
    out = {"devices": 0, "accepted": 0, "failed": 0}
    s = get_settings()
    p = get_pass(db, member_id, "apple")
    if p is None:
        events.record(db, platform="apple", action="signal", outcome="skipped", member_id=member_id, job_id=job_id,
                      detail="No Apple pass issued to this member yet")
        db.commit()
        return out
    bump_apple_content(p)
    db.commit()  # commit BEFORE pushing so the device's follow-up fetch sees the new content
    member = db.get(Member, member_id)
    if member is not None and member.updates_suppressed:
        # Content is already marked changed, so the pass is correct next time they open it or the
        # device polls. What we skip is the interruption.
        events.record(db, platform="apple", action="apns_push", outcome="skipped", member_id=member_id,
                      job_id=job_id, detail="Holder stopped notifications for this pass; no APNs push sent")
        db.commit()
        return out
    regs = db.execute(select(AppleRegistration).where(AppleRegistration.pass_id == p.id)).scalars().all()
    out["devices"] = len(regs)
    if not regs:
        events.record(db, platform="apple", action="signal", outcome="skipped", member_id=member_id, job_id=job_id,
                      detail="Pass content marked updated, but no device has registered for updates yet")
        db.commit()
        return out
    if not s.apple_configured:
        events.record(db, platform="apple", action="apns_push", outcome="skipped", member_id=member_id,
                      job_id=job_id, detail="Apple signing/APNs not configured")
        db.commit()
        return out
    try:
        client = apns_client()
    except Exception as exc:  # noqa: BLE001
        events.record(db, platform="apple", action="apns_push", outcome="failed", member_id=member_id, job_id=job_id,
                      detail=f"Could not create APNs client: {exc}")
        db.commit()
        out["failed"] = len(regs)
        return out
    for reg in regs:
        device: AppleDevice = reg.device
        res = client.send_pass_update(decrypt(device.push_token_enc))
        if res.ok:
            out["accepted"] += 1
            events.record(db, platform="apple", action="apns_push", outcome="confirmed", member_id=member_id,
                          job_id=job_id, data={"device_id": device.id, "apns_id": res.apns_id},
                          detail=f"APNs accepted push for device #{device.id} (apns-id {res.apns_id}). "
                                 "On-device update is confirmed when the device fetches the pass.")
        else:
            out["failed"] += 1
            events.record(db, platform="apple", action="apns_push", outcome="failed", member_id=member_id,
                          job_id=job_id, data={"device_id": device.id},
                          detail=f"APNs rejected push for device #{device.id}: HTTP {res.status} {res.reason}")
            if res.token_dead:
                db.delete(reg)
                events.record(db, platform="apple", action="unregister", outcome="info", member_id=member_id,
                              job_id=job_id, detail=f"Removed dead push token registration for device #{device.id}")
        db.commit()
    return out
