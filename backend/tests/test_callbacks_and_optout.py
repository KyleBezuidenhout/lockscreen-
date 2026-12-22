"""Google save/delete callbacks, and the pass's own 'stop updates' link."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.security import apple_auth_token, google_callback_token, suppress_token
from app.services import google_callback
from app.services.google_callback import _length_prefixed
from tests.conftest import FakeApns

ISSUER = "3388000000000000000"
PTI = "pass.test.wallet"
SENDER = "GooglePayPasses"
PROTOCOL = "ECv2SigningOnly"


# ---------------------------------------------------------------- ECv2 envelope fixtures
def _spki(key: ec.EllipticCurvePrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()


def _sign(key: ec.EllipticCurvePrivateKey, payload: bytes) -> str:
    return base64.b64encode(key.sign(payload, ec.ECDSA(hashes.SHA256()))).decode()


class Signer:
    """Stands in for Google: a root key published at the keys URL, plus an intermediate key."""

    def __init__(self, recipient_id: str = ISSUER):
        self.root = ec.generate_private_key(ec.SECP256R1())
        self.intermediate = ec.generate_private_key(ec.SECP256R1())
        self.recipient_id = recipient_id

    def publish(self) -> None:
        google_callback.set_key_cache([{"keyValue": _spki(self.root), "protocolVersion": PROTOCOL}])

    def envelope(self, message: dict, *, sign_with_root: bool = True, key_expiry_ms: int | None = None) -> bytes:
        signed_key = json.dumps({
            "keyValue": _spki(self.intermediate),
            "keyExpiration": str(key_expiry_ms if key_expiry_ms is not None else int(time.time() * 1000) + 86_400_000),
        })
        key_signer = self.root if sign_with_root else ec.generate_private_key(ec.SECP256R1())
        signed_message = json.dumps(message)
        return json.dumps({
            "protocolVersion": PROTOCOL,
            "intermediateSigningKey": {
                "signedKey": signed_key,
                "signatures": [_sign(key_signer, _length_prefixed(SENDER, PROTOCOL, signed_key))],
            },
            "signedMessage": signed_message,
            "signature": _sign(self.intermediate,
                               _length_prefixed(SENDER, self.recipient_id, PROTOCOL, signed_message)),
        }).encode()


def event(serial: str, event_type: str, *, nonce: str = "n-1", exp_ms: int | None = None) -> dict:
    return {
        "classId": f"{ISSUER}.loyalty_v1",
        "objectId": f"{ISSUER}.{serial}",
        "eventType": event_type,
        "expTimeMillis": exp_ms if exp_ms is not None else int(time.time() * 1000) + 600_000,
        "nonce": nonce,
    }


@pytest.fixture
def signer():
    s = Signer()
    s.publish()
    yield s
    google_callback.reset_key_cache()


def cb_url() -> str:
    return f"/google/v1/callback/{google_callback_token()}"


def saved_member(client, member, google_env):
    """Create the Google object so a WalletPass row exists for the callback to find."""
    assert client.post(f"/api/members/{member['id']}/google/save-link").status_code == 200
    return member


# ---------------------------------------------------------------- callbacks
def test_class_carries_the_callback_url(client, member, google_env):
    saved_member(client, member, google_env)
    cls = google_env["fake"].store[f"loyaltyClass/{ISSUER}.loyalty_v1"]
    expected = f"https://tunnel.example.test/google/v1/callback/{google_callback_token()}"
    assert cls["callbackOptions"] == {"url": expected}


def test_del_callback_marks_the_pass_removed(client, member, google_env, signer):
    saved_member(client, member, google_env)
    assert client.get(f"/api/members/{member['id']}").json()["passes"]["google"]["google_has_users"] is False

    r = client.post(cb_url(), content=signer.envelope(event(member["serial_number"], "del")),
                    headers={"Content-Type": "application/json", "User-Agent": "Googlebot"})
    assert r.status_code == 200

    info = client.get(f"/api/members/{member['id']}").json()["passes"]["google"]
    assert info["google_has_users"] is False and info["google_removed_at"] is not None
    evs = client.get(f"/api/events?member_id={member['id']}").json()
    removed = [e for e in evs if e["action"] == "object_removed"]
    assert len(removed) == 1 and "verified" in removed[0]["detail"]


def test_save_callback_marks_the_pass_installed_and_clears_removal(client, member, google_env, signer):
    saved_member(client, member, google_env)
    serial = member["serial_number"]
    client.post(cb_url(), content=signer.envelope(event(serial, "del", nonce="n-del")))
    client.post(cb_url(), content=signer.envelope(event(serial, "save", nonce="n-save")))
    info = client.get(f"/api/members/{member['id']}").json()["passes"]["google"]
    assert info["google_has_users"] is True and info["google_removed_at"] is None


def test_unknown_token_is_404_and_changes_nothing(client, member, google_env, signer):
    saved_member(client, member, google_env)
    r = client.post("/google/v1/callback/not-the-token",
                    content=signer.envelope(event(member["serial_number"], "del")))
    assert r.status_code == 404
    assert client.get(f"/api/members/{member['id']}").json()["passes"]["google"]["google_removed_at"] is None


def test_duplicate_nonce_is_applied_once(client, member, google_env, signer):
    saved_member(client, member, google_env)
    body = signer.envelope(event(member["serial_number"], "del", nonce="same"))
    assert client.post(cb_url(), content=body).status_code == 200
    assert client.post(cb_url(), content=body).status_code == 200
    evs = client.get(f"/api/events?member_id={member['id']}").json()
    assert len([e for e in evs if e["action"] == "object_removed"]) == 1
    assert any("Duplicate callback ignored" in e["detail"] for e in client.get("/api/events").json())


def test_expired_message_is_not_applied(client, member, google_env, signer):
    saved_member(client, member, google_env)
    stale = event(member["serial_number"], "del", exp_ms=int(time.time() * 1000) - 1000)
    assert client.post(cb_url(), content=signer.envelope(stale)).status_code == 200
    assert client.get(f"/api/members/{member['id']}").json()["passes"]["google"]["google_removed_at"] is None


def test_garbage_body_is_rejected(client, google_env):
    assert client.post(cb_url(), content=b"not json").status_code == 400
    assert client.post(cb_url(), content=json.dumps({"signedMessage": "{}"}).encode()).status_code == 400


def test_forged_intermediate_key_fails_verification(client, member, google_env, signer):
    """Signed by a key Google never vouched for: applied while the requirement is off, but the
    event says UNVERIFIED so it is visible before the flag is turned on."""
    saved_member(client, member, google_env)
    body = signer.envelope(event(member["serial_number"], "del"), sign_with_root=False)
    assert client.post(cb_url(), content=body).status_code == 200
    removed = [e for e in client.get("/api/events").json() if e["action"] == "object_removed"]
    assert len(removed) == 1 and "UNVERIFIED" in removed[0]["detail"]


def test_require_signature_rejects_unverified(client, member, google_env, signer, monkeypatch):
    from app.config import get_settings
    saved_member(client, member, google_env)
    monkeypatch.setenv("GOOGLE_CALLBACK_REQUIRE_SIGNATURE", "true")
    get_settings.cache_clear()
    signer.publish()  # cache is keyed off nothing; republish after the settings reset
    body = signer.envelope(event(member["serial_number"], "del"), sign_with_root=False)
    assert client.post(cb_url(), content=body).status_code == 401
    assert client.get(f"/api/members/{member['id']}").json()["passes"]["google"]["google_removed_at"] is None
    # a properly signed one still gets through
    good = signer.envelope(event(member["serial_number"], "del", nonce="n-good"))
    assert client.post(cb_url(), content=good).status_code == 200
    assert client.get(f"/api/members/{member['id']}").json()["passes"]["google"]["google_removed_at"] is not None


def test_expired_intermediate_key_fails_verification(client, member, google_env, signer):
    saved_member(client, member, google_env)
    body = signer.envelope(event(member["serial_number"], "del"),
                           key_expiry_ms=int(time.time() * 1000) - 5000)
    client.post(cb_url(), content=body)
    removed = [e for e in client.get("/api/events").json() if e["action"] == "object_removed"]
    assert len(removed) == 1 and "expired" in removed[0]["detail"]


def test_callback_for_unknown_object_is_accepted_quietly(client, google_env, signer):
    r = client.post(cb_url(), content=signer.envelope(event("no-such-serial", "del")))
    assert r.status_code == 200
    assert any("object we do not have" in e["detail"] for e in client.get("/api/events").json())


# ---------------------------------------------------------------- stop-updates link
def test_stop_link_is_on_both_passes(client, member, google_env, apple_env):
    import io
    import zipfile
    serial = member["serial_number"]
    expected = f"https://tunnel.example.test/stop/{serial}/{suppress_token(serial)}"

    saved_member(client, member, google_env)
    obj = google_env["fake"].store[f"loyaltyObject/{ISSUER}.{serial}"]
    assert obj["linksModuleData"]["uris"][0]["uri"] == expected

    data = client.get(f"/join/{serial}/apple.pkpass").content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        p = json.loads(z.read("pass.json"))
    back = {f["key"]: f for f in p["storeCard"]["backFields"]}
    assert expected in back["notifications"]["attributedValue"]


def test_get_does_not_opt_out_but_post_does(client, member):
    serial = member["serial_number"]
    url = f"/stop/{serial}/{suppress_token(serial)}"
    page = client.get(url)
    assert page.status_code == 200 and "Stop notifications?" in page.text
    assert client.get(f"/api/members/{member['id']}").json()["updates_suppressed"] is False

    done = client.post(url)
    assert done.status_code == 200 and "Notifications stopped" in done.text
    assert client.get(f"/api/members/{member['id']}").json()["updates_suppressed"] is True
    # idempotent, and reversible
    assert client.post(url).status_code == 200
    assert client.post(f"/resume/{serial}/{suppress_token(serial)}").status_code == 200
    assert client.get(f"/api/members/{member['id']}").json()["updates_suppressed"] is False


def test_bad_suppress_token_is_404(client, member):
    assert client.get(f"/stop/{member['serial_number']}/deadbeef").status_code == 404
    assert client.post(f"/stop/{member['serial_number']}/deadbeef").status_code == 404
    assert client.get(f"/api/members/{member['id']}").json()["updates_suppressed"] is False


def test_suppressed_member_gets_no_notification_on_either_platform(client, member, google_env, apple_env):
    serial, mid = member["serial_number"], member["id"]
    fake = google_env["fake"]
    saved_member(client, member, google_env)
    auth = {"Authorization": f"ApplePass {apple_auth_token(serial)}"}
    client.get(f"/join/{serial}/apple.pkpass")
    client.post(f"/apple/v1/devices/DEVICE-A/registrations/{PTI}/{serial}", json={"pushToken": "tok"}, headers=auth)
    from app.services import wallet
    wallet._apns_client = apns = FakeApns()

    client.post(f"/stop/{serial}/{suppress_token(serial)}")
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "S-1", "total": 90})
    job = client.post("/api/push", json={"member_ids": [mid], "message": "Deal approved"}).json()
    evs = client.get(f"/api/push/{job['job_id']}").json()["events"]

    # Nothing interrupted the holder...
    assert apns.sent == []
    assert [b["message"]["messageType"] for _, u, b in fake.calls if u.endswith("/addMessage")] == ["TEXT"]
    skipped = {e["action"] for e in evs if e["outcome"] == "skipped"}
    assert skipped == {"apns_push", "add_message"}
    # ...but the pass data is still correct and still fetchable.
    assert fake.store[f"loyaltyObject/{ISSUER}.{serial}"]["loyaltyPoints"]["balance"] == {"int": 90}
    r = client.get(f"/apple/v1/passes/{PTI}/{serial}", headers=auth)
    assert r.status_code == 200

    # Resuming restores both channels.
    fake.store[f"loyaltyObject/{ISSUER}.{serial}"]["hasUsers"] = True
    client.post(f"/resume/{serial}/{suppress_token(serial)}")
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "S-2", "total": 10})
    client.post("/api/push", json={"member_ids": [mid]})
    assert apns.sent == ["tok"]
    assert fake.calls[-1][2]["message"]["messageType"] == "TEXT_AND_NOTIFY"


def test_callback_and_stop_link_work_on_the_public_app(client, member, google_env, signer):
    """Google and the holder's phone reach the PUBLIC app through the tunnel, not the admin app."""
    from fastapi.testclient import TestClient

    from app.main import public_app
    saved_member(client, member, google_env)
    serial = member["serial_number"]
    with TestClient(public_app) as pub:
        assert pub.post(cb_url(), content=signer.envelope(event(serial, "del"))).status_code == 200
        assert pub.post("/google/v1/callback/wrong").status_code == 404
        assert pub.post(f"/stop/{serial}/{suppress_token(serial)}").status_code == 200
    detail = client.get(f"/api/members/{member['id']}").json()
    assert detail["passes"]["google"]["google_removed_at"] is not None
    assert detail["updates_suppressed"] is True


def test_robots_allows_googlebot():
    from app.main import public_app
    from fastapi.testclient import TestClient
    with TestClient(public_app) as c:
        body = c.get("/robots.txt").text
    assert "User-agent: Googlebot" in body and body.rstrip().endswith("Disallow:")
