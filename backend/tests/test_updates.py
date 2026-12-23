"""The Update window: progress, wording, and Google's limits."""
import uuid

import pytest

from app.db import SessionLocal
from app.models import DeliveryEvent, Member, PushJob
from app.services.updates import _luhn
from tests.conftest import FakeResp

STEPS = {"Provisioning": 0, "Warming up": 25, "Connecting": 90, "Live": 100}


@pytest.fixture
def shop(make_client, google_env):
    """A published 0 to 100% pass and one customer who has it on their phone."""
    c, fake = make_client("up@acme.example.com", "Acme"), google_env["fake"]
    d = c.get("/api/studio").json()["design"]
    d |= {"program_name": "Setup status", "tier_label": "Status", "tier_thresholds": STEPS}
    d["layout"]["rows"] = [[{"id": "a", "type": "level"}, {"id": "b", "type": "text", "label": "Setup", "value": "{points}%"}]]
    c.put("/api/studio/draft", json=d)
    c.post("/api/studio/publish")

    def person(name="Nick", saved=True):
        m = c.post("/api/members", json={"first_name": name}).json()
        c.post(f"/api/members/{m['id']}/google/save-link")
        key = next(k for k in fake.store if k.endswith(m["serial_number"]))
        if saved:
            fake.store[key]["hasUsers"] = True
            c.post(f"/api/members/{m['id']}/google/refresh")
        return m["id"], fake.store[key]

    def send(ids, **body):
        return c.post("/api/updates", json={"key": str(uuid.uuid4()), "member_ids": ids, "message": "Hi {first_name}"} | body)

    def ask(ids, **body):
        return c.post("/api/updates/preview", json={"member_ids": ids, "message": "Hi {first_name}"} | body).json()

    return type("Shop", (), {"c": c, "fake": fake, "person": staticmethod(person), "send": staticmethod(send), "ask": staticmethod(ask)})


def level(name):
    return {"kind": "level", "level": name}


def outcome(shop, r):
    assert r.status_code == 202, r.text
    return [x["google"] for x in shop.c.get(f"/api/push/{r.json()['job_id']}").json()["summary"]["results"]]


def errors(got):
    return " | ".join(c["message"] for c in got["checks"] if c["level"] == "error")


def warns(got):
    return " | ".join(c["message"] for c in got["checks"] if c["level"] == "warn")


def test_one_step_moves_someone_and_tells_them(shop):
    mid, obj = shop.person()
    body = {"change": level("Warming up"), "title": "{first_name}, good news", "message": "You are now {level}, {points}% done",
            "link": {"label": "See more & more", "url": "https://example.com/a?b=1&c=2"}}
    got = shop.ask([mid], **body)
    assert got["sample"] == {"name": "Nick", "title": "Nick, good news", "message": "You are now Warming up, 25% done", "link": "See more & more"}
    assert got["people"][0]["after"] == {"points": 25, "level": "Warming up"} and got["checks"] == []
    assert outcome(shop, shop.send([mid], **body)) == [{"updated": True, "notified": True, "has_users": True, "why": ""}]
    msg = obj["messages"][-1]
    assert msg["header"] == "Nick, good news" and msg["messageType"] == "TEXT_AND_NOTIFY"
    assert msg["body"] == 'You are now Warming up, 25% done\n<a href="https://example.com/a?b=1&amp;c=2">See more &amp; more</a>'
    assert next(m["body"] for m in obj["textModulesData"] if m["id"] == "b") == "25%"
    assert shop.c.get(f"/api/members/{mid}/reconcile").json()["ok"]


def test_progress_can_go_back_be_set_and_never_loses_ground_by_accident(shop):
    mid, _ = shop.person()
    now = lambda: (lambda m: (m["points_balance"], m["tier"]))(shop.c.get(f"/api/members/{mid}").json())
    shop.send([mid], change={"kind": "set", "value": 67})
    assert now() == (67, "Warming up")
    assert "already there" in warns(shop.ask([mid], change=level("Warming up")))
    shop.send([mid], change=level("Warming up"))
    assert now() == (67, "Warming up")  # not pulled back to 25
    assert "over 100%" in errors(shop.ask([mid], change={"kind": "add", "value": 40}))
    assert shop.send([mid], change={"kind": "add", "value": 40}).status_code == 422 and now() == (67, "Warming up")
    assert "backwards" in warns(shop.ask([mid], change=level("Provisioning")))
    shop.send([mid], change=level("Provisioning"))
    assert now() == (0, "Provisioning") and shop.c.get(f"/api/members/{mid}/reconcile").json()["ok"]


def test_moving_a_level_keeps_points_someone_has_spent(shop):
    mid, _ = shop.person()
    shop.send([mid], change={"kind": "set", "value": 60})
    shop.c.post(f"/api/members/{mid}/redeem", json={"points": 20, "idempotency_key": "r1"})
    shop.send([mid], change=level("Connecting"))
    with SessionLocal() as db:
        m = db.get(Member, mid)
        assert (m.points_balance, m.lifetime_points) == (70, 90)


