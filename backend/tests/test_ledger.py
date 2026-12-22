import threading

from app.db import SessionLocal
from app.services.ledger import IdempotencyConflict, record_test_order


def test_order_awards_points_once(client, member):
    mid = member["id"]
    r1 = client.post(f"/api/members/{mid}/orders", json={"external_order_id": "1001", "total": 42.50})
    assert r1.status_code == 200 and r1.json()["points_awarded"] == 42 and r1.json()["balance"] == 42
    r2 = client.post(f"/api/members/{mid}/orders", json={"external_order_id": "1001", "total": 42.50})
    assert r2.status_code == 200
    assert r2.json() | {} == r2.json() and r2.json()["replayed"] is True
    assert r2.json()["points_awarded"] == 0 and r2.json()["balance"] == 42
    d = client.get(f"/api/members/{mid}").json()
    assert len(d["ledger"]) == 1 and d["reconciliation"]["ok"] is True


def test_replay_with_different_total_is_rejected(client, member):
    mid = member["id"]
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "X1", "total": 10})
    r = client.post(f"/api/members/{mid}/orders", json={"external_order_id": "X1", "total": 99})
    assert r.status_code == 409
    assert client.get(f"/api/members/{mid}").json()["points_balance"] == 10


def test_redeem_is_idempotent_and_cannot_go_negative(client, member):
    mid = member["id"]
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "A", "total": 100})
    assert client.post(f"/api/members/{mid}/redeem", json={"points": 30, "idempotency_key": "r1"}).json()["balance"] == 70
    again = client.post(f"/api/members/{mid}/redeem", json={"points": 30, "idempotency_key": "r1"}).json()
    assert again["replayed"] is True and again["balance"] == 70
    assert client.post(f"/api/members/{mid}/redeem", json={"points": 500, "idempotency_key": "r2"}).status_code == 422
    rec = client.get(f"/api/members/{mid}/reconcile").json()
    assert rec == {"cached_balance": 70, "ledger_sum": 70, "last_balance_after": 70, "ok": True}


def test_concurrent_replays_award_once(client, member):
    mid = member["id"]
    errors, results = [], []
    barrier = threading.Barrier(8)

    def worker():
        db = SessionLocal()
        try:
            barrier.wait()
            r = record_test_order(db, member_id=mid, external_order_id="RACE-1", total_cents=5000, currency="USD",
                                  points_per_unit=1)
            db.commit()
            results.append(r.replayed)
        except IdempotencyConflict as exc:
            db.rollback()
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert results.count(False) == 1 and results.count(True) == 7
    d = client.get(f"/api/members/{mid}").json()
    assert d["points_balance"] == 50 and len(d["ledger"]) == 1 and d["reconciliation"]["ok"]
