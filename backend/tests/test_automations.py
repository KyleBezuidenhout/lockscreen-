"""Inbound client webhooks: client-defined rules turn an outside status change into one pass update,
and the caller gets a machine-readable answer about whether the notification fired."""
import pytest

from app.security import webhook_signature

STEPS = {"Provisioning": 0, "Warming up": 25, "Live": 100}
APPROVED = {"deal": {"status": "Approved", "id": "D-1"}, "lead": {"email": "nick@acme.example.com"}}


@pytest.fixture
def shop(make_client, google_env):
    """A published pass, one customer with it on a phone, and a webhook endpoint with no rules yet."""
    c, fake = make_client("up@acme.example.com", "Acme"), google_env["fake"]
    d = c.get("/api/studio").json()["design"]
    d |= {"program_name": "Deal status", "tier_label": "Status", "tier_thresholds": STEPS}
    d["layout"]["rows"] = [[{"id": "a", "type": "level"}]]
    c.put("/api/studio/draft", json=d)
    assert c.post("/api/studio/publish").status_code == 200

    def person(email="nick@acme.example.com", name="Nick", saved=True):
        m = c.post("/api/members", json={"email": email, "first_name": name}).json()
        c.post(f"/api/members/{m['id']}/google/save-link")
        key = next(k for k in fake.store if k.endswith(m["serial_number"]))
        if saved:
            fake.store[key]["hasUsers"] = True
            c.post(f"/api/members/{m['id']}/google/refresh")
        return m, fake.store[key]

    def endpoint(**body):
        r = c.post("/api/automations/endpoints", json={"name": "CRM", "idempotency_path": "deal.id", **body})
        assert r.status_code == 201, r.text
        return r.json()

    def rule(ep_id, **cfg):
        config = {"match": [{"path": "deal.status", "op": "equals", "value": "Approved"}],
                  "identify": {"path": "lead.email", "by": "email"},
                  "change": {"kind": "level", "from_path": "deal.status", "map": {"Approved": "Warming up", "Live": "Live"}},
                  "message": "Hi {first_name}, your deal is {level}", "notify": True}
        config.update(cfg)
        r = c.post(f"/api/automations/endpoints/{ep_id}/rules", json={"name": "deal", "config": config})
        assert r.status_code == 201, r.text
        return r.json()

    def fire(slug, secret, payload=APPROVED, *, sig=False):
        raw = _dump(payload)
        if sig:  # send exact bytes we signed, so the server hashes the same body
            return c.post(f"/hook/{slug}", content=raw, headers={"Content-Type": "application/json",
                                                                 "X-Signature": "sha256=" + webhook_signature(secret, raw)})
        return c.post(f"/hook/{slug}", content=raw, headers={"Content-Type": "application/json",
                                                             "Authorization": f"Bearer {secret}"})

    return type("Shop", (), {"c": c, "fake": fake, "person": staticmethod(person),
                             "endpoint": staticmethod(endpoint), "rule": staticmethod(rule), "fire": staticmethod(fire)})


def _dump(payload):
    import json
    return json.dumps(payload).encode()


def test_rule_updates_the_pass_and_notifies(shop):
    m, obj = shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    r = shop.fire(ep["slug"], ep["secret"])
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "applied": True, "fired": True, "reason": "sent",
                        "rule": "deal", "member_id": m["id"], "job_id": r.json()["job_id"]}
    assert shop.c.get(f"/api/members/{m['id']}").json()["tier"] == "Warming up"
    msg = obj["messages"][-1]
    assert msg["messageType"] == "TEXT_AND_NOTIFY" and msg["body"] == "Hi Nick, your deal is Warming up"


def test_hmac_signature_is_accepted(shop):
    shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    assert shop.fire(ep["slug"], ep["secret"], sig=True).status_code == 200


def test_bad_secret_is_rejected(shop):
    shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    r = shop.fire(ep["slug"], "whsec_wrong")
    assert r.status_code == 401 and r.json()["reason"] == "bad_signature"