def test_the_fourth_notification_in_a_day_is_never_asked_for(shop):
    mid, obj = shop.person()
    for i in range(3):
        assert outcome(shop, shop.send([mid], message=f"Update {i}"))[0]["notified"]
        assert ("last notification" in warns(shop.ask([mid], message="x"))) == (i == 1)
    got = shop.ask([mid], message="Update 4")
    assert got["counts"] == {"limit": 1} and "3 a day" in warns(got)
    r = outcome(shop, shop.send([mid], message="Update 4"))[0]
    assert (r["notified"], r["why"]) == (False, "limit")
    assert [m["messageType"] for m in obj["messages"]] == ["TEXT_AND_NOTIFY"] * 3 + ["TEXT"]
    with SessionLocal() as db:  # a day later
        for e in db.query(DeliveryEvent).filter_by(action="add_message_notify"):
            e.created_at = e.created_at.replace(year=2020)
        db.commit()
    assert shop.ask([mid], message="x")["counts"] == {"notify": 1}


def test_google_refusing_anyway_still_puts_the_message_on_the_pass(shop):
    mid, obj = shop.person()
    real = shop.fake.request

    def refuse(method, url, json=None, timeout=None):
        if url.endswith("/addMessage") and json["message"]["messageType"] == "TEXT_AND_NOTIFY":
            return FakeResp(429, {"error": {"message": "QuotaExceededException"}})
        return real(method, url, json, timeout)
    shop.fake.request = refuse
    r = outcome(shop, shop.send([mid]))[0]
    assert (r["notified"], r["why"]) == (False, "limit") and obj["messages"][-1]["messageType"] == "TEXT"


def test_a_full_pass_makes_room(shop):
    mid, obj = shop.person()
    for i in range(12):
        assert outcome(shop, shop.send([mid], message=f"Note {i}", notify=False))[0]["why"] == "quiet"
    assert [m["body"] for m in obj["messages"]] == [f"Note {i}" for i in range(2, 12)]


def test_people_without_the_pass_or_who_opted_out_cost_no_notification(shop):
    a, obj_a = shop.person("Ann", saved=False)
    b, obj_b = shop.person("Bob")
    with SessionLocal() as db:
        db.get(Member, b).updates_suppressed_at = db.get(Member, b).created_at
        db.commit()
    got = shop.ask([a, b])
    assert got["counts"] == {"not_saved": 1, "off": 1} and "Ann" in warns(got) and "Bob" in warns(got)
    assert [r["why"] for r in outcome(shop, shop.send([a, b]))] == ["not_saved", "off"]
    assert [o["messages"][-1]["messageType"] for o in (obj_a, obj_b)] == ["TEXT", "TEXT"]


@pytest.mark.parametrize("body,says", [
    ({"message": ""}, "Write the message"),
    ({"message": "", "notify": False}, "Nothing to send"),
    ({"message": "Hi {nmae}"}, "{nmae}"),
    ({"message": "Hi {name"}, "{name"),
    ({"message": "<b>Hi</b>"}, "< and >"),
    ({"message": "Card 4111 1111 1111 1111"}, "sensitive"),
    ({"message": "SSN 123-45-6789"}, "sensitive"),
    ({"link": {"label": "", "url": "https://example.com"}}, "a name"),
    ({"link": {"label": "Go", "url": "http://example.com"}}, "https"),
    ({"link": {"label": "Go", "url": "javascript:alert(1)"}}, "web address"),
    ({"change": level("Nope")}, "Pick a level"),
])
def test_what_google_would_refuse_is_stopped_here(shop, body, says):
    mid, obj = shop.person()
    assert says in errors(shop.ask([mid], **body))
    r = shop.send([mid], **body)
    assert r.status_code == 422 and "messages" not in obj


def test_spammy_or_unrelated_wording_gets_a_warning_not_a_block(shop):
    mid, _ = shop.person()
    assert "spam" in warns(shop.ask([mid], message="BUY NOW TODAY ONLY"))
    assert "spam" in warns(shop.ask([mid], message="Hello!!"))
    assert "not on your pass" in warns(shop.ask([mid], link={"label": "Go", "url": "https://other.test.com"}))
    assert warns(shop.ask([mid], link={"label": "Go", "url": "https://www.example.com/x"})) == ""
    assert warns(shop.ask([mid], message="Your order 1234567890123 is ready")) == ""
    shop.send([mid], message="Same again")
    assert "exact message" in warns(shop.ask([mid], message="Same again"))
    assert _luhn("4111111111111111") and not _luhn("4111111111111112")


def test_a_double_click_sends_once(shop):
    mid, obj = shop.person()
    body = {"key": "same-key-123", "member_ids": [mid], "message": "Hi", "change": {"kind": "add", "value": 10}}
    a, b = shop.c.post("/api/updates", json=body), shop.c.post("/api/updates", json=body)
    assert a.json() == b.json() and len(obj["messages"]) == 1
    assert shop.c.get(f"/api/members/{mid}").json()["points_balance"] == 10


