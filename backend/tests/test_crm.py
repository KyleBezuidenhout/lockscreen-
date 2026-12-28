"""Telling a client's own system who has their pass."""
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import SessionLocal
from app.models import CrmEvent, Member, utcnow
from app.services import crm, fetch
from app.services import walletwallet as ww
from tests.test_walletwallet import add_to_iphone, phone, service  # noqa: F401 - fixtures

URL = "https://n8n.example.com/webhook/abc?key=1"


@pytest.fixture
def inbox(monkeypatch):
    """Their system. `status` is what it answers."""
    box = type("Inbox", (), {"got": [], "headers": [], "status": 200})()

    def post(url, body, headers, client=None):
        if isinstance(box.status, Exception):
            raise box.status
        box.got.append(json.loads(body))
        box.headers.append((url, headers))
        return box.status

    monkeypatch.setattr(fetch, "post_json", post)
    return box


def connect(client, **body):
    r = client.put("/api/automations/crm", json={"url": URL, **body})
    assert r.status_code == 200, r.text
    return r.json()


def view(client):
    return client.get("/api/automations").json()["crm"]


def make_due():
    with SessionLocal() as db:
        db.execute(update(CrmEvent).values(next_at=utcnow() - timedelta(seconds=1)))
        db.commit()


def remove(service):  # noqa: F811
    serial = list(service.passes)[-1]
    service.passes[serial]["devices"] = []
    ww.refresh_serial(serial)


def test_told_once_when_added_and_once_when_removed(client, phone, service, member, inbox):  # noqa: F811
    secret = connect(client)["secret"]
    add_to_iphone(phone, service, member)
    ww.refresh_serial("ww-1")  # the same signal again
    client.post("/api/updates", json={"member_ids": [member["id"]], "key": "key-12345678", "message": "Hello"})
    crm.deliver_due()
    crm.deliver_due()
    assert [(g["event"], g["has_pass"], g["customer"]["email"]) for g in inbox.got] == [("pass.added", True, "test@example.com")]
    url, headers = inbox.headers[0]
    assert url == URL and headers["Authorization"] == f"Bearer {secret}" and headers["Webhook-Id"] == inbox.got[0]["id"]
    remove(service)
    ww.refresh_serial("ww-1")
    crm.deliver_due()
    assert [g["event"] for g in inbox.got] == ["pass.added", "pass.removed"]
    assert "Told the CRM" in json.dumps(client.get(f"/api/members/{member['id']}").json())


def test_making_a_pass_without_adding_it_says_nothing(client, phone, service, member, inbox):  # noqa: F811
    connect(client)
    phone.get(f"/join/{member['serial_number']}/apple.pkpass")
    crm.deliver_due()
    assert inbox.got == []


def test_nothing_is_kept_or_sent_without_a_connection(client, phone, service, member, inbox):  # noqa: F811
    add_to_iphone(phone, service, member)
    crm.deliver_due()
    assert inbox.got == [] and view(client) is None
    with SessionLocal() as db:
        assert db.scalars(select(CrmEvent)).all() == []


def test_people_who_already_had_it_are_sent_only_when_asked(client, phone, service, member, inbox):  # noqa: F811
    add_to_iphone(phone, service, member)
    assert connect(client)["have_pass"] == 1
    ww.refresh_serial("ww-1")
    crm.deliver_due()
    assert inbox.got == []
    client.post("/api/automations/crm/send-all")
    assert client.post("/api/automations/crm/send-all").json() == {"queued": 1}  # a double click sends one
    crm.deliver_due()
    assert [g["event"] for g in inbox.got] == ["pass.added"]
    remove(service)
    crm.deliver_due()
    assert inbox.got[-1]["event"] == "pass.removed"


def test_a_pause_catches_up_afterwards(client, phone, service, member, inbox):  # noqa: F811
    connect(client)
    connect(client, enabled=False)
    add_to_iphone(phone, service, member)
    crm.deliver_due()
    assert inbox.got == []
    connect(client, enabled=True)
    crm.deliver_due()
    assert [g["event"] for g in inbox.got] == ["pass.added"]


def test_retries_then_gives_up_and_can_be_tried_again(client, phone, service, member, inbox):  # noqa: F811
    connect(client)
    add_to_iphone(phone, service, member)
    inbox.status = ValueError("that address could not be reached")
    crm.deliver_due()
    assert view(client) | {"waiting": 1, "failed": 0, "error": "that address could not be reached"} == view(client)
    inbox.status = 200
    crm.deliver_due()
    assert inbox.got == []  # not due yet
    inbox.status = 500
    for _ in crm.RETRY_AFTER:
        make_due()
        crm.deliver_due()
    assert view(client)["failed"] == 1 and "500" in view(client)["error"]
    ids = {g["id"] for g in inbox.got}
    inbox.status = 200
    assert client.post("/api/automations/crm/retry").json() == {"queued": 1}
    crm.deliver_due()
    v = view(client)
    assert v["failed"] == v["waiting"] == 0 and v["error"] == "" and v["last_sent_at"]
    assert {g["id"] for g in inbox.got} == ids and len(ids) == 1  # one id for every try, so they can ignore repeats


def test_only_the_newest_state_is_sent_after_an_outage(client, phone, service, member, inbox):  # noqa: F811
    connect(client)
    inbox.status = 503
    add_to_iphone(phone, service, member)
    crm.deliver_due()
    remove(service)
    inbox.got.clear()
    inbox.status = 200
    make_due()
    crm.deliver_due()
    assert [g["event"] for g in inbox.got] == ["pass.removed"]


def test_the_test_button_and_a_new_secret(client, member, inbox):
    first = connect(client)["secret"]
    assert "secret" not in view(client) and view(client)["url"] == URL
    r = client.post("/api/automations/crm/test").json()
    assert r["ok"] and inbox.got[0]["test"] is True
    inbox.status = 404
    assert "404" in client.post("/api/automations/crm/test").json()["error"]
    assert client.post("/api/automations/crm/secret").json()["secret"] != first
    assert client.delete("/api/automations/crm").json() == {"ok": True} and view(client) is None


@pytest.mark.parametrize("url", ["http://example.com/x", "https://u:p@example.com/x", "https://example.com:8443/x", "nope", "https://[x"])
def test_only_plain_https_addresses(client, url):
    assert client.put("/api/automations/crm", json={"url": url}).status_code == 422


def test_clients_cannot_see_each_others(client, make_client):
    a, b = make_client("a@one.example.com", "One"), make_client("b@two.example.com", "Two")
    connect(a)
    assert view(b) is None and b.post("/api/automations/crm/test").status_code == 404
    connect(b)
    with SessionLocal() as db:
        assert db.scalars(select(Member.crm_has_pass)).all() == []


def test_posting_goes_to_the_checked_address_and_follows_no_redirect(monkeypatch):
    where = {"good.example.com": "93.184.216.34", "inside.example.com": "10.0.0.1"}
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda h, *a, **k: [(0, 0, 0, "", (where[h], 443))])
    asked = []

    def answer(req):
        asked.append((req.url.host, req.headers["host"], req.extensions["sni_hostname"], req.content))
        return httpx.Response(302, headers={"Location": "https://inside.example.com/x"})

    go = lambda host: fetch.post_json(f"https://{host}/x", b"{}", {}, httpx.Client(transport=httpx.MockTransport(answer)))  # noqa: E731
    assert go("good.example.com") == 302
    assert asked == [("93.184.216.34", "good.example.com", "good.example.com", b"{}")]
    with pytest.raises(ValueError, match="not public"):
        go("inside.example.com")
