"""Platform sync: issue/update Google objects and signal Apple devices, recording what each
platform actually confirmed. Used by the push action and by the install endpoints."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AppleDevice, AppleRegistration, Member, PassTemplate, Store, WalletPass
from ..security import decrypt, google_callback_token
from ..tenancy import get_template
from . import events, images, walletwallet
from .design import Design, sample_points
from .updates import MAX_MESSAGES, notified_today, store_cap
from .google_wallet import GoogleResult, GoogleWalletClient, missing_from
from .pass_view import PassView, build_pass_view, facts_for, live_design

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
    walletwallet.reset()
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


def saved_member_ids(db: Session, store_id: int, member_id: int | None = None) -> set[int]:
    """Customers Google or Apple has told us hold the pass right now."""
    q = select(WalletPass.member_id).join(Member, Member.id == WalletPass.member_id).where(
        Member.store_id == store_id, (WalletPass.platform == walletwallet.PLATFORM) == walletwallet.on())
    if member_id is not None:
        q = q.where(Member.id == member_id)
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


def google_logo_url(t: PassTemplate, design: Design) -> str:
    """Google fetches this itself, so it must be public."""
    s = get_settings()
    if t.google_class_suffix in (None, s.google_class_suffix) and s.google_program_logo_url:
        return s.google_program_logo_url
    if s.public_https_base is None:
        raise RuntimeError("Google needs a public HTTPS logo URL: set PUBLIC_BASE_URL (tunnel) or "
                           "GOOGLE_PROGRAM_LOGO_URL")
    return images.logo_url(design)


def design_view(db: Session, t: PassTemplate, d: Design, *, serial: str = "", suffix: str | None = None,
                facts: dict | None = None, points: int = 0) -> PassView:
    """A pass from a design alone: the class half of a published one, or a designer's test pass."""
    return PassView(serial_number=serial, brand_name=d.brand_name, program_name=d.program_name,
                    description=d.description, background_color=d.background_color,
                    foreground_color=d.foreground_color, label_color=d.label_color, balance=points,
                    balance_label=d.balance_label, tier="", tier_label=d.tier_label, member_name=None,
                    member_since=None, barcode_value=f"TEST-{serial}", message=None, template_version=t.version,
                    google_class_suffix=suffix or t.google_class_suffix, website=db.get(Store, t.store_id).website,
                    layout=d.layout, facts=facts or {})


def sync_class(db: Session, t: PassTemplate, *, member_id: int | None = None, job_id: int | None = None) -> str:
    """Create or update this client's Google class from what is published. Safe to retry.
    Returns "" on success, else the reason."""
    if walletwallet.on():  # each pass carries its own design, so there is only the connection to check
        t.google_error = walletwallet.reachable() or None
        if t.google_error is None:
            t.google_class_synced_version = t.version
        db.commit()
        return t.google_error or ""
    callback_url = google_callback_url()
    version, client = t.version, google_client()
    try:
        design = live_design(t)
        logo = google_logo_url(t, design)
    except RuntimeError as exc:
        t.google_error = str(exc)
        events.record(db, platform="google", action="upsert_class", outcome="failed", member_id=member_id,
                      job_id=job_id, store_id=t.store_id, detail=str(exc))
        db.commit()
        return str(exc)
    res = client.upsert_class(design_view(db, t, design), logo, callback_url)
    _record_google(db, res, member_id, job_id,
                   f"class {client.class_id_for(t.google_class_suffix)} v{version} "
                   f"(save/delete callbacks {'on' if callback_url else 'OFF - no HTTPS PUBLIC_BASE_URL'})",
                   store_id=t.store_id)
    if res.ok:
        t.google_class_synced_version, t.google_callback_synced_url = version, callback_url
    t.google_error = None if res.ok else (res.error or f"HTTP {res.status}")
    db.commit()
    return t.google_error or ""


def google_holds(db: Session, t: PassTemplate) -> dict:
    """Read the published design back from Google and compare, instead of trusting the 200."""
    design, client = live_design(t), google_client()
    got = client.get_class(t.google_class_suffix)
    if not got.ok:
        return {"confirmed": False, "detail": got.error or f"HTTP {got.status}"}
    if str(got.data.get("reviewStatus", "")).upper() == "REJECTED":
        return {"confirmed": False, "detail": "Google rejected this design"}
    sent = client.class_payload(design_view(db, t, design), google_logo_url(t, design))
    sent.pop("reviewStatus")  # Google moves this on by itself
    wrong = missing_from(sent, got.data)
    return {"confirmed": not wrong, "detail": f"Different on Google: {', '.join(wrong[:3])}" if wrong else ""}


