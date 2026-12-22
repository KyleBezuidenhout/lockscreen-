import hashlib
import io
import json
import subprocess
import zipfile
from email.utils import format_datetime

from app.security import apple_auth_token
from app.services import wallet
from tests.conftest import FakeApns

PTI = "pass.test.wallet"


def unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_pkpass_is_signed_and_manifest_matches(client, member, apple_env, tmp_path):
    r = client.get(f"/join/{member['serial_number']}/apple.pkpass")
    assert r.status_code == 200 and r.headers["content-type"] == "application/vnd.apple.pkpass"
    files = unzip(r.content)
    for required in ("pass.json", "manifest.json", "signature", "icon.png", "icon@2x.png", "logo.png"):
        assert required in files
    manifest = json.loads(files["manifest.json"])
    for name, digest in manifest.items():
        assert hashlib.sha1(files[name]).hexdigest() == digest
    assert set(manifest) == set(files) - {"manifest.json", "signature"}

    p = json.loads(files["pass.json"])
    assert p["serialNumber"] == member["serial_number"] and p["passTypeIdentifier"] == PTI
    assert p["teamIdentifier"] == "TEAMID1234"
    assert p["webServiceURL"] == "https://tunnel.example.test/apple"
    assert p["authenticationToken"] == apple_auth_token(member["serial_number"]) and len(p["authenticationToken"]) >= 16
    assert p["storeCard"]["primaryFields"][0]["value"] == 0

    # Verify the detached PKCS#7 signature over manifest.json chains to the (test) WWDR cert.
    (tmp_path / "manifest.json").write_bytes(files["manifest.json"])
    (tmp_path / "signature").write_bytes(files["signature"])
    out = subprocess.run(["openssl", "smime", "-verify", "-binary", "-inform", "DER", "-in", "signature",
                          "-content", "manifest.json", "-CAfile", str(apple_env / "ca.pem"), "-purpose", "any",
                          "-out", "/dev/null"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_auth_tokens_and_serials_are_unique(client, apple_env):
    a = client.post("/api/members", json={"email": "a@example.com"}).json()
    b = client.post("/api/members", json={"email": "b@example.com"}).json()
    assert a["serial_number"] != b["serial_number"]
    assert apple_auth_token(a["serial_number"]) != apple_auth_token(b["serial_number"])


def test_web_service_register_update_fetch_unregister(client, member, apple_env):
    serial, mid = member["serial_number"], member["id"]
    auth = {"Authorization": f"ApplePass {apple_auth_token(serial)}"}
    client.get(f"/join/{serial}/apple.pkpass")  # issues the pass
    reg = f"/apple/v1/devices/DEVICE-A/registrations/{PTI}/{serial}"

    assert client.post(reg, json={"pushToken": "tok-a"}, headers={"Authorization": "ApplePass wrong"}).status_code == 401
    assert client.post(reg, json={"pushToken": "tok-a"}, headers=auth).status_code == 201
    assert client.post(reg, json={"pushToken": "tok-a2"}, headers=auth).status_code == 200  # token refresh
    # a second device for the same member
    assert client.post(f"/apple/v1/devices/DEVICE-B/registrations/{PTI}/{serial}", json={"pushToken": "tok-b"},
                       headers=auth).status_code == 201
    assert client.get(f"/api/members/{mid}").json()["passes"]["apple"]["registered_devices"] == 2

    first = client.get(f"/apple/v1/devices/DEVICE-A/registrations/{PTI}")
    assert first.status_code == 200 and first.json()["serialNumbers"] == [serial]
    tag = first.json()["lastUpdated"]
    assert client.get(f"/apple/v1/devices/DEVICE-A/registrations/{PTI}?passesUpdatedSince={tag}").status_code == 204

    # Earn points and push: APNs gets one empty push per device; the tag moves forward.
    fake = FakeApns()
    wallet._apns_client = fake
    client.post(f"/api/members/{mid}/orders", json={"external_order_id": "o-1", "total": 25})
    job = client.post("/api/push", json={"member_ids": [mid]}).json()
    status = client.get(f"/api/push/{job['job_id']}").json()
    assert status["status"] == "done"
    assert sorted(fake.sent) == ["tok-a2", "tok-b"]
    pushes = [e for e in status["events"] if e["action"] == "apns_push"]
    assert len(pushes) == 2 and all(e["outcome"] == "confirmed" for e in pushes)

    changed = client.get(f"/apple/v1/devices/DEVICE-A/registrations/{PTI}?passesUpdatedSince={tag}")
    assert changed.status_code == 200 and changed.json()["serialNumbers"] == [serial]

    # Device fetches the pass: gets the new balance, and that is what marks it confirmed.
    got = client.get(f"/apple/v1/passes/{PTI}/{serial}", headers=auth)
    assert got.status_code == 200
    assert json.loads(unzip(got.content)["pass.json"])["storeCard"]["primaryFields"][0]["value"] == 25
    detail = client.get(f"/api/members/{mid}").json()
    assert detail["passes"]["apple"]["confirmed_balance"] == 25
    assert client.get(f"/apple/v1/passes/{PTI}/{serial}", headers=auth | {
        "If-Modified-Since": got.headers["last-modified"]}).status_code == 304
    assert client.get(f"/apple/v1/passes/{PTI}/{serial}").status_code == 401

    assert client.delete(reg, headers=auth).status_code == 200
    assert client.get(f"/api/members/{mid}").json()["passes"]["apple"]["registered_devices"] == 1
    assert client.get(f"/apple/v1/devices/DEVICE-A/registrations/{PTI}").status_code == 404


def test_apns_failure_is_not_reported_as_delivered(client, member, apple_env):
    serial, mid = member["serial_number"], member["id"]
    auth = {"Authorization": f"ApplePass {apple_auth_token(serial)}"}
    client.get(f"/join/{serial}/apple.pkpass")
    client.post(f"/apple/v1/devices/D1/registrations/{PTI}/{serial}", json={"pushToken": "dead"}, headers=auth)
    wallet._apns_client = FakeApns(status=410, reason="Unregistered")
    job = client.post("/api/push", json={"member_ids": [mid]}).json()
    evs = client.get(f"/api/push/{job['job_id']}").json()["events"]
    push = [e for e in evs if e["action"] == "apns_push"]
    assert len(push) == 1 and push[0]["outcome"] == "failed"
    assert not any(e["outcome"] == "confirmed" for e in evs if e["platform"] == "apple")
    assert client.get(f"/api/members/{mid}").json()["passes"]["apple"]["registered_devices"] == 0


def test_push_tokens_and_device_ids_not_stored_in_clear(client, member, apple_env):
    from sqlalchemy import text

    from app.db import engine
    serial = member["serial_number"]
    client.get(f"/join/{serial}/apple.pkpass")
    client.post(f"/apple/v1/devices/RAW-DEVICE-ID/registrations/{PTI}/{serial}", json={"pushToken": "RAW-TOKEN"},
                headers={"Authorization": f"ApplePass {apple_auth_token(serial)}"})
    with engine.connect() as c:
        row = c.execute(text("select device_library_hash, push_token_enc from apple_devices")).one()
    assert "RAW-DEVICE-ID" not in row[0] and "RAW-TOKEN" not in row[1]


def test_last_modified_header_format(client, member, apple_env):
    from datetime import datetime, timezone
    assert format_datetime(datetime(2026, 1, 2, tzinfo=timezone.utc), usegmt=True).endswith("GMT")


def test_relevant_date_and_locations_ride_on_the_pass_without_a_push(client, member, apple_env):
    """Passive lock-screen surfaces: both land in pass.json, and neither sends an APNs notification."""
    def pass_json() -> dict:
        r = client.get(f"/join/{member['serial_number']}/apple.pkpass")
        assert r.status_code == 200
        return json.loads(unzip(r.content)["pass.json"])

    p = pass_json()
    assert "relevantDate" not in p and "locations" not in p  # off until configured

    t = client.get("/api/studio").json()["design"]
    t |= {"pass_locations": [{"latitude": -26.2041, "longitude": 28.0473, "relevantText": "Pop in"}],
          "pass_max_distance": 500}
    assert client.put("/api/studio/draft", json=t).status_code == 200
    assert client.post("/api/studio/publish").status_code == 200

    r = client.post("/api/push", json={"member_ids": [member["id"]],
                                       "relevant_date": "2026-12-24T09:00:00+02:00"})
    assert r.status_code == 202

    p = pass_json()
    # Stored as TIMESTAMPTZ, so it comes back as the same instant normalised to UTC.
    assert p["relevantDate"] == "2026-12-24T07:00:00+00:00"
    assert p["locations"] == [{"latitude": -26.2041, "longitude": 28.0473, "relevantText": "Pop in"}]
    assert p["maxDistance"] == 500

    # Clearing it removes the field again.
    assert client.post("/api/push", json={"member_ids": [member["id"]],
                                          "clear_relevant_date": True}).status_code == 202
    assert "relevantDate" not in pass_json()
