"""One hosted service (WalletWallet) that signs, stores and updates every pass for both phones.

It replaces our own Google and Apple connections when WALLETWALLET_API_KEY is set. Customers, designs,
history and links stay here; only the finished pass goes out. Clients never see this name: whatever is
written to delivery events or errors says "wallet service".

Delivery honesty: a 200 only means the change was accepted, so every write is read back and compared.
Whether a phone showed a notification is never known, and never claimed.
"""
import base64
import hashlib
import hmac
import time
from dataclasses import dataclass, field

import requests
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Member, PassTemplate, Store, TestPass, WalletPass, utcnow
from ..tenancy import get_template
from . import events, images
from .design import Design, fill, link_uri, shown
from .pass_view import PassView, build_pass_view, live_design

API = "https://api.walletwallet.dev"
PLATFORM = "wallet"           # WalletPass.platform: one row covers both phones
MAX_NOTE = 256                # characters in a notification
MAX_INSIDE = 8                # 10 back fields, less "Stop notifications" and a quiet message
CODES = {"QR_CODE": "QR", "PDF_417": "PDF417", "AZTEC": "Aztec"}


@dataclass
class Result:
    ok: bool
    status: int
    data: dict = field(default_factory=dict)
    error: str = ""


class Client:
    def __init__(self, key: str, http=None):
        self.key, self.http = key, http or requests.Session()

    def call(self, method: str, path: str, body: dict | None = None, *, patient: bool = False) -> Result:
        """`patient` waits out the per-minute limit. Only for background work, never while a person waits."""
        for attempt in range(4):
            try:
                r = self.http.request(method, API + path, json=body, timeout=20,
                                      headers={"Authorization": f"Bearer {self.key}"})
            except requests.RequestException as exc:
                return Result(False, 0, error=f"could not reach the wallet service ({type(exc).__name__})")
            try:
                data = r.json()
            except ValueError:
                data = {}
            if 200 <= r.status_code < 300 and isinstance(data, dict):
                return Result(True, r.status_code, data)
            data = data if isinstance(data, dict) else {}
            monthly = data.get("reason") == "monthly_limit"
            if patient and attempt < 3 and not monthly and r.status_code in (429, 503):
                time.sleep(min(65, max(1, int(r.headers.get("Retry-After") or 15))))
                continue
            error = ("this month's pass updates are used up" if monthly else
                     "the wallet service refused our key" if r.status_code == 401 else
                     str(data.get("error") or f"wallet service error {r.status_code}").replace("WalletWallet", "the wallet service"))
            return Result(False, r.status_code, data, error)
        raise AssertionError("unreachable")

    def pkpass(self, serial: str) -> bytes | None:
        try:
            r = self.http.request("GET", f"{API}/p/{serial}/apple.pkpass", timeout=20)
        except requests.RequestException:
            return None
        return r.content if r.status_code == 200 and r.content.startswith(b"PK") else None


_client: Client | None = None


def on() -> bool:
    return get_settings().walletwallet_configured


def client() -> Client:
    global _client
    if _client is None:
        _client = Client(get_settings().walletwallet_api_key)
    return _client


def reset() -> None:
    global _client
    _client = None


# ---------------------------------------------------------------- design -> pass
def note_text(title: str | None, message: str, link: dict | None, usual_title: str) -> str:
    """There is one line of text and no title of its own: phones put the business name above it."""
    out = f"{title}: {message}" if title and title != usual_title else message
    return f"{out}\n{link['label']}: {link['url']}" if link else out


def inside(view: PassView) -> list[dict]:
    lay, out = view.layout, []
    for b in [*lay.text, *(b for b in lay.items() if b.type != "image")]:
        label, value = shown(b, view, view.facts)
        out.append({"label": label[:64], "value": value[:500] or "-"})
    for k in [*([lay.button] if lay.button else []), *lay.links]:
        # Phones turn a plain number or address into a link themselves.
        out.append({"label": k.label[:64], "value": k.value.strip() if k.kind in ("phone", "email") else link_uri(k)})
    if view.website and lay.show_website:
        out.append({"label": "Website", "value": view.website})
    return out


