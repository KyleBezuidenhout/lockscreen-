"""Tell a client's own system who has their pass: pass.added and pass.removed.

This is what lets a client keep their sign-up list to themselves. They tag the people we name, and
only call us about those people.

What we last told them is kept on the customer, so repeated or late install signals send nothing
twice. Each message is stored in the same transaction as the change it reports, then sent by one
background worker, so a restart loses nothing and a slow system never holds up a phone.
"""
import json
import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import CrmEvent, CrmTarget, Member, Store, utcnow
from ..security import decrypt
from . import events, fetch
from .wallet import saved_member_ids

log = logging.getLogger("wallet.crm")
RETRY_AFTER = (60, 300, 1800, 7200, 21600, 86400)  # seconds; after the last one we stop and say so
EVERY = 5  # seconds between looks at the queue


def target_for(db: Session, store_id: int) -> CrmTarget | None:
    return db.scalar(select(CrmTarget).where(CrmTarget.store_id == store_id))


def _queue(db: Session, store_id: int, member_id: int, kind: str) -> None:
    """Only the newest state matters, so an older message that has not arrived is dropped."""
    db.execute(delete(CrmEvent).where(CrmEvent.member_id == member_id, CrmEvent.status != "sent"))
    db.add(CrmEvent(store_id=store_id, member_id=member_id, kind=kind))
    db.flush()


def _told(db: Session, member_id: int, has: bool) -> bool:
    """Write down what they know now. False when they knew it already."""
    return db.execute(update(Member).where(Member.id == member_id, Member.crm_has_pass.is_distinct_from(has),
                                           # never told anything means they do not think this person has it
                                           Member.crm_has_pass.is_not(None) if not has else True)
                      .values(crm_has_pass=has).execution_options(synchronize_session=False)).rowcount == 1


def changed(db: Session, member_id: int) -> None:
    """Call after anything that may add or remove a pass, before the commit."""
    store_id = db.scalar(select(Member.store_id).where(Member.id == member_id))
    t = target_for(db, store_id)
    if t is None or not t.enabled:
        return
    has = bool(saved_member_ids(db, store_id, member_id))
    if _told(db, member_id, has):
        _queue(db, store_id, member_id, "pass.added" if has else "pass.removed")


def connect(db: Session, store_id: int) -> None:
    """A new connection starts from today. People who already have the pass are sent only when asked for."""
    saved = saved_member_ids(db, store_id)
    db.execute(update(Member).where(Member.store_id == store_id).values(crm_has_pass=None))
    if saved:
        db.execute(update(Member).where(Member.id.in_(saved)).values(crm_has_pass=True))


def catch_up(db: Session, store_id: int) -> None:
    """After a pause, send what changed while it was off."""
    for member_id in db.scalars(select(Member.id).where(Member.store_id == store_id)).all():
        changed(db, member_id)


def send_all(db: Session, store_id: int) -> int:
    saved = saved_member_ids(db, store_id)
    for member_id in saved:
        _told(db, member_id, True)
        _queue(db, store_id, member_id, "pass.added")
    return len(saved)


def body_for(e: CrmEvent, m: Member) -> dict:
    return {"id": e.id, "event": e.kind, "has_pass": e.kind == "pass.added", "occurred_at": e.created_at.isoformat(),
            "customer": {"external_id": m.external_customer_id, "email": m.email, "first_name": m.first_name,
                         "last_name": m.last_name}}


def sample() -> dict:
    return {"id": "test", "event": "pass.added", "has_pass": True, "occurred_at": utcnow().isoformat(), "test": True,
            "customer": {"external_id": "TEST-1", "email": "jordan@example.com", "first_name": "Jordan", "last_name": "Test"}}


