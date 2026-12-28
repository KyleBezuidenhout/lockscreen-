"""One client's numbers, from the delivery log and the pass table. The studio page and the MCP tool
both call summary(), so they can never drift apart.

Pass and user counts are point-in-time (read from WalletPass, which has no per-day history); everything
else is counted over the chosen date range from DeliveryEvent and PushJob.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DeliveryEvent, Member, PushJob, WalletPass, utcnow

PRESETS = {"daily": 1, "weekly": 7, "monthly": 30}
MAX_DAYS = 366


def resolve_range(preset: str, start: str | None, end: str | None) -> tuple[datetime, datetime]:
    """A preset ('daily'|'weekly'|'monthly') or 'custom' start/end dates (inclusive) -> [start, end) UTC.
    Raises ValueError with a readable message for bad input."""
    now = utcnow()
    if preset == "custom":
        if not (start and end):
            raise ValueError("Give a start and end date")
        try:
            s = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
            e = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)  # end day inclusive
        except ValueError:
            raise ValueError("Dates must look like 2026-12-28")
        if e <= s:
            raise ValueError("The end date is before the start date")
        if (e - s) > timedelta(days=MAX_DAYS):
            raise ValueError(f"Pick a range of at most {MAX_DAYS} days")
        return s, e
    return now - timedelta(days=PRESETS.get(preset, 30)), now

# Reasons the inbound webhook can end in, grouped for the page. Anything else lands in "other".
WEBHOOK_REASONS = ("sent", "silent", "applied", "rate_limited", "unsubscribed", "pass_not_installed",
                   "duplicate_message", "no_member", "no_rule_matched", "invalid_update", "bad_signature",
                   "endpoint_disabled", "invalid_json", "delivery_failed")


def _event_count(db: Session, store_id: int, start: datetime, end: datetime, *, action: str, outcome: str) -> int:
    return db.scalar(select(func.count()).select_from(DeliveryEvent).where(
        DeliveryEvent.store_id == store_id, DeliveryEvent.action == action, DeliveryEvent.outcome == outcome,
        DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)) or 0


def summary(db: Session, store_id: int, start: datetime, end: datetime) -> dict:
    # --- passes and users: current state, not range-bound
    rows = db.execute(select(WalletPass.google_has_users, WalletPass.apple_devices, WalletPass.google_saves)
                      .join(Member, Member.id == WalletPass.member_id).where(Member.store_id == store_id)).all()
    total_passes = len(rows)
    active = sum(1 for r in rows if r.google_has_users)
    users = sum((r.apple_devices or 0) + (r.google_saves or 0) for r in rows)

    # --- activity over the range. One PushJob is one update made (manual or webhook-driven); counting
    # jobs rather than platform API calls keeps the number right whichever pass backend is in use.
    updates = db.scalar(select(func.count()).select_from(PushJob).where(
        PushJob.store_id == store_id, PushJob.created_at >= start, PushJob.created_at < end)) or 0
    silent_updates = db.scalar(select(func.count()).select_from(PushJob).where(
        PushJob.store_id == store_id, PushJob.silent.is_(True), PushJob.created_at >= start, PushJob.created_at < end)) or 0
    notifications = _event_count(db, store_id, start, end, action="add_message_notify", outcome="confirmed")
    suppressed = _event_count(db, store_id, start, end, action="notify", outcome="skipped")

    # --- inbound webhooks: tally by reason in Python (robust across JSON vs JSONB)
    inbound = db.execute(select(DeliveryEvent.data, DeliveryEvent.outcome, DeliveryEvent.created_at).where(
        DeliveryEvent.store_id == store_id, DeliveryEvent.action == "inbound",
        DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)).all()
    by_reason: Counter = Counter()
    webhook_fired = webhook_failed = 0
    for data, outcome, _ in inbound:
        reason = (data or {}).get("reason", "other")
        by_reason[reason if reason in WEBHOOK_REASONS else "other"] += 1
        if outcome == "confirmed":
            webhook_fired += 1
        elif outcome == "failed":
            webhook_failed += 1

    # --- a per-day series for the chart
    daily: dict[str, dict] = defaultdict(lambda: {"updates": 0, "notifications": 0, "webhooks_fired": 0})
    for ts in db.scalars(select(PushJob.created_at).where(
            PushJob.store_id == store_id, PushJob.created_at >= start, PushJob.created_at < end)):
        daily[ts.date().isoformat()]["updates"] += 1
    for ts in db.scalars(select(DeliveryEvent.created_at).where(
            DeliveryEvent.store_id == store_id, DeliveryEvent.action == "add_message_notify",
            DeliveryEvent.outcome == "confirmed", DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)):
        daily[ts.date().isoformat()]["notifications"] += 1
    for _, outcome, ts in inbound:
        if outcome == "confirmed":
            daily[ts.date().isoformat()]["webhooks_fired"] += 1

    return {
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "passes": {"total": total_passes, "active_with_users": active, "total_users": users,
                   "avg_users_per_pass": round(users / active, 2) if active else 0},
        "activity": {"updates": updates, "silent_updates": silent_updates, "notifications": notifications,
                     "suppressed": suppressed,
                     "notified_share": round(notifications / (notifications + suppressed), 2) if (notifications + suppressed) else 0},
        "webhooks": {"received": len(inbound), "fired": webhook_fired, "failed": webhook_failed,
                     "by_reason": dict(by_reason)},
        "daily": [{"date": d, **v} for d, v in sorted(daily.items())],
    }
