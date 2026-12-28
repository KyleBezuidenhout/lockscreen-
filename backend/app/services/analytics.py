"""One client's numbers, from the delivery log and the pass table. The studio page and the MCP tool
both call summary(), so they can never drift apart.

Pass and user counts are point-in-time (read from WalletPass, which has no per-day history); everything
else is counted over the chosen date range from DeliveryEvent and PushJob.
"""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DeliveryEvent, Member, PushJob, WalletPass, utcnow

PRESETS = {"daily": 1, "weekly": 7, "monthly": 30}
MAX_DAYS = 366


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("Unknown time zone")


def _midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tz)


def resolve_range(preset: str, start: str | None, end: str | None, tz: ZoneInfo = ZoneInfo("UTC")) -> tuple[datetime, datetime]:
    """'daily' is the last 24 hours. 'weekly' and 'monthly' are 7 and 30 whole days ending today, so the first
    day on the chart is never a partial one. 'custom' takes dates, both included. Days follow `tz`.
    Raises ValueError with a readable message for bad input."""
    now = utcnow().astimezone(tz)
    if preset == "custom":
        if not (start and end):
            raise ValueError("Give a start and end date")
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            raise ValueError("Dates must look like 2026-12-28")
        if last < first:
            raise ValueError("The end date is before the start date")
        if (last - first).days >= MAX_DAYS:
            raise ValueError(f"Pick a range of at most {MAX_DAYS} days")
        return _midnight(first, tz), _midnight(last + timedelta(days=1), tz)
    if preset not in PRESETS:
        raise ValueError("Pick daily, weekly, monthly or custom")
    if preset == "daily":
        return now - timedelta(days=1), now
    return _midnight(now.date() - timedelta(days=PRESETS[preset] - 1), tz), now


# Reasons the inbound webhook can end in, grouped for the page. Anything else lands in "other".
WEBHOOK_REASONS = ("sent", "silent", "applied", "rate_limited", "unsubscribed", "pass_not_installed",
                   "duplicate_message", "no_member", "no_rule_matched", "invalid_update", "bad_signature",
                   "endpoint_disabled", "invalid_json", "delivery_failed", "provisioned")


METRICS = ("updates", "notifications", "suppressed", "webhooks_fired")


def _activity_times(db: Session, store_id: int, start: datetime, end: datetime) -> dict[str, list[datetime]]:
    """When each thing happened. The totals, the chart and the comparison all count these same rows."""
    def seen(action: str, outcome: str) -> list[datetime]:
        return list(db.scalars(select(DeliveryEvent.created_at).where(
            DeliveryEvent.store_id == store_id, DeliveryEvent.action == action, DeliveryEvent.outcome == outcome,
            DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)))
    # One PushJob is one update made, by hand or by a webhook, whichever wallet service is in use.
    return {"updates": list(db.scalars(select(PushJob.created_at).where(
                PushJob.store_id == store_id, PushJob.created_at >= start, PushJob.created_at < end))),
            "notifications": seen("add_message_notify", "confirmed"), "suppressed": seen("notify", "skipped"),
            # Creating a customer's pass link is also logged as an inbound call, but it notifies nobody.
            "webhooks_fired": list(db.scalars(select(DeliveryEvent.created_at).where(
                DeliveryEvent.store_id == store_id, DeliveryEvent.action == "inbound", DeliveryEvent.outcome == "confirmed",
                DeliveryEvent.data["reason"].as_string() != "provisioned",
                DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)))}


def _trend(db: Session, store_id: int, tz: ZoneInfo) -> dict:
    """Today so far against yesterday up to the same time, so mornings do not always look like a crash.
    change is a percent, or None when yesterday had nothing to compare with."""
    now = utcnow().astimezone(tz)
    today, before = _midnight(now.date(), tz), _midnight(now.date() - timedelta(days=1), tz)
    a = _activity_times(db, store_id, today, now)
    b = _activity_times(db, store_id, before, min(now - timedelta(days=1), today))
    return {k: {"today": len(a[k]), "yesterday": len(b[k]),
                "change": round((len(a[k]) - len(b[k])) / len(b[k]) * 100) if b[k] else None} for k in METRICS}


