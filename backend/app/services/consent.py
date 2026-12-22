"""The holder's own control over notifications.

Neither Apple nor Google gives a wallet pass an opt-out mechanism, and neither TCPA nor CAN-SPAM
reaches a pass update, so the only opt-out a holder would otherwise have is deleting the pass.
That is a blunt instrument: it destroys the channel and tells us nothing useful. So every pass
carries a "stop updates" link, and suppression is honoured before any notifying push.

Suppressed means: no APNs signal, no Google TEXT_AND_NOTIFY. The pass itself still renders current
data when the holder opens it, and a silent Google object update still happens, so the pass never
goes stale or wrong - it just stops interrupting them.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Member
from ..security import suppress_token
from . import events


def stop_url(serial_number: str) -> str | None:
    """Public HTTPS link printed on the pass. None when there is no tunnel configured yet."""
    base = get_settings().public_https_base
    return f"{base}/stop/{serial_number}/{suppress_token(serial_number)}" if base else None


def set_suppressed(db: Session, member: Member, suppressed: bool, *, via: str) -> bool:
    """Returns True if the state changed. Idempotent: re-stopping an already stopped pass is fine."""
    if suppressed == member.updates_suppressed:
        return False
    member.updates_suppressed_at = datetime.now(timezone.utc) if suppressed else None
    action = "updates_suppressed" if suppressed else "updates_resumed"
    detail = ("Holder stopped notifications from the pass itself; pass content still updates"
              if suppressed else "Holder resumed notifications")
    events.record(db, platform="system", action=action, outcome="info", member_id=member.id,
                  detail=f"{detail} ({via})")
    db.commit()
    return True
