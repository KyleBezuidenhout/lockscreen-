import jwt

from tests.conftest import FakeResp

ISSUER = "3388000000000000000"


def test_save_link_creates_class_and_object(client, member, google_env):
    fake = google_env["fake"]
    r = client.post(f"/api/members/{member['id']}/google/save-link")
    assert r.status_code == 200, r.text
    url = r.json()["save_url"]
    assert url.startswith("https://pay.google.com/gp/v/save/")
    claims = jwt.decode(url.rsplit("/", 1)[1], google_env["public_key"], algorithms=["RS256"], audience="google")
    oid = f"{ISSUER}.{member['serial_number']}"
    assert claims["typ"] == "savetowallet" and claims["payload"]["loyaltyObjects"] == [{"id": oid}]
    cls = fake.store[f"loyaltyClass/{ISSUER}.loyalty_v1"]
    assert cls["programLogo"]["sourceUri"]["uri"].startswith("https://tunnel.example.test/img/")
    obj = fake.store[f"loyaltyObject/{oid}"]
    assert obj["loyaltyPoints"]["balance"] == {"int": 0} and obj["classId"] == f"{ISSUER}.loyalty_v1"
    # no notification on first issue
    assert not any(u.endswith("/addMessage") for _, u, _ in fake.calls)


def test_push_after_order_updates_balance_and_notifies(client, member, google_env):
    fake, mid = google_env["fake"], member["id"]
    client.post(f"/api/members/{mid}/google/save-link")
    fake.store[f"loyaltyObject/{ISSUER}.{member['serial_number']}"]["hasUsers"] = True
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "G-1", "total": 120})
    job = client.post("/api/push", json={"member_ids": [mid]}).json()
    st = client.get(f"/api/push/{job['job_id']}").json()
    oid = f"{ISSUER}.{member['serial_number']}"
    assert fake.store[f"loyaltyObject/{oid}"]["loyaltyPoints"]["balance"] == {"int": 120}
    msgs = [b for m, u, b in fake.calls if u.endswith("/addMessage")]
    assert len(msgs) == 1 and msgs[0]["message"]["messageType"] == "TEXT_AND_NOTIFY"
    assert "120" in msgs[0]["message"]["body"]
    assert {e["action"] for e in st["events"] if e["outcome"] == "confirmed"} >= {"patch_loyaltyObject",
                                                                                  "add_message_notify"}
    # Replaying the order awards nothing; pushing again does not re-notify (balance unchanged).
    rr = client.post(f"/api/members/{mid}/orders", json={"external_order_id": "G-1", "total": 120}).json()
    assert rr["replayed"] and rr["balance"] == 120
    client.post("/api/push", json={"member_ids": [mid]})
    assert len([1 for _, u, _ in fake.calls if u.endswith("/addMessage")]) == 1


def test_quota_exceeded_is_failed_not_delivered(client, member, google_env):
    fake, mid = google_env["fake"], member["id"]
    client.post(f"/api/members/{mid}/google/save-link")
    fake.fail[("POST", "/addMessage")] = FakeResp(429, {"error": {"status": "RESOURCE_EXHAUSTED",
                                                                   "message": "QuotaExceededException"}})
    job = client.post("/api/push", json={"member_ids": [mid], "message": "Double points today"}).json()
    evs = client.get(f"/api/push/{job['job_id']}").json()["events"]
    notify = [e for e in evs if e["action"].startswith("add_message")]
    assert notify and all(e["outcome"] == "failed" for e in notify)
    assert "quota" in notify[0]["detail"].lower()


def test_api_error_does_not_mark_confirmed(client, member, google_env):
    fake, mid = google_env["fake"], member["id"]
    client.post(f"/api/members/{mid}/google/save-link")
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "G-2", "total": 50})
    fake.fail[("PATCH", "loyaltyObject/")] = FakeResp(500, {"error": {"message": "backend error"}})
    job = client.post("/api/push", json={"member_ids": [mid]}).json()
    evs = client.get(f"/api/push/{job['job_id']}").json()["events"]
    assert any(e["action"] == "patch_loyaltyObject" and e["outcome"] == "failed" for e in evs)
    assert client.get(f"/api/members/{mid}").json()["passes"]["google"]["confirmed_balance"] == 0
    # A failed object update means no notification is attempted at all.
    assert not any(e["action"].startswith("add_message") for e in evs)


def test_unconfigured_google_is_skipped(client, member):
    job = client.post("/api/push", json={"member_ids": [member["id"]]}).json()
    evs = client.get(f"/api/push/{job['job_id']}").json()["events"]
    assert [e["outcome"] for e in evs if e["platform"] == "google"] == ["skipped"]
