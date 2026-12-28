"""Every pass through the wallet service: one pass for both phones, nothing lost silently, no vendor name shown."""
import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.main import public_app
from app.models import DeliveryEvent, WalletPass
from app.services import walletwallet as ww
from tests.test_install_routing import ANDROID, IPHONE

SECRET = "whsec_" + base64.b64encode(b"test-secret").decode()


class Reply:
    def __init__(self, status, body=None, content=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.content = content if content is not None else json.dumps(body).encode()

    def json(self):
        if self._body is None:
            raise ValueError
        return self._body


class FakeService:
    """Holds passes the way the real one does. `fail` maps (method, part of the path) to replies used up in order."""

    def __init__(self):
        self.passes, self.calls, self.fail, self.garble, self.n = {}, [], {}, False, 0

    def request(self, method, url, json=None, timeout=None, headers=None):
        path = url.removeprefix(ww.API)
        self.calls.append((method, path, json))
        for (m, part), replies in self.fail.items():
            if m == method and part in path and replies:
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply
        if path == "/api/auth/usage":
            return Reply(200, {"remaining": 900})
        if path.startswith("/p/"):
            return Reply(200, content=b"PK\x03\x04" + path.split("/")[2].encode())
        if method == "POST":
            self.n += 1
            serial = f"ww-{self.n}"
            self.passes[serial] = {"body": dict(json), "devices": [], "googleSaves": 0}
            return Reply(200, {"serialNumber": serial})
        serial = path.split("/")[3]
        p = self.passes.get(serial)
        if p is None:
            return Reply(404, {"error": "Pass not found"})
        if method == "PUT":
            kept = {"notification": p["body"]["notification"]} if "notification" in p["body"] else {}
            p["body"] = kept | json
            return Reply(200, {"serialNumber": serial, "unchanged": False})
        if path.endswith("/body"):
            return Reply(200, {"body": p["body"] | ({"primaryFields": [{"value": "wrong"}]} if self.garble else {})})
        return Reply(200, {"devices": p["devices"], "googleSaves": p["googleSaves"],
                           "googleSaveUrl": f"https://pay.google.com/gp/v/save/{serial}"})

    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "PUT")]


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("WALLETWALLET_API_KEY", "ww_live_test")
    monkeypatch.setenv("WALLETWALLET_WEBHOOK_SECRET", SECRET)
    get_settings.cache_clear()
    fake = FakeService()
    ww._client = ww.Client("ww_live_test", http=fake)
    monkeypatch.setattr(ww.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def phone():
    with TestClient(public_app, follow_redirects=False) as c:
        yield c


def add_to_iphone(phone, service, member):
    r = phone.get(f"/join/{member['serial_number']}/apple.pkpass")
    assert r.status_code == 200, r.text
    serial = list(service.passes)[-1]
    service.passes[serial]["devices"] = [{"deviceLibId": "d1"}]
    ww.refresh_serial(serial)
    return service.passes[serial]


def send(client, member, **body):
    r = client.post("/api/updates", json={"member_ids": [member["id"]], "key": f"key-{time.time_ns()}", **body})
    assert r.status_code == 202, r.text
    job = client.get(f"/api/push/{r.json()['job_id']}").json()
    return job["summary"]["results"][0]


def test_both_phones_share_one_pass(client, phone, service, member):
    s = member["serial_number"]
    for ua, wants in ((IPHONE, f"/join/{s}/apple.pkpass"), (ANDROID, f"/join/{s}/google")):
        page = phone.get(f"/join/{s}", headers={"User-Agent": ua}).text
        assert wants in page and "walletwallet" not in page.lower()
    apple, google = phone.get(f"/join/{s}/apple.pkpass"), phone.get(f"/join/{s}/google")
    assert apple.content == b"PK\x03\x04ww-1" and google.headers["location"].endswith("/ww-1")
    assert [c[0] for c in service.writes()] == ["POST", "PUT"] and len(service.passes) == 1


def test_the_pass_reads_like_the_studio(client, phone, service, member):
    body = add_to_iphone(phone, service, member)["body"]
    t = client.get("/api/studio").json()["design"]
    assert body["primaryFields"] == [{"label": "", "value": t["program_name"]}]
    assert body["organizationName"] == t["brand_name"] and body["color"] == t["background_color"]
    assert "Test User" in [f["value"] for f in body["secondaryFields"] + body["headerFields"]]
    assert body["backFields"][-1]["value"].startswith("https://tunnel.example.test/stop/")
    assert not any("changeMessage" in f for f in body["primaryFields"] + body["secondaryFields"] + body["backFields"])


def test_notify_silent_and_repeat(client, phone, service, member):
    held = add_to_iphone(phone, service, member)
    r = send(client, member, message="Hello {first_name}", change={"kind": "add", "value": 25})
    assert r["google"]["notified"] and held["body"]["notification"] == "Hello Test"
    assert "25" in json.dumps(held["body"]["secondaryFields"])
    # silent: the new words are inside the pass, and the notification is left as it was
    r = send(client, member, message="Quiet words", notify=False)
    assert r["google"]["updated"] and not r["google"]["notified"]
    assert held["body"]["notification"] == "Hello Test" and held["body"]["backFields"][0]["value"] == "Quiet words"
    r = send(client, member, message="Hello {first_name}")
    assert r["google"]["why"] == "repeat" and not r["google"]["notified"]
    plan = client.post("/api/updates/preview", json={"member_ids": [member["id"]], "message": "Hello {first_name}"}).json()
    assert any("already have" in c["message"] for c in plan["checks"])


def test_title_and_link_go_in_the_one_line(client, phone, service, member):
    held = add_to_iphone(phone, service, member)
    r = send(client, member, title="Order", message="It shipped", link={"label": "Track", "url": "example.com/t"})
    assert r["google"]["notified"] and held["body"]["notification"] == "Order: It shipped\nTrack: https://example.com/t"
    plan = client.post("/api/updates/preview", json={"member_ids": [member["id"]], "message": "a " * 140}).json()
    assert any(c["level"] == "error" and "256" in c["message"] for c in plan["checks"])


def test_someone_who_turned_notifications_off_is_not_notified(client, phone, service, member):
    held = add_to_iphone(phone, service, member)
    link = held["body"]["backFields"][-1]["value"].removeprefix("https://tunnel.example.test")
    assert phone.post(link).status_code == 200
    r = send(client, member, message="News")
    assert r["google"]["why"] == "off" and "notification" not in held["body"]


def test_three_a_day(client, phone, service, member):
    add_to_iphone(phone, service, member)
    assert [send(client, member, message=f"m{i}")["google"]["why"] for i in range(4)] == ["", "", "", "limit"]


def test_nobody_without_a_pass_costs_an_operation(client, service, member):
    r = send(client, member, change={"kind": "add", "value": 5}, notify=False)
    assert r["google"]["why"] == "not_saved" and not service.writes()


@pytest.mark.parametrize("reply,says", [
    (Reply(500, {"error": "Internal server error"}), "Internal server error"), (Reply(403, None, b"<html>"), "error 403"),
    (Reply(429, {"reason": "monthly_limit"}), "used up"), (ww.requests.ConnectionError("x"), "could not reach")])
def test_a_failed_update_is_reported_never_claimed(client, phone, service, member, reply, says):
    add_to_iphone(phone, service, member)
    service.fail[("PUT", "/api/passes")] = [reply]
    r = send(client, member, message="Hi")
    assert says in r["error"] and not r["google"]["updated"] and not r["google"]["notified"]
    with SessionLocal() as db:
        assert db.scalar(select(DeliveryEvent).where(DeliveryEvent.outcome == "failed", DeliveryEvent.action == "sync"))
    assert send(client, member, message="Hi")["google"]["notified"]  # and the same message can be tried again


def test_waits_out_the_minute_limit(client, phone, service, member):
    add_to_iphone(phone, service, member)
    service.fail[("PUT", "/api/passes")] = [Reply(429, {"reason": "rate_limited"}, headers={"Retry-After": "2"})] * 2
    assert send(client, member, message="Hi")["google"]["notified"]


def test_accepted_but_different_is_a_failure(client, phone, service, member):
    add_to_iphone(phone, service, member)
    service.garble = True
    r = send(client, member, message="Hi")
    assert "primaryFields" in r["error"] and not r["google"]["notified"]


def test_a_pass_removed_there_is_made_again_only_for_someone_adding_it(client, phone, service, member):
    add_to_iphone(phone, service, member)
    service.passes.clear()
    assert send(client, member, message="Hi")["error"] and not service.passes
    assert phone.get(f"/join/{member['serial_number']}/apple.pkpass").status_code == 200 and len(service.passes) == 1


def test_publish_updates_every_pass_and_old_google_passes_do_not_count(client, phone, service, member):
    with SessionLocal() as db:
        other = client.post("/api/members", json={"first_name": "Old"}).json()
        db.add(WalletPass(member_id=other["id"], platform="google", identifier="g.1", google_has_users=True))
        db.commit()
    held = add_to_iphone(phone, service, member)
    d = client.get("/api/studio").json()["design"] | {"program_name": "New title"}
    assert client.put("/api/studio/draft", json=d).status_code == 200
    assert client.post("/api/studio/publish/preview", json={}).json()["people"] == 1
    r = client.post("/api/studio/publish", json={"notify": {"message": "New look", "key": "publish-key-1"}})
    assert r.status_code == 200 and r.json()["google"]["live"], r.text
    assert held["body"]["primaryFields"][0]["value"] == "New title" and held["body"]["notification"] == "New look"
    assert len(service.passes) == 1


def test_publish_says_when_the_connection_is_down(client, service):
    service.fail[("GET", "/usage")] = [Reply(401, {"error": "Invalid API key"})]
    d = client.get("/api/studio").json()["design"] | {"program_name": "X"}
    client.put("/api/studio/draft", json=d)
    s = client.post("/api/studio/publish").json()
    assert not s["google"]["live"] and "refused our key" in s["google"]["error"]


def test_what_will_not_show_is_said_before_publishing(client, service):
    d = client.get("/api/studio").json()["design"]
    d["layout"]["text"] = [{"id": f"t{i}", "type": "text", "label": "A", "value": "b"} for i in range(8)]
    checks = client.put("/api/studio/draft", json=d).json()["checks"]
    assert any(c["level"] == "error" and "holds 8 details" in c["message"] for c in checks)


def test_test_pass_opens_on_either_phone(client, phone, service):
    url = client.post("/api/studio/test-pass").json()["url"].removeprefix("https://tunnel.example.test")
    assert phone.get(url, headers={"User-Agent": IPHONE}).content.startswith(b"PK")
    assert phone.get(url, headers={"User-Agent": ANDROID}).headers["location"].startswith("https://pay.google.com/")
    client.post("/api/studio/test-pass")
    assert len(service.passes) == 1


def signed(raw, ident="e1", at=None, secret=SECRET):
    at = str(int(at or time.time()))
    mac = hmac.new(base64.b64decode(secret[6:]), f"{ident}.{at}.".encode() + raw, hashlib.sha256).digest()
    return {"webhook-id": ident, "webhook-timestamp": at, "webhook-signature": "v1," + base64.b64encode(mac).decode()}


def test_install_events_are_checked_and_then_read_back(client, phone, service, member):
    phone.get(f"/join/{member['serial_number']}/google")
    service.passes["ww-1"]["googleSaves"] = 1
    raw = json.dumps({"type": "pass.installed", "data": {"serialNumber": "ww-1"}}).encode()
    for bad in ({}, signed(raw, at=time.time() - 900), signed(raw, secret="whsec_" + base64.b64encode(b"no").decode())):
        assert phone.post("/wallet/v1/events", content=raw, headers=bad).status_code == 404
    assert client.get("/api/members").json()[0]["saved"] is False
    assert phone.post("/wallet/v1/events", content=raw, headers=signed(raw)).status_code == 200
    assert client.get("/api/members").json()[0]["saved"] is True
    service.passes["ww-1"]["googleSaves"] = 0
    raw = raw.replace(b"installed", b"removed")
    phone.post("/wallet/v1/events", content=raw, headers=signed(raw))
    seen = client.get(f"/api/members/{member['id']}").json()["passes"]["google"]
    assert seen["google_removed_at"] and not seen["google_has_users"]


def test_clients_never_see_the_vendor(client, phone, service, member):
    add_to_iphone(phone, service, member)
    service.fail[("PUT", "/api/passes")] = [Reply(400, {"error": "WalletWallet says no"})]
    send(client, member, message="Hi")
    for path in (f"/api/members/{member['id']}", "/api/events", "/api/studio", "/api/status"):
        assert "walletwallet" not in client.get(path).text.lower()