def _series(times: dict[str, list[datetime]], start: datetime, end: datetime, tz: ZoneInfo) -> tuple[str, list[dict]]:
    """Every day in the range, empty ones included. Up to two days is shown by the hour."""
    hourly = end - start <= timedelta(hours=49)
    end = min(end, utcnow())  # days that have not happened yet are not zeros
    def bucket(ts: datetime) -> str:
        if hourly:  # the offset stays in, so the hour that repeats when clocks change is two buckets
            return ts.astimezone(tz).replace(minute=0, second=0, microsecond=0).isoformat()
        return ts.astimezone(tz).date().isoformat()
    keys: dict[str, None] = {}
    if hourly:
        at = start.astimezone(timezone.utc)
        while at < end:
            keys[bucket(at)] = None
            at += timedelta(hours=1)
    else:
        day = start.astimezone(tz).date()
        while _midnight(day, tz) < end:
            keys[day.isoformat()] = None
            day += timedelta(days=1)
    if keys and end > start:
        keys[bucket(end - timedelta(microseconds=1))] = None
    counts = {k: Counter(bucket(ts) for ts in times[k]) for k in METRICS}
    return "hour" if hourly else "day", [{"at": key, **{k: counts[k][key] for k in METRICS}} for key in keys]


def summary(db: Session, store_id: int, start: datetime, end: datetime, tz: ZoneInfo = ZoneInfo("UTC")) -> dict:
    # --- passes and users: current state, not range-bound
    rows = db.execute(select(WalletPass.google_has_users, WalletPass.apple_devices, WalletPass.google_saves)
                      .join(Member, Member.id == WalletPass.member_id).where(Member.store_id == store_id)).all()
    total_passes = len(rows)
    active = sum(1 for r in rows if r.google_has_users)
    users = sum((r.apple_devices or 0) + (r.google_saves or 0) for r in rows)

    # --- activity over the range
    times = _activity_times(db, store_id, start, end)
    updates, notifications, suppressed = (len(times[k]) for k in METRICS[:3])
    silent_updates = db.scalar(select(func.count()).select_from(PushJob).where(
        PushJob.store_id == store_id, PushJob.silent.is_(True), PushJob.created_at >= start, PushJob.created_at < end)) or 0
    unit, series = _series(times, start, end, tz)

    # --- inbound webhooks: tally by reason in Python (robust across JSON vs JSONB)
    inbound = db.execute(select(DeliveryEvent.data, DeliveryEvent.outcome).where(
        DeliveryEvent.store_id == store_id, DeliveryEvent.action == "inbound",
        DeliveryEvent.created_at >= start, DeliveryEvent.created_at < end)).all()
    by_reason: Counter = Counter()
    webhook_failed = 0
    for data, outcome in inbound:
        reason = (data or {}).get("reason", "other")
        by_reason[reason if reason in WEBHOOK_REASONS else "other"] += 1
        if outcome == "failed":
            webhook_failed += 1

    return {
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "passes": {"total": total_passes, "active_with_users": active, "total_users": users,
                   "avg_users_per_pass": round(users / active, 2) if active else 0},
        "activity": {"updates": updates, "silent_updates": silent_updates, "notifications": notifications,
                     "suppressed": suppressed,
                     "notified_share": round(notifications / (notifications + suppressed), 2) if (notifications + suppressed) else 0,
                     "trend": _trend(db, store_id, tz)},
        "webhooks": {"received": len(inbound), "fired": len(times["webhooks_fired"]), "failed": webhook_failed,
                     "by_reason": dict(by_reason)},
        "unit": unit, "series": series,
    }