def body_for(view: PassView, d: Design, quiet: str | None = None) -> dict:
    lay = view.layout
    front = []
    for b in (b for row in lay.rows for b in row):
        label, value = shown(b, view, view.facts)
        front.append({"label": label[:64], "value": value[:MAX_NOTE] or "-"})
    back = inside(view)
    if quiet:
        back.insert(0, {"label": "Latest message", "value": quiet[:500]})
    if view.stop_url:
        back.append({"label": "Stop update notifications", "value": view.stop_url})
    body = {
        "logoText": view.brand_name[:64], "organizationName": view.brand_name[:64], "description": view.description[:128],
        "color": view.background_color, "sharingProhibited": True,
        # The same order as the studio preview: title, then the rows.
        "primaryFields": [{"label": "", "value": view.program_name[:MAX_NOTE]}],
        "secondaryFields": front[:6], "headerFields": front[6:], "backFields": back[:10],
        "iconURL": images.logo_url(d),
    }
    if lay.logo_style == "wide" and lay.wide_logo:
        body["wideLogoURL"] = images.wide_logo_url(lay.wide_logo)
    else:
        body["logoURL"] = images.logo_url(d)
    if lay.banner and lay.banner.asset:
        body["stripURL"] = images.block_url(lay.banner, images.BANNER_WIDTH)
    if lay.code.type != "NONE":
        body |= {"barcodeValue": fill(lay.code.content, view.facts).strip() or view.barcode_value,
                 "barcodeFormat": CODES[lay.code.type], "barcodeAltText": fill(lay.code.caption, view.facts)[:128]}
    if view.locations:
        body["locations"] = [{k: v for k, v in p.items() if v is not None} for p in view.locations]
    if view.relevant_date:
        body["relevantDates"] = [{"date": view.relevant_date}]
    return body


def review(d: Design) -> list[dict]:
    """What this service cannot show the way the studio draws it."""
    lay, out = d.layout, []

    def add(level: str, message: str, block: str = "") -> None:
        out.append({"level": level, "message": message, "block": block})

    n = (len(lay.text) + sum(b.type != "image" for b in lay.items()) + len(lay.links) + bool(lay.button)
         + bool(lay.show_website))
    if n > MAX_INSIDE:
        add("error", f"A pass holds {MAX_INSIDE} details inside, counting text, links, the button and your website. "
                     f"This one has {n}")
    for i in [*lay.images, *(b for b in lay.items() if b.type == "image")]:
        add("warn", "Phones will not show this image. The banner and the logo are the only pictures", i.id)
    if lay.button:
        add("warn", "The button shows as a link inside the pass, not on the front", lay.button.id)
    if any(b.type != "image" for b in lay.items()):
        add("warn", "Text beside the code shows inside the pass, not on the front")
    if sum(map(len, lay.rows)) > 6:
        add("warn", "Only six blocks fit on the front of a pass. The rest go to the top corner")
    return out


CHECKED = ("logoText", "organizationName", "primaryFields", "secondaryFields", "headerFields", "backFields", "color",
           "barcodeValue", "notification")


def different(sent: dict, held: dict) -> list[str]:
    """Fields the service does not hold as sent. Empty labels and lists may be left out of its answer."""
    def plain(v):
        if isinstance(v, list):
            return [(f.get("label") or "", (f.get("value") or "").strip()) for f in v]
        return (v or "").strip().lower() if isinstance(v, str) else v
    return [k for k in CHECKED if k in sent and (plain(sent[k]) or None) != (plain(held.get(k)) or None)]


# ---------------------------------------------------------------- keeping passes in step
def _row(db: Session, member_id: int, *, create: bool) -> WalletPass | None:
    """The customer's row, locked until commit, so two requests cannot make two passes or cross over."""
    if create:
        db.execute(insert(WalletPass).values(member_id=member_id, platform=PLATFORM, identifier=f"new-{member_id}")
                   .on_conflict_do_nothing())
    p = db.scalar(select(WalletPass).where(WalletPass.member_id == member_id, WalletPass.platform == PLATFORM)
                  .with_for_update().execution_options(populate_existing=True))
    return p if p and (create or not p.identifier.startswith("new-")) else None


def _note_state(p: WalletPass, data: dict) -> None:
    had = p.google_has_users
    p.apple_devices, p.google_saves = len(data.get("devices") or []), int(data.get("googleSaves") or 0)
    p.google_has_users = p.apple_devices + p.google_saves > 0
    p.google_removed_at = None if p.google_has_users else p.google_removed_at or (utcnow() if had else None)