def test_no_customer_matches(shop):
    shop.person(email="someone@else.example.com")
    ep = shop.endpoint()
    shop.rule(ep["id"])
    r = shop.fire(ep["slug"], ep["secret"])
    assert r.status_code == 404 and r.json()["reason"] == "no_member"


def test_no_rule_matches(shop):
    shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    r = shop.fire(ep["slug"], ep["secret"], payload={"deal": {"status": "Pending", "id": "D-2"}, "lead": {"email": "nick@acme.example.com"}})
    assert r.status_code == 422 and r.json()["reason"] == "no_rule_matched"


def test_rate_limit_is_rejected_with_retry_after(shop):
    m, _ = shop.person()
    assert shop.c.put("/api/automations/settings", json={"notify_cap": 1}).status_code == 200
    ep = shop.endpoint()  # reject_on_limit defaults to True
    shop.rule(ep["id"], match=[{"path": "deal.status", "op": "one_of", "value": ["Approved", "Live"]}])
    assert shop.fire(ep["slug"], ep["secret"]).json()["fired"] is True
    # A second, different notifying change: the cap is spent, so nothing is applied and the caller is told.
    second = {"deal": {"status": "Live", "id": "D-9"}, "lead": {"email": "nick@acme.example.com"}}
    r = shop.fire(ep["slug"], ep["secret"], payload=second)
    assert r.status_code == 429
    body = r.json()
    assert body["reason"] == "rate_limited" and body["applied"] is False and body["retry_after"] > 0
    assert shop.c.get(f"/api/members/{m['id']}").json()["tier"] == "Warming up"  # not moved to Live


def test_downgrade_mode_applies_quietly_over_the_cap(shop):
    m, _ = shop.person()
    shop.c.put("/api/automations/settings", json={"notify_cap": 1})
    ep = shop.endpoint(reject_on_limit=False)
    shop.rule(ep["id"], match=[{"path": "deal.status", "op": "one_of", "value": ["Approved", "Live"]}])
    assert shop.fire(ep["slug"], ep["secret"]).json()["fired"] is True
    second = {"deal": {"status": "Live", "id": "D-9"}, "lead": {"email": "nick@acme.example.com"}}
    r = shop.fire(ep["slug"], ep["secret"], payload=second)
    assert r.status_code == 200
    assert r.json()["reason"] == "rate_limited" and r.json()["applied"] is True and r.json()["fired"] is False
    assert shop.c.get(f"/api/members/{m['id']}").json()["tier"] == "Live"  # data moved, just no buzz


def test_redelivery_is_idempotent(shop):
    m, _ = shop.person()
    ep = shop.endpoint()  # idempotency_path = deal.id
    shop.rule(ep["id"])
    first = shop.fire(ep["slug"], ep["secret"])
    assert first.json()["fired"] is True
    again = shop.fire(ep["slug"], ep["secret"])  # same deal.id -> no second apply
    assert again.status_code == 200 and "already" in again.json()["reason"]


def test_disabled_endpoint_is_refused(shop):
    shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    shop.c.put(f"/api/automations/endpoints/{ep['id']}", json={"name": "CRM", "enabled": False})
    r = shop.fire(ep["slug"], ep["secret"])
    assert r.status_code == 403 and r.json()["reason"] == "endpoint_disabled"


def test_invalid_rule_config_is_refused_on_save(shop):
    shop.person()
    ep = shop.endpoint()
    r = shop.c.post(f"/api/automations/endpoints/{ep['id']}/rules",
                    json={"name": "bad", "config": {"identify": {"path": "lead.email", "by": "email"},
                                                    "notify": True, "message": ""}})
    assert r.status_code == 422


def _provision(c, slug, secret, body):
    return c.post(f"/hook/{slug}/member", content=_dump(body), headers={"Content-Type": "application/json",
                                                                        "Authorization": f"Bearer {secret}"})


