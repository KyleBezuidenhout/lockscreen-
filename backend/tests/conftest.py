import os
import subprocess
import json
from pathlib import Path

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL",
                                            "postgresql+psycopg://wallet:wallet@127.0.0.1:55441/wallet_test")
os.environ["APP_SECRET_KEY"] = "test-secret-" + "x" * 40
os.environ["ADMIN_EMAIL"] = "admin@platform.example.com"
os.environ["APP_BASE_URL"] = "http://localhost:5173"
os.environ["PUBLIC_BASE_URL"] = "https://tunnel.example.test"
# Settings falls back to backend/.env for anything missing from the environment, so popping these
# is not enough: a developer's real (or placeholder) .env would leak into the run. Setting them
# empty wins over the file and reads as "not configured".
for k in ("GOOGLE_ISSUER_ID", "GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_SERVICE_ACCOUNT_JSON", "TRUST_REAL_IP", "WEB_DIR", "GOOGLE_CLASS_SUFFIX", "GOOGLE_PROGRAM_LOGO_URL",
          "GOOGLE_CALLBACKS_ENABLED", "GOOGLE_CALLBACK_REQUIRE_SIGNATURE", "GOOGLE_CALLBACK_RECIPIENT_ID",
          "APPLE_PASS_TYPE_ID", "APPLE_TEAM_ID", "APPLE_PASS_P12_PATH", "APPLE_PASS_P12_PASSWORD",
          "APPLE_PASS_CERT_PATH", "APPLE_PASS_KEY_PATH", "APPLE_PASS_KEY_PASSWORD", "APPLE_WWDR_CERT_PATH",
          "ASC_ISSUER_ID", "ASC_KEY_ID", "ASC_PRIVATE_KEY_PATH"):
    os.environ[k] = "false" if k == "TRUST_REAL_IP" else ""
os.environ["GOOGLE_CLASS_SUFFIX"] = "loyalty_v1"
os.environ["GOOGLE_CALLBACKS_ENABLED"] = "true"
os.environ["GOOGLE_CALLBACK_REQUIRE_SIGNATURE"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app import auth  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import admin_app, init_db  # noqa: E402
from app.services import push, wallet  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    get_settings.cache_clear()
    Base.metadata.drop_all(engine)
    init_db()
    auth.reset_throttle()
    push.RUN_INLINE = True
    wallet.reset_clients()
    yield
    wallet.reset_clients()
    get_settings.cache_clear()


def accept(c, link, **body):
    token = link.rsplit("/", 1)[1]
    return c.post("/api/auth/invite/accept", json={"token": token, "name": "N", "password": "correct-horse-1", **body})


@pytest.fixture
def anon():
    with TestClient(admin_app) as c:
        yield c


@pytest.fixture
def client(anon):
    """Signed in as the platform admin, working inside the first store."""
    with SessionLocal() as db:
        _, link = auth.issue_invite(db, "admin", "admin@platform.example.com")
    assert accept(anon, link).status_code == 200
    assert anon.post("/api/admin/clients/1/open").status_code == 200
    return anon


@pytest.fixture
def make_client(client):
    """Invite a business and return a browser signed in as it."""
    made = []

    def make(email, business, onboard=True):
        r = client.post("/api/admin/invites", json={"email": email, "business_name": business})
        assert r.status_code == 201, r.text
        c = TestClient(admin_app)
        made.append(c)
        assert accept(c, r.json()["link"]).status_code == 200
        if onboard:
            r = c.put("/api/business", json={"brand_name": business, "website": "example.com",
                                             "support_email": email, "consent": True})
            assert r.status_code == 200, r.text
        return c

    yield make
    for c in made:
        c.close()


@pytest.fixture
def member(client):
    r = client.post("/api/members", json={"email": "test@example.com", "first_name": "Test", "last_name": "User"})
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- Apple test PKI
@pytest.fixture
def apple_env(tmp_path, monkeypatch):
    """A throwaway CA standing in for Apple WWDR, and a leaf 'pass type' cert signed by it."""
    d = tmp_path / "pki"
    d.mkdir()

    def run(*args):
        subprocess.run(args, cwd=d, check=True, capture_output=True)

    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
        "-days", "2", "-subj", "/CN=Test WWDR")
    run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "pass.key", "-out", "pass.csr",
        "-subj", "/UID=pass.test.wallet/CN=Pass Type ID: pass.test.wallet")
    run("openssl", "x509", "-req", "-in", "pass.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
        "-out", "pass.pem", "-days", "2")
    monkeypatch.setenv("APPLE_PASS_TYPE_ID", "pass.test.wallet")
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAMID1234")
    monkeypatch.setenv("APPLE_PASS_CERT_PATH", str(d / "pass.pem"))
    monkeypatch.setenv("APPLE_PASS_KEY_PATH", str(d / "pass.key"))
    monkeypatch.setenv("APPLE_WWDR_CERT_PATH", str(d / "ca.pem"))
    get_settings.cache_clear()
    return d


class FakeApns:
    def __init__(self, status=200, reason=""):
        self.sent, self.status, self.reason = [], status, reason

    def send_pass_update(self, token):
        from app.services.apns import ApnsResult
        self.sent.append(token)
        return ApnsResult(self.status == 200, self.status, self.reason, "apns-id-1")


# ---------------------------------------------------------------- Google fakes
class FakeResp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}
        self.content = json.dumps(self._body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakeGoogle:
    """In-memory Wallet Objects API. `fail` maps (method, url-substring) -> FakeResp to inject errors."""

    def __init__(self):
        self.store, self.calls, self.fail = {}, [], {}

    def request(self, method, url, json=None, timeout=None):
        self.calls.append((method, url, json))
        for (m, frag), resp in list(self.fail.items()):
            if m == method and frag in url:
                return resp
        path = url.split("/walletobjects/v1/")[1]
        if path.endswith("/addMessage"):
            held = self.store.get(path.removesuffix("/addMessage"), {}).setdefault("messages", [])
            if len(held) >= 10:
                return FakeResp(400, {"error": {"message": "too many messages"}})
            held.append(json["message"])
            return FakeResp(200, {"resource": {}})
        parts = path.split("/")
        if method == "GET":
            return FakeResp(200, self.store[path]) if path in self.store else FakeResp(404, {"error": {"message": "nf"}})
        if method == "POST":
            key = f"{parts[0]}/{json['id']}"
            if key in self.store:
                return FakeResp(409, {"error": {"message": "exists"}})
            self.store[key] = dict(json, hasUsers=False)
            return FakeResp(200, self.store[key])
        if method == "PATCH":
            self.store[path].update(json)
            return FakeResp(200, self.store[path])
        raise AssertionError(method)


@pytest.fixture
def google_env(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    sa = tmp_path / "sa.json"
    sa.write_text(json.dumps({"type": "service_account", "client_email": "wallet@test.iam.gserviceaccount.com",
                              "private_key": pem}))
    monkeypatch.setenv("GOOGLE_ISSUER_ID", "3388000000000000000")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_FILE", str(sa))
    get_settings.cache_clear()
    fake = FakeGoogle()
    from app.services.google_wallet import GoogleWalletClient
    wallet._google_client = GoogleWalletClient(session=fake)
    return {"fake": fake, "public_key": key.public_key()}
