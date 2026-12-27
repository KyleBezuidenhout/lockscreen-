"""The shared demo link: our address only, the right wallet per phone, nothing dead when the source fails."""
import json

import pytest
import requests

from app.config import get_settings
from app.routers import public
from tests.test_install_routing import ANDROID, INSTAGRAM, IPHONE, WINDOWS

APPLE = "https://vendor.example/p/1/apple.pkpass"
GOOGLE = "https://pay.google.com/gp/v/save/abc"


@pytest.fixture
def demo(client, monkeypatch):
    monkeypatch.setenv("DEMO_PASSES", json.dumps({"acme": {"title": "Acme", "text": "Demo", "apple": APPLE, "google": GOOGLE}}))
    get_settings.cache_clear()
    return client


class Reply:
    def __init__(self, content=b"PK\x03\x04pass", status=200):
        self.content, self.status = content, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))


def test_each_device_gets_its_own_button_and_never_the_vendor(demo):
    for ua, wants, lacks in [(IPHONE, "/go/acme/apple.pkpass", "/go/acme/google"),
                             (ANDROID, "/go/acme/google", "/go/acme/apple.pkpass"),
                             (WINDOWS, "<svg", "/go/acme/google"), (INSTAGRAM, "Open in Safari", "/go/acme/apple.pkpass")]:
        body = demo.get("/go/acme", headers={"User-Agent": ua}).text
        assert wants in body and lacks not in body
        assert "vendor.example" not in body and "Meetautom8" in body


def test_apple_file_is_passed_through_not_redirected(demo, monkeypatch):
    asked = []
    monkeypatch.setattr(public.requests, "get", lambda u, timeout: asked.append(u) or Reply())
    r = demo.get("/go/acme/apple.pkpass", follow_redirects=False)
    assert r.status_code == 200 and r.content == b"PK\x03\x04pass" and asked == [APPLE]
    assert r.headers["content-type"] == "application/vnd.apple.pkpass"


@pytest.mark.parametrize("reply", [Reply(status=500), Reply(content=b"<html>gone</html>")])
def test_a_failing_source_is_a_clear_error_not_a_broken_file(demo, monkeypatch, reply):
    monkeypatch.setattr(public.requests, "get", lambda u, timeout: reply)
    r = demo.get("/go/acme/apple.pkpass")
    assert r.status_code == 502 and "vendor" not in r.text


def test_google_goes_straight_to_google_and_unknown_names_404(demo):
    assert demo.get("/go/acme/google", follow_redirects=False).headers["location"] == GOOGLE
    for path in ("", "/apple.pkpass", "/google"):
        assert demo.get("/go/nope" + path).status_code == 404