def test_provision_creates_member_and_returns_install_link(shop):
    ep = shop.endpoint()
    r = _provision(shop.c, ep["slug"], ep["secret"], {"external_id": "CRM-77", "email": "lead@acme.example.com", "first_name": "Dana"})
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["created"] is True and j["external_id"] == "CRM-77" and f"/join/{j['serial']}" in j["install_url"]
    # The customer now exists on the platform and carries the CRM id.
    found = next(m for m in shop.c.get("/api/members").json() if m["id"] == j["member_id"])
    assert found["name"] == "Dana"


def test_provision_is_idempotent_on_crm_id(shop):
    ep = shop.endpoint()
    first = _provision(shop.c, ep["slug"], ep["secret"], {"external_id": "CRM-9", "email": "a@acme.example.com"}).json()
    again = _provision(shop.c, ep["slug"], ep["secret"], {"external_id": "CRM-9", "email": "a@acme.example.com"})
    assert again.status_code == 200 and again.json()["created"] is False
    assert again.json()["member_id"] == first["member_id"] and again.json()["serial"] == first["serial"]


def test_provisioned_member_is_found_by_a_later_update(shop):
    ep = shop.endpoint()
    prov = _provision(shop.c, ep["slug"], ep["secret"], {"external_id": "CRM-5", "first_name": "Sam"}).json()
    shop.rule(ep["id"], match=[{"path": "deal.status", "op": "equals", "value": "Approved"}],
              identify={"path": "crm.id", "by": "external_id"})
    res = shop.c.post(f"/api/automations/endpoints/{ep['id']}/test",
                      json={"payload": {"deal": {"status": "Approved"}, "crm": {"id": "CRM-5"}}}).json()
    assert res["member"]["id"] == prov["member_id"]


def test_provision_needs_a_key_and_a_good_secret(shop):
    ep = shop.endpoint()
    assert _provision(shop.c, ep["slug"], ep["secret"], {"first_name": "No Key"}).status_code == 422
    assert _provision(shop.c, ep["slug"], "whsec_wrong", {"external_id": "X"}).status_code == 401


def test_analytics_counts_passes_activity_and_webhooks(shop):
    m, _ = shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    shop.fire(ep["slug"], ep["secret"])                                   # fired
    shop.fire(ep["slug"], "whsec_wrong")                                  # bad_signature
    shop.fire(ep["slug"], ep["secret"], payload={"deal": {"status": "Approved", "id": "D-X"},
                                                  "lead": {"email": "nobody@acme.example.com"}})  # no_member

    a = shop.c.get("/api/analytics?preset=monthly").json()
    assert a["preset"] == "monthly"
    assert a["passes"]["active_with_users"] == 1 and a["passes"]["total"] == 1
    assert a["activity"]["notifications"] >= 1 and a["activity"]["updates"] >= 1
    assert a["webhooks"]["received"] == 3 and a["webhooks"]["fired"] == 1
    assert a["webhooks"]["by_reason"].get("sent") == 1
    assert a["webhooks"]["by_reason"].get("bad_signature") == 1
    assert a["webhooks"]["by_reason"].get("no_member") == 1
    assert any(d["webhooks_fired"] >= 1 for d in a["series"])
    assert len(a["series"]) == 30 and a["unit"] == "day"  # empty days are there too
    assert sum(d["updates"] for d in a["series"]) == a["activity"]["updates"]


