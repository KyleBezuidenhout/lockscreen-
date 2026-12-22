"""Append-only loyalty ledger.

Rules:
  * Every entry carries an idempotency key tied to its source event (e.g. "order:1001").
    Posting the same key again returns the original entry and changes nothing.
  * The member row is locked (SELECT ... FOR UPDATE) for the whole write, and the cached
    balance is updated in the same transaction as the ledger insert, so it always equals
    SUM(points) for that member.
"""
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import LedgerEntry, Member, Order
from ..tenancy import get_store


class LedgerError(Exception):
    status_code = 400


class IdempotencyConflict(LedgerError):
    status_code = 409


class InsufficientPoints(LedgerError):
    status_code = 422


@dataclass
class PostResult:
    entry: LedgerEntry
    replayed: bool


def _same_payload(e: LedgerEntry, member_id: int, kind: str, points: int) -> bool:
    return e.member_id == member_id and e.kind == kind and e.points == points


def lock_member(db: Session, member_id: int) -> Member:
    return db.execute(select(Member).where(Member.id == member_id).with_for_update()).scalar_one()


def post_entry(db: Session, *, member_id: int, kind: str, points: int, idempotency_key: str, source_type: str,
               source_id: str, note: str = "") -> PostResult:
    """Caller owns the transaction (commit/rollback)."""
    if kind not in ("earn", "redeem", "adjust"):
        raise LedgerError(f"unknown kind {kind}")
    if kind == "earn" and points <= 0 or kind == "redeem" and points >= 0:
        raise LedgerError("earn must be positive and redeem negative")
    store = get_store(db)
    member = lock_member(db, member_id)

    def find_existing() -> LedgerEntry | None:
        return db.execute(select(LedgerEntry).where(LedgerEntry.store_id == store.id,
                                                    LedgerEntry.idempotency_key == idempotency_key)).scalar_one_or_none()

    existing = find_existing()
    if existing is not None:
        if not _same_payload(existing, member_id, kind, points):
            raise IdempotencyConflict(f"idempotency key {idempotency_key!r} was already used with a different payload")
        return PostResult(existing, True)

    new_balance = member.points_balance + points
    if new_balance < 0:
        raise InsufficientPoints(f"balance {member.points_balance} is too low for {points}")
    entry = LedgerEntry(store_id=store.id, member_id=member_id, kind=kind, points=points, balance_after=new_balance,
                        idempotency_key=idempotency_key, source_type=source_type, source_id=source_id, note=note)
    try:
        with db.begin_nested():
            db.add(entry)
            db.flush()
    except IntegrityError:
        # Same key raced in for a different member (same-member races are serialized by the row lock).
        existing = find_existing()
        if existing is not None and _same_payload(existing, member_id, kind, points):
            return PostResult(existing, True)
        raise IdempotencyConflict(f"idempotency key {idempotency_key!r} conflicts with another entry")
    member.points_balance = new_balance
    if kind == "earn":
        member.lifetime_points += points
    db.flush()
    return PostResult(entry, False)


@dataclass
class OrderResult:
    order: Order
    entry: PostResult | None
    replayed: bool


def record_test_order(db: Session, *, member_id: int, external_order_id: str, total_cents: int, currency: str,
                      points_per_unit: int) -> OrderResult:
    """Stand-in for a Shopify orders/paid webhook. Replaying the same order id awards nothing."""
    store = get_store(db)
    lock_member(db, member_id)
    order = db.execute(select(Order).where(Order.store_id == store.id,
                                           Order.external_order_id == external_order_id)).scalar_one_or_none()
    replayed = order is not None
    if order is None:
        order = Order(store_id=store.id, member_id=member_id, external_order_id=external_order_id,
                      total_cents=total_cents, currency=currency)
        try:
            with db.begin_nested():
                db.add(order)
                db.flush()
        except IntegrityError:
            raise IdempotencyConflict(f"order {external_order_id} already exists")
    elif order.member_id != member_id or order.total_cents != total_cents:
        raise IdempotencyConflict(f"order {external_order_id} already exists with different details")

    points = (order.total_cents // 100) * points_per_unit
    if points <= 0:
        return OrderResult(order, None, replayed)
    result = post_entry(db, member_id=member_id, kind="earn", points=points,
                        idempotency_key=f"order:{external_order_id}", source_type="test_order",
                        source_id=external_order_id, note=f"Test order {external_order_id}")
    return OrderResult(order, result, replayed or result.replayed)


@dataclass
class Reconciliation:
    cached_balance: int
    ledger_sum: int
    last_balance_after: int
    ok: bool


def reconcile(db: Session, member_id: int) -> Reconciliation:
    member = db.get(Member, member_id)
    total = db.execute(select(func.coalesce(func.sum(LedgerEntry.points), 0))
                       .where(LedgerEntry.member_id == member_id)).scalar_one()
    last = db.execute(select(LedgerEntry.balance_after).where(LedgerEntry.member_id == member_id)
                      .order_by(LedgerEntry.id.desc()).limit(1)).scalar_one_or_none() or 0
    cached = member.points_balance
    return Reconciliation(cached, int(total), int(last), cached == total == last)
