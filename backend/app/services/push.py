"""'Push an update to these members': a trivial in-process queue (one worker thread).

Not durable: if the process stops mid-job, the job stays 'running' and must be re-pushed.
That is acceptable for this internal slice (no Redis/durable workers by design)."""
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Member, PushJob, Store
from . import events, walletwallet
from .ledger import reconcile
from .pass_view import build_pass_view
from .updates import personal, with_link
from .wallet import apple_signal, google_sync

log = logging.getLogger("wallet.push")
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wallet-push")
RUN_INLINE = False  # tests set this to run jobs synchronously


def enqueue(db: Session, store_id: int, member_ids: list[int], message: str | None, *,
            silent: bool = False) -> PushJob:
    job = PushJob(silent=silent, store_id=store_id, member_ids=list(dict.fromkeys(member_ids)), message=message or None, status="queued")
    db.add(job)
    db.commit()
    submit(job.id)
    return job


def submit(job_id: int) -> None:
    if RUN_INLINE:
        run_job(job_id)
    else:
        _executor.submit(run_job, job_id)


def _push_member(db: Session, job: PushJob, member_id: int) -> dict:
    member = db.get(Member, member_id)
    if member is None or member.store_id != job.store_id:
        return {"member_id": member_id, "error": "member not found"}
    if db.get(Store, member.store_id).status != "active":
        return {"member_id": member_id, "error": "client is suspended"}
    rec = reconcile(db, member_id)
    if not rec.ok:
        for platform in ("google", "apple"):
            events.record(db, platform=platform, action="sync", outcome="failed", member_id=member_id, job_id=job.id,
                          detail=f"Ledger does not reconcile (cached={rec.cached_balance}, ledger={rec.ledger_sum}); "
                                 "refusing to push")
        db.commit()
        return {"member_id": member_id, "error": "ledger mismatch"}
    facts = build_pass_view(db, member_id).facts
    text = personal(job.message, facts) if job.message else None
    if text:
        member.pass_message = text[:300]
        db.commit()
    if walletwallet.on():  # one call reaches both phones
        w = walletwallet.sync(db, member_id, job_id=job.id, message=text, link=job.link, allow_notify=not job.silent,
                              title=personal(job.title, facts) if job.title else None)
        return {"member_id": member_id, "balance": member.points_balance, "google": w} | (
            {"error": w["error"]} if w["error"] else {})
    g = google_sync(db, member_id, job_id=job.id, message=with_link(text, job.link) if text else None,
                    title=personal(job.title, facts) if job.title else None, allow_notify=not job.silent)
    if job.silent:
        return {"member_id": member_id, "google": g}
    a = apple_signal(db, member_id, job_id=job.id)
    return {"member_id": member_id, "balance": member.points_balance, "google": g, "apple": a}


def run_job(job_id: int) -> None:
    db = SessionLocal()
    try:
        job = db.get(PushJob, job_id)
        job.status = "running"
        db.commit()
        results = []
        for mid in job.member_ids:
            try:
                results.append(_push_member(db, job, mid))
            except Exception as exc:  # noqa: BLE001 - one member's failure must not hide the rest
                db.rollback()
                log.exception("push failed for member %s", mid)
                events.record(db, platform="system", action="push", outcome="failed", member_id=mid, job_id=job.id,
                              detail=f"{type(exc).__name__}: {exc}")
                db.commit()
                results.append({"member_id": mid, "error": f"{type(exc).__name__}: {exc}"})
        job.summary = {"results": results}
        job.status = "done"
        job.finished_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        job = db.get(PushJob, job_id)
        if job:
            job.status = "error"
            job.summary = {"error": traceback.format_exc()[-2000:]}
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()