def send_test_pass(db: Session, t: PassTemplate, d: Design, user_id: int, name: str) -> str:
    """Put a design on the designer's own phone without touching customers. It has its own Google
    class, because everyone holding a pass sees changes to the class it belongs to."""
    serial = test_serial(t, user_id)
    lifetime = sample_points(d.tier_thresholds)
    view = design_view(db, t, d, serial=serial, suffix=f"{t.google_class_suffix}-test", points=lifetime,
                       facts=facts_for(serial[-8:], name, lifetime, lifetime, d.tier_thresholds,
                                       datetime.now(timezone.utc).year))
    if walletwallet.on():
        return walletwallet.send_test(db, serial, view, d)
    client = google_client()
    try:
        steps = (lambda: client.upsert_class(view, google_logo_url(t, d)), lambda: client.upsert_object(view))
        for step in steps:
            res = step()
            _record_google(db, res, None, None, "test pass", store_id=t.store_id)
            if not res.ok:
                return res.error or f"HTTP {res.status}"
    except RuntimeError as exc:
        return str(exc)
    return ""


def test_serial(t: PassTemplate, user_id: int) -> str:
    return f"{t.google_class_suffix}-test-{user_id}"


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
                allow_notify: bool = True, title: str | None = None) -> dict:
    """Upsert class (if template changed) and object from committed ledger state; notify on relevant change.
    Returns {"updated", "notified", "has_users", "why"}, where why says what stopped a notification."""
    out = {"updated": False, "notified": False, "has_users": None, "why": ""}
    s = get_settings()
    if walletwallet.on():
        return walletwallet.sync(db, member_id, job_id=job_id, message=message, title=title, allow_notify=allow_notify)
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
    p.design_version = view.template_version
    p.confirmed_at = datetime.now(timezone.utc)
    if "hasUsers" in res.data:
        p.google_has_users = bool(res.data["hasUsers"])
    out["has_users"] = p.google_has_users
    from . import crm
    crm.changed(db, member_id)
    db.commit()

    balance_changed = previous is not None and previous != view.balance
    # Never ask Google for a notification it would refuse, or spend one on a pass nobody has yet.
    out["why"] = ("quiet" if not allow_notify else "off" if member.updates_suppressed else
                  "not_saved" if p.google_has_users is False else
                  "limit" if notified_today(db, [member_id])[member_id] >= store_cap(db, member.store_id) else "")
    if out["why"] == "off":
        events.record(db, platform="google", action="add_message", outcome="skipped", member_id=member_id,
                      job_id=job_id, detail="Holder stopped notifications for this pass; object updated silently")
        db.commit()
    if not message and (out["why"] or not balance_changed):
        return out
    header = title or view.program_name
    body = message or f"Your balance is now {view.balance} {view.balance_label.lower()}."
    held = res.data.get("messages") or []
    if len(held) >= MAX_MESSAGES:  # a full pass would refuse the new one
        trim = client.keep_messages(view.serial_number, held[1 - MAX_MESSAGES:])
        if not trim.ok:
            _record_google(db, trim, member_id, job_id, "")
    if not out["why"]:
        nres = client.add_message(view.serial_number, header, body, notify=True)
        out["notified"] = nres.ok
        _record_google(db, nres, member_id, job_id, "TEXT_AND_NOTIFY accepted (Google decides final display)")
        if not nres.ok:
            out["why"] = "limit" if nres.quota_exceeded else "failed"
    if out["why"] and out["why"] != "failed":
        # The message still belongs on the pass, just without a notification.
        quiet = client.add_message(view.serial_number, header, body, notify=False)
        _record_google(db, quiet, member_id, job_id, "message added as TEXT (no notification)")
        if not quiet.ok:
            out["why"] = "failed"
    db.commit()
    return out


def google_save_link(db: Session, member_id: int) -> tuple[str | None, str]:
    """Make sure the object exists at Google, then return a save link. (None, reason) on failure."""
    if walletwallet.on():
        w = walletwallet.sync(db, member_id, allow_notify=False, create=True)
        return (w["save_url"], "") if w["updated"] and w["save_url"] else (None, w["error"] or "No link came back")
    r = google_sync(db, member_id, allow_notify=False)
    if not r["updated"]:
        return None, "Google object could not be created/updated; see delivery events"
    member = db.get(Member, member_id)
    return google_client().save_url(member.serial_number), ""


def refresh_google_install_state(db: Session, member_id: int) -> bool | None:
    if walletwallet.on():
        return walletwallet.refresh(db, member_id)
    if not get_settings().google_configured:
        return None
    member = db.get(Member, member_id)
    p = get_pass(db, member_id, "google")
    if p is None:
        return None
    res = google_client().get_object(member.serial_number)
    if res.ok:
        p.google_has_users = bool(res.data.get("hasUsers"))
        from . import crm
        crm.changed(db, member_id)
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
                from . import crm
                crm.changed(db, member_id)
                events.record(db, platform="apple", action="unregister", outcome="info", member_id=member_id,
                              job_id=job_id, detail=f"Removed dead push token registration for device #{device.id}")
        db.commit()
    return out