def sync(db: Session, member_id: int, *, job_id: int | None = None, message: str | None = None, title: str | None = None,
         link: dict | None = None, allow_notify: bool = True, create: bool = False) -> dict:
    """Bring one customer's pass up to date from committed data, and notify if asked.
    `create` makes the pass when there is none yet: only for someone who is adding it right now."""
    from . import crm
    from .updates import notified_today, store_cap
    out = {"updated": False, "notified": False, "has_users": None, "why": "", "save_url": None, "serial": None, "error": ""}

    def done(outcome: str, action: str, detail: str) -> dict:
        events.record(db, platform=PLATFORM, action=action, outcome=outcome, member_id=member_id, job_id=job_id, detail=detail)
        crm.changed(db, member_id)
        db.commit()
        return out

    member = db.get(Member, member_id)
    t = get_template(db, member.store_id)
    blocked = ("client is suspended" if db.get(Store, member.store_id).status != "active" else
               "" if t.published_at else "pass design has not been published yet")
    if blocked:
        out["error"] = blocked
        return done("skipped", "sync", f"Nothing sent: {blocked}")
    p = _row(db, member_id, create=create)
    if p is None:
        out["why"] = "not_saved"
        return done("skipped", "sync", "They have not added the pass yet. It will be up to date when they do")
    view = build_pass_view(db, member_id, t)  # after the lock, so the newest numbers always win
    api, waits = client(), job_id is not None

    changed = p.confirmed_balance is not None and p.confirmed_balance != view.balance
    text = note_text(title, message, link, view.program_name) if message else (
        f"Your balance is now {view.balance} {view.balance_label.lower()}." if changed and allow_notify else None)
    why = ("quiet" if not allow_notify else "off" if member.updates_suppressed else
           "not_saved" if not p.google_has_users else
           "limit" if notified_today(db, [member_id])[member_id] >= store_cap(db, member.store_id) else
           # Phones only announce a message that differs from the last one.
           "repeat" if text and text == p.last_note else "")
    if text and len(text) > MAX_NOTE:
        why = "failed"
        events.record(db, platform=PLATFORM, action="notify", outcome="failed", member_id=member_id, job_id=job_id,
                      detail=f"The message is {len(text)} characters with names and link filled in. {MAX_NOTE} fit")
    # A save on Android can be reported late or not at all, so the message still goes on the pass.
    loud = bool(text) and why in ("", "not_saved")
    quiet = None if loud else text if message and why != "repeat" else p.quiet_note
    body = body_for(view, live_design(t), quiet) | ({"notification": text} if loud else {})

    new = p.identifier.startswith("new-")
    res = api.call("POST" if new else "PUT", "/api/passes" + ("" if new else f"/{p.identifier}"), body, patient=waits)
    if not new and create and res.status == 404:  # it was removed there: this person needs a fresh one
        new, p.apple_devices, p.google_saves, p.google_has_users = True, 0, 0, None
        res = api.call("POST", "/api/passes", body, patient=waits)
    if res.ok and new:
        if not res.data.get("serialNumber"):
            res = Result(False, res.status, error="the wallet service gave no pass number")
        else:
            p.identifier = res.data["serialNumber"]
            db.flush()
    if not res.ok:
        out["error"], out["why"] = res.error, "failed" if text else ""
        return done("failed", "sync", f"The pass was not updated: {res.error}")
    if loud:
        p.last_note = text
    p.quiet_note = quiet

    held = api.call("GET", f"/api/passes/{p.identifier}/body", patient=waits)
    wrong = different(body, held.data.get("body") or {}) if held.ok else []
    state = api.call("GET", f"/api/passes/{p.identifier}", patient=waits)
    if state.ok:
        _note_state(p, state.data)
    out |= {"has_users": p.google_has_users, "save_url": state.data.get("googleSaveUrl"), "serial": p.identifier}
    if wrong:
        out["error"] = f"different after saving: {', '.join(wrong)}"
        out["why"] = "failed" if text else ""
        return done("failed", "sync", f"The pass was sent but does not match what we sent ({', '.join(wrong)})")
    out["updated"] = True
    p.confirmed_balance, p.design_version, p.confirmed_at = view.balance, view.template_version, utcnow()
    p.content_updated_at = utcnow()
    events.record(db, platform=PLATFORM, action="sync", outcome="confirmed", member_id=member_id, job_id=job_id,
                  detail="Pass created" if new else
                  "Pass updated and checked" if held.ok else "Pass updated. It could not be read back to check")
    out["why"] = why
    if loud and not why:
        out["notified"] = True
        # The daily limit counts events with this name.
        events.record(db, platform=PLATFORM, action="add_message_notify", outcome="confirmed", member_id=member_id,
                      job_id=job_id, detail=f"Notification accepted for {p.apple_devices} iPhone and {p.google_saves} "
                                            "Android. The phone decides whether to show it")
    elif text and why in ("off", "limit", "repeat"):
        events.record(db, platform=PLATFORM, action="notify", outcome="skipped", member_id=member_id, job_id=job_id,
                      detail={"off": "They turned notifications off, so the message is only inside the pass",
                              "limit": "They already had today's notifications, so the message is only inside the pass",
                              "repeat": "This is the message they already have, so phones would not show it again"}[why])
    crm.changed(db, member_id)
    db.commit()
    return out