def test_messages_are_saved_per_client(shop, make_client):
    c, other = shop.c, make_client("o@bolt.example.com", "Bolt")
    c.post("/api/updates/saved", json={"name": "Warm", "message": "One"})
    got = c.post("/api/updates/saved", json={"name": "Warm", "message": "Two", "title": "T"}).json()
    assert [(s["name"], s["message"], s["title"]) for s in got] == [("Warm", "Two", "T")]
    assert other.get("/api/updates").json()["saved"] == []
    assert other.delete(f"/api/updates/saved/{got[0]['id']}").status_code == 404
    mid, _ = shop.person()
    assert other.post("/api/updates/preview", json={"member_ids": [mid]}).status_code == 404
    assert other.post("/api/updates", json={"key": "k" * 10, "member_ids": [mid], "message": "x"}).status_code == 404
    assert c.delete(f"/api/updates/saved/{got[0]['id']}").json() == []


def test_setup_describes_the_published_pass(shop):
    s = shop.c.get("/api/updates").json()
    assert s["title"] == "Setup status" and s["percent"] and s["levels"][1] == {"name": "Warming up", "points": 25}


def test_names_cannot_smuggle_in_a_link(shop):
    mid, obj = shop.person('<a href="https://evil.example">Win</a>')
    shop.send([mid], message="Hi {name}")
    assert "<" not in obj["messages"][-1]["body"]
    with SessionLocal() as db:
        assert db.query(PushJob).filter(PushJob.key.is_not(None)).count() == 1


# ---------------------------------------------------------------- publishing: silent or with a notification
def redesign(shop, name="Inbox health"):
    d = shop.c.get("/api/studio").json()["design"] | {"program_name": name}
    assert shop.c.put("/api/studio/draft", json=d).status_code == 200


def publish(shop, key=None, **words):
    words = {"message": "Your pass was updated"} | words
    return shop.c.post("/api/studio/publish", json={"notify": {"key": key or str(uuid.uuid4())} | words})


def notified(obj):
    return [m["body"] for m in obj.get("messages", []) if m.get("messageType", "").upper() == "TEXT_AND_NOTIFY"]


def test_publishing_silently_tells_nobody(shop):
    _, obj = shop.person()
    redesign(shop)
    r = shop.c.post("/api/studio/publish", json={"notify": None}).json()
    assert r["job_id"] is None and not obj.get("messages")


def test_publishing_with_a_notification_reaches_everyone_who_has_the_pass_once(shop):
    _, nick = shop.person()
    _, ana = shop.person("Ana")
    _, away = shop.person("Olivia", saved=False)
    redesign(shop)
    key = str(uuid.uuid4())
    r = publish(shop, key, message="Hi {first_name}, take a look").json()
    results = shop.c.get(f"/api/push/{r['job_id']}").json()["summary"]["results"]
    assert len(results) == 2 and all(x["google"]["notified"] for x in results)
    assert notified(nick) == ["Hi Nick, take a look"] and notified(ana) == ["Hi Ana, take a look"]
    assert nick["messages"][0]["header"] == "Inbox health"  # the new design's title, not the old one
    assert not away.get("messages")
    again = publish(shop, key, message="Hi {first_name}, take a look").json()
    assert again["job_id"] == r["job_id"] and again["version"] == r["version"] and len(notified(nick)) == 1


def test_a_message_that_cannot_go_out_stops_the_publish(shop):
    redesign(shop)
    before = shop.c.get("/api/studio").json()
    assert "nobody to notify" in publish(shop).json()["detail"]
    shop.person()
    assert publish(shop, message="").status_code == 422 and publish(shop, message="Hi {nope}").status_code == 422
    after = shop.c.get("/api/studio").json()
    assert after["version"] == before["version"] and after["has_draft"]


def test_the_publish_preview_uses_the_draft_and_changes_nothing(shop):
    ask = lambda **b: shop.c.post("/api/studio/publish/preview", json=b).json()  # noqa: E731
    redesign(shop)
    assert ask()["people"] == 0
    shop.person()
    before = shop.c.get("/api/studio").json()
    got = ask(message="Hi {first_name}")
    assert (got["people"], got["notify"], got["checks"]) == (1, 1, [])
    assert got["sample"]["title"] == "Inbox health" and got["sample"]["message"] == "Hi Nick"
    assert shop.c.get("/api/studio").json() == before


def test_publishing_respects_the_daily_limit_and_opt_outs(shop):
    mid, obj = shop.person()
    for i in range(3):
        shop.send([mid], message=f"Note {i}")
    redesign(shop)
    assert shop.c.post("/api/studio/publish/preview", json={"message": "x"}).json()["notify"] == 0
    r = publish(shop).json()
    assert shop.c.get(f"/api/push/{r['job_id']}").json()["summary"]["results"][0]["google"]["why"] == "limit"
    assert len(notified(obj)) == 3
