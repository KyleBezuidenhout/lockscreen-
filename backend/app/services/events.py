import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DeliveryEvent, Member

log = logging.getLogger("wallet")


def record(db: Session, *, platform: str, action: str, outcome: str, detail: str = "", member_id: int | None = None,
           job_id: int | None = None, store_id: int | None = None,
           data: dict | None = None) -> DeliveryEvent:
    assert outcome in ("confirmed", "failed", "skipped", "info")
    if store_id is None and member_id is not None:
        store_id = db.scalar(select(Member.store_id).where(Member.id == member_id))
    ev = DeliveryEvent(store_id=store_id, platform=platform, action=action, outcome=outcome, detail=detail[:4000], member_id=member_id,
                       job_id=job_id, data=data)
    db.add(ev)
    db.flush()
    log.info("[%s] %s %s member=%s job=%s %s", platform, action, outcome, member_id, job_id, detail[:300])
    return ev