def refresh(db: Session, member_id: int) -> bool | None:
    """Ask which phones hold the pass now."""
    p = _row(db, member_id, create=False)
    if p is None:
        db.rollback()
        return None
    res = client().call("GET", f"/api/passes/{p.identifier}")
    if res.ok:
        _note_state(p, res.data)
        from . import crm
        crm.changed(db, member_id)
    db.commit()
    return p.google_has_users


def refresh_serial(serial: str) -> None:
    from ..db import SessionLocal
    with SessionLocal() as db:
        member_id = db.scalar(select(WalletPass.member_id).where(WalletPass.identifier == serial,
                                                                 WalletPass.platform == PLATFORM))
        if member_id is not None:
            refresh(db, member_id)


def pkpass(db: Session, member_id: int) -> tuple[bytes | None, str]:
    r = sync(db, member_id, allow_notify=False, create=True)
    if not r["updated"]:
        return None, r["error"]
    data = client().pkpass(r["serial"])
    return data, "" if data else "the pass file could not be loaded"


# ---------------------------------------------------------------- a designer's own test pass
def send_test(db: Session, key: str, view: PassView, d: Design) -> str:
    """Create or update it. Returns "" or the reason."""
    db.execute(insert(TestPass).values(key=key).on_conflict_do_nothing())
    row = db.scalar(select(TestPass).where(TestPass.key == key).with_for_update())
    body = body_for(view, d)
    res = client().call("PUT", f"/api/passes/{row.identifier}", body) if row.identifier else Result(False, 404)
    if res.status == 404:
        res = client().call("POST", "/api/passes", body)
        row.identifier = res.data.get("serialNumber") if res.ok else None
    db.commit()
    return "" if res.ok and row.identifier else res.error or "no pass number came back"


def test_links(db: Session, key: str) -> tuple[str, str | None] | None:
    """(serial, Google save link) of a test pass."""
    row = db.get(TestPass, key)
    if row is None or not row.identifier:
        return None
    return row.identifier, client().call("GET", f"/api/passes/{row.identifier}").data.get("googleSaveUrl")


def reachable() -> str:
    """"" when the key works and there is room left this month, else the reason."""
    r = client().call("GET", "/api/auth/usage")
    if not r.ok:
        return r.error
    return "this month's pass updates are used up" if r.data.get("remaining") == 0 else ""


# ---------------------------------------------------------------- their events
def signed_by_them(secret: str, headers, raw: bytes) -> bool:
    """Standard Webhooks: HMAC over id.timestamp.body, at most five minutes old."""
    ident, stamp = headers.get("webhook-id", ""), headers.get("webhook-timestamp", "")
    if not (secret and ident and stamp.isdigit() and abs(time.time() - int(stamp)) <= 300):
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    want = base64.b64encode(hmac.new(key, f"{ident}.{stamp}.".encode() + raw, hashlib.sha256).digest())
    return any(hmac.compare_digest(want, s.removeprefix("v1,").encode())
               for s in headers.get("webhook-signature", "").split(" "))