def post(t: CrmTarget, body: dict) -> str:
    """Empty when they accepted it, otherwise what went wrong in plain words."""
    try:
        status = fetch.post_json(decrypt(t.url_enc), json.dumps(body).encode(), {
            "Authorization": f"Bearer {decrypt(t.secret_enc)}", "Webhook-Id": body["id"]})
    except ValueError as exc:
        return str(exc)
    return "" if 200 <= status < 300 else f"it answered with an error ({status})"


def deliver_one(db: Session) -> bool:
    """Send the oldest message that is due. False when there is none."""
    e = db.scalar(select(CrmEvent).join(CrmTarget, CrmTarget.store_id == CrmEvent.store_id)
                  .join(Store, Store.id == CrmEvent.store_id)
                  .where(CrmEvent.status == "waiting", CrmEvent.next_at <= utcnow(), CrmTarget.enabled.is_(True),
                         Store.status == "active")
                  .order_by(CrmEvent.next_at, CrmEvent.created_at).limit(1).with_for_update(of=CrmEvent, skip_locked=True))
    if e is None:
        db.rollback()
        return False
    # Claimed by moving its next try forward, so nothing stays locked while we wait for their answer.
    wait = RETRY_AFTER[min(e.attempts, len(RETRY_AFTER) - 1)]
    e.attempts += 1
    e.next_at = utcnow() + timedelta(seconds=wait)
    t, m = target_for(db, e.store_id), db.get(Member, e.member_id)
    ident, tries, kind, store_id, member_id, body = e.id, e.attempts, e.kind, e.store_id, e.member_id, body_for(e, m)
    db.commit()

    error = post(t, body)
    over = bool(error) and tries > len(RETRY_AFTER)
    db.execute(update(CrmEvent).where(CrmEvent.id == ident).values(
        status="failed" if over else "waiting" if error else "sent", error=error, sent_at=None if error else utcnow()))
    if error:  # their system is probably down: hold the rest instead of making every other client wait
        db.execute(update(CrmEvent).where(CrmEvent.store_id == store_id, CrmEvent.status == "waiting",
                                          CrmEvent.next_at < utcnow() + timedelta(seconds=60))
                   .values(next_at=utcnow() + timedelta(seconds=60)))
    if over or not error:
        what = "added the pass" if kind == "pass.added" else "removed the pass"
        events.record(db, platform="system", action="crm", outcome="failed" if error else "confirmed", member_id=member_id,
                      detail=f"Could not tell the CRM they {what}: {error}" if error else f"Told the CRM they {what}")
    db.commit()
    return True


def deliver_due() -> None:
    with SessionLocal() as db:
        while deliver_one(db):
            pass


def retry(db: Session, store_id: int) -> int:
    return db.execute(update(CrmEvent).where(CrmEvent.store_id == store_id, CrmEvent.status != "sent")
                      .values(status="waiting", attempts=0, next_at=utcnow())).rowcount


def summary(db: Session, store_id: int) -> dict:
    n = dict(db.execute(select(CrmEvent.status, func.count()).where(CrmEvent.store_id == store_id)
                        .group_by(CrmEvent.status)).all())
    last = db.scalar(select(func.max(CrmEvent.sent_at)).where(CrmEvent.store_id == store_id))
    error = db.scalar(select(CrmEvent.error).where(CrmEvent.store_id == store_id, CrmEvent.status != "sent",
                                                   CrmEvent.error != "").order_by(CrmEvent.created_at.desc()).limit(1))
    return {"waiting": n.get("waiting", 0), "failed": n.get("failed", 0), "error": error or "",
            "last_sent_at": last.isoformat() if last else None, "have_pass": len(saved_member_ids(db, store_id))}


def start() -> None:
    """run.py starts this once per process."""
    def loop() -> None:
        while True:
            try:
                deliver_due()
            except Exception:  # noqa: BLE001 - one bad round must not end the worker
                log.exception("sending to CRMs failed, trying again")
            time.sleep(EVERY)

    threading.Thread(target=loop, name="wallet-crm", daemon=True).start()