def test_analytics_compares_today_with_yesterday_at_the_same_time(shop, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.db import SessionLocal
    from app.models import PushJob, Store
    from app.services import analytics
    now = datetime(2026, 12, 28, 10, 30, tzinfo=timezone.utc)  # 12:30 in Johannesburg
    monkeypatch.setattr(analytics, "utcnow", lambda: now)
    with SessionLocal() as db:
        store = db.query(Store).filter_by(name="Acme").one().id
        db.query(PushJob).delete()
        for hours in (1, 2, 12, 25, 26, 20):  # 12h ago is 00:30 today there; 20h ago is later than now yesterday
            db.add(PushJob(store_id=store, member_ids=[], created_at=now - timedelta(hours=hours)))
        db.commit()
    a = shop.c.get("/api/analytics?preset=weekly&tz=Africa/Johannesburg").json()
    assert a["activity"]["trend"]["updates"] == {"today": 3, "yesterday": 2, "change": 50}
    assert a["activity"]["trend"]["notifications"]["change"] is None  # nothing to compare with
    assert [(d["at"], d["updates"]) for d in a["series"]][-3:] == [("2026-12-26", 0), ("2026-12-27", 3), ("2026-12-28", 3)]
    hours = shop.c.get("/api/analytics?preset=daily&tz=Africa/Johannesburg").json()
    assert hours["unit"] == "hour" and len(hours["series"]) == 25 and sum(h["updates"] for h in hours["series"]) == 4
    assert shop.c.get("/api/analytics?tz=Nowhere/Land").status_code == 422


def test_a_provisioned_customer_is_not_a_fired_webhook(shop):
    ep = shop.endpoint()
    _provision(shop.c, ep["slug"], ep["secret"], {"external_id": "CRM-1"})
    w = shop.c.get("/api/analytics").json()["webhooks"]
    assert w["fired"] == 0 and w["by_reason"] == {"provisioned": 1}


def test_analytics_custom_range_needs_dates(shop):
    assert shop.c.get("/api/analytics?preset=custom").status_code == 422
    assert shop.c.get("/api/analytics?preset=custom&start=2026-12-01&end=2026-11-01").status_code == 422
    assert shop.c.get("/api/analytics?preset=custom&start=2026-12-01&end=2026-12-28").status_code == 200


def test_test_fire_is_a_dry_run(shop):
    m, _ = shop.person()
    ep = shop.endpoint()
    shop.rule(ep["id"])
    r = shop.c.post(f"/api/automations/endpoints/{ep['id']}/test", json={"payload": APPROVED})
    assert r.status_code == 200
    body = r.json()
    assert body["matched_rule"] == "deal" and body["member"]["id"] == m["id"]
    assert body["change"]["level"] == "Warming up" and body["would_fire"] is True
    # Nothing was sent or changed.
    assert shop.c.get(f"/api/members/{m['id']}").json()["tier"] == "Provisioning"


def test_the_form_gets_the_live_pass_and_the_test_reads_like_the_real_message(shop):
    cat = shop.c.get("/api/automations").json()["catalog"]
    assert cat["design"]["program_name"] == "Deal status" and list(cat["design"]["tier_thresholds"]) == cat["levels"]
    ep = shop.endpoint()
    shop.rule(ep["id"])
    shop.person(saved=False)
    r = shop.c.post(f"/api/automations/endpoints/{ep['id']}/test", json={"payload": APPROVED}).json()
    assert r["message"] == "Hi Nick, your deal is Warming up"
    assert r["on_phone"] is False and r["would_fire"] is False  # nothing to notify until they add it
    shop.person("ann@acme.example.com", "Ann")
    r = shop.c.post(f"/api/automations/endpoints/{ep['id']}/test",
                    json={"payload": {**APPROVED, "lead": {"email": "ann@acme.example.com"}}}).json()
    assert r["on_phone"] and r["would_fire"]


def test_true_and_false_match_the_way_json_writes_them():
    from app.services.automations import RuleConfig, matches, render
    cfg = RuleConfig.model_validate({"match": [{"path": "deal.won", "op": "equals", "value": "true"}],
                                     "identify": {"path": "id"}, "notify": False, "change": {"kind": "add", "value": 1}})
    assert matches(cfg, {"deal": {"won": True}}) and not matches(cfg, {"deal": {"won": False}})
    assert render("{{deal.won}}", {"deal": {"won": True}}) == "true"
