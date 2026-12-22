"""Invite-only access, client isolation, and the design studio."""
import io
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import auth
from app.config import get_settings
from app.db import SessionLocal
from app.main import admin_app, public_app
from app.models import Invite, LoginSession, PassTemplate, User
from tests.conftest import FakeResp, accept

ISSUER = "3388000000000000000"
PW = "correct-horse-1"


def png(size=(300, 200), color="red"):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def suffix(email):
    with SessionLocal() as db:
        u = db.query(User).filter_by(email=email).one()
        return db.query(PassTemplate).filter_by(store_id=u.store_id).one().google_class_suffix


# ---------------------------------------------------------------- access
def test_every_api_route_needs_a_login(anon):
    open_routes = {"/api/auth/login", "/api/auth/invite", "/api/auth/invite/accept"}
    seen = 0
    for path, ops in anon.get("/openapi.json").json()["paths"].items():
        if not path.startswith("/api/") or path in open_routes:
            continue
        for method in ops:
            url = path.replace("{", "").replace("}", "")
            url = "/".join("1" if p.endswith("_id") else p for p in url.split("/"))
            assert anon.request(method, url).status_code == 401, (method, path)
            seen += 1
    assert seen > 25


def test_api_is_not_on_the_public_app():
    with TestClient(public_app) as c:
        assert c.get("/api/auth/me").status_code == 404
        assert c.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}).status_code == 404


def test_only_an_invited_email_gets_in(client, make_client):
    c = make_client("jo@acme.example.com", "Acme")
    me = c.get("/api/auth/me").json()
    assert me["email"] == "jo@acme.example.com" and me["is_admin"] is False and me["client"]["name"] == "Acme"
    with TestClient(admin_app) as other:
        assert other.post("/api/auth/login", json={"email": "stranger@x.co", "password": PW}).status_code == 401
        assert other.post("/api/auth/login", json={"email": "jo@acme.example.com", "password": "wrong"}).status_code == 401
        assert other.post("/api/auth/login", json={"email": "JO@acme.example.com", "password": PW}).status_code == 200


def test_invite_ignores_an_email_in_the_form(client, anon):
    link = client.post("/api/admin/invites", json={"email": "jo@acme.example.com", "business_name": "Acme"}).json()["link"]
    with TestClient(admin_app) as c:
        assert accept(c, link, email="evil@x.co", is_admin=True).status_code == 200
        me = c.get("/api/auth/me").json()
    assert me["email"] == "jo@acme.example.com" and me["is_admin"] is False


def test_invites_are_single_use_replaceable_revocable_and_expire(client):
    def new(email="a@acme.example.com"):
        return client.post("/api/admin/invites", json={"email": email, "business_name": "Acme"}).json()
    with TestClient(admin_app) as c:
        first, second = new(), new()
        assert accept(c, first["link"]).status_code == 404  # replaced
        assert accept(c, second["link"]).status_code == 200
        assert accept(c, second["link"]).status_code == 404  # used
        revoked = new("b@acme.example.com")
        assert client.delete(f"/api/admin/invites/{revoked['id']}").status_code == 200
        assert accept(c, revoked["link"]).status_code == 404
        old = new("c@acme.example.com")
        with SessionLocal() as db:
            db.get(Invite, old["id"]).expires_at = auth.now() - timedelta(minutes=1)
            db.commit()
        assert accept(c, old["link"]).status_code == 404
    assert client.post("/api/admin/invites", json={"email": "a@acme.example.com", "business_name": "x"}).status_code == 409


def test_clients_cannot_use_admin_routes(make_client):
    c = make_client("jo@acme.example.com", "Acme")
    assert c.get("/api/admin/clients").status_code == 404
    assert c.post("/api/admin/invites", json={"email": "x@y.co", "business_name": "X"}).status_code == 404
    assert c.post("/api/admin/clients/1/open").status_code == 404


def test_admin_rights_follow_admin_email(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "someone-else@platform.example.com")
    get_settings.cache_clear()
    assert client.get("/api/admin/clients").status_code == 401


def test_tokens_and_passwords_are_not_stored_in_clear(client):
    token = client.cookies.get(auth.COOKIE)
    with SessionLocal() as db:
        assert db.query(LoginSession).one().token_hash != token
        assert PW not in db.query(User).one().password_hash


def test_cross_site_writes_are_refused(client):
    body = {"email": "x@y.co", "business_name": "X"}
    assert client.post("/api/admin/invites", json=body, headers={"Origin": "https://evil.test"}).status_code == 403
    assert client.post("/api/admin/invites", json=body, headers={"Origin": "http://localhost:5173"}).status_code == 201


def test_login_is_rate_limited(anon):
    codes = [anon.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_logout_and_password_reset_end_sessions(client, make_client):
    c = make_client("jo@acme.example.com", "Acme")
    cid = c.get("/api/auth/me").json()["client"]["id"]
    link = client.post(f"/api/admin/clients/{cid}/reset-link").json()["link"]
    with TestClient(admin_app) as fresh:
        assert accept(fresh, link, password="a-new-password").status_code == 200
        assert c.get("/api/auth/me").status_code == 401
        assert fresh.post("/api/auth/logout").status_code == 200
        assert fresh.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------- isolation
def test_one_client_cannot_touch_another(client, make_client, google_env):
    a, b = make_client("a@acme.example.com", "Acme"), make_client("b@bolt.example.com", "Bolt")
    for c in (a, b):
        assert c.post("/api/studio/publish").status_code == 200
    m = a.post("/api/members", json={"email": "cust@x.co"}).json()
    job = a.post("/api/push", json={"member_ids": [m["id"]], "message": "hi"}).json()["job_id"]
    asset = a.post("/api/studio/assets/logo", files={"file": ("l.png", png())}).json()["name"]

    assert b.get("/api/members").json() == [] and b.get("/api/events").json()  # b sees only its own publish
    assert all(e["member_id"] is None for e in b.get("/api/events").json())
    mid = m["id"]
    for method, url, body in [
        ("GET", f"/api/members/{mid}", None), ("GET", f"/api/members/{mid}/qr.svg", None),
        ("GET", f"/api/members/{mid}/apple.pkpass", None), ("GET", f"/api/members/{mid}/reconcile", None),
        ("POST", f"/api/members/{mid}/google/save-link", None), ("POST", f"/api/members/{mid}/google/refresh", None),
        ("POST", f"/api/members/{mid}/orders", {"total": 5}),
        ("POST", f"/api/members/{mid}/redeem", {"points": 1, "idempotency_key": "k"}),
        ("POST", "/api/push", {"member_ids": [mid]}), ("GET", f"/api/push/{job}", None),
        ("GET", f"/api/studio/assets/{asset}", None),
    ]:
        assert b.request(method, url, json=body).status_code == 404, url
    d = b.get("/api/studio").json()["design"] | {"logo_asset": asset}
    assert b.put("/api/studio/draft", json=d).status_code == 422
    # The same customer email and order id can exist at both.
    m2 = b.post("/api/members", json={"email": "cust@x.co"})
    assert m2.status_code == 201
    for c, i in ((a, mid), (b, m2.json()["id"])):
        assert c.post(f"/api/members/{i}/orders", json={"external_order_id": "1", "total": 9}).json()["balance"] == 9


def test_each_client_gets_its_own_google_class(make_client, google_env):
    fake = google_env["fake"]
    a, b = make_client("a@acme.example.com", "Acme"), make_client("b@bolt.example.com", "Bolt")
    for c, email, brand in ((a, "a@acme.example.com", "Acme"), (b, "b@bolt.example.com", "Bolt")):
        assert c.post("/api/studio/publish").json()["google"]["live"] is True
        cid = f"{ISSUER}.{suffix(email)}"
        cls = fake.store[f"loyaltyClass/{cid}"]
        assert cls["issuerName"] == brand and suffix(email) in cls["programLogo"]["sourceUri"]["uri"]
        m = c.post("/api/members", json={"email": "cust@x.co"}).json()
        assert c.post(f"/api/members/{m['id']}/google/save-link").status_code == 200
        assert fake.store[f"loyaltyObject/{ISSUER}.{m['serial_number']}"]["classId"] == cid
    assert suffix("a@acme.example.com") != suffix("b@bolt.example.com")
    with TestClient(public_app) as pub:
        assert pub.get(f"/brand/{suffix('a@acme.example.com')}/logo.png").status_code == 200
        assert pub.get("/brand/nope/logo.png").status_code == 404


def test_paused_client_is_locked_out_and_sends_nothing(client, make_client, google_env):
    c = make_client("jo@acme.example.com", "Acme")
    c.post("/api/studio/publish")
    m = c.post("/api/members", json={"email": "cust@x.co"}).json()
    c.post(f"/api/members/{m['id']}/google/save-link")
    cid = c.get("/api/auth/me").json()["client"]["id"]
    client.post(f"/api/admin/clients/{cid}/status", json={"active": False})
    assert c.get("/api/members").status_code == 403
    before = len(google_env["fake"].calls)
    client.post(f"/api/admin/clients/{cid}/open")
    client.post("/api/push", json={"member_ids": [m["id"]], "message": "hi"})
    with TestClient(public_app) as pub:
        assert pub.get(f"/join/{m['serial_number']}").status_code == 404
        assert pub.get(f"/join/{m['serial_number']}/google").status_code == 404
    assert len(google_env["fake"].calls) == before
    client.post(f"/api/admin/clients/{cid}/status", json={"active": True})
    assert c.get("/api/members").status_code == 200


# ---------------------------------------------------------------- setup and studio
def test_setup_is_required_and_needs_consent(make_client):
    c = make_client("jo@acme.example.com", "Acme", onboard=False)
    assert c.get("/api/members").status_code == 409 and c.post("/api/studio/publish").status_code == 409
    body = {"brand_name": "Acme Capital", "website": "acme.example.com", "support_email": "hi@acme.example.com"}
    assert c.put("/api/business", json=body).status_code == 422
    assert c.put("/api/business", json=body | {"consent": True, "website": "javascript://x.y"}).status_code == 422
    r = c.put("/api/business", json=body | {"consent": True})
    assert r.json()["website"] == "https://acme.example.com" and r.json()["onboarded"]
    assert c.get("/api/studio").json()["design"]["brand_name"] == "Acme Capital"
    assert c.get("/api/members").status_code == 200


def test_draft_stays_private_until_published(make_client, google_env):
    fake, c = google_env["fake"], make_client("jo@acme.example.com", "Acme")
    c.post("/api/studio/publish")
    key = f"loyaltyClass/{ISSUER}.{suffix('jo@acme.example.com')}"
    m = c.post("/api/members", json={"email": "cust@x.co", "first_name": "Sam"}).json()
    c.post(f"/api/members/{m['id']}/google/save-link")
    hero = c.post("/api/studio/assets/hero", files={"file": ("h.png", png((2000, 900)))}).json()["name"]
    d = c.get("/api/studio").json()["design"] | {
        "background_color": "#112233", "hero_asset": hero, "show_tier": False,
        "custom_fields": [{"label": "Advisor", "value": "Dana"}]}
    assert c.put("/api/studio/draft", json=d).json()["has_draft"] is True
    c.post("/api/push", json={"member_ids": [m["id"]], "message": "hello"})
    assert fake.store[key]["hexBackgroundColor"] != "#112233"

    notified = len([1 for _, u, _ in fake.calls if u.endswith("/addMessage")])
    s = c.post("/api/studio/publish").json()
    assert s["has_draft"] is False and s["google"]["live"] is True
    cls = fake.store[key]
    assert cls["hexBackgroundColor"] == "#112233" and "/banner.png" in cls["heroImage"]["sourceUri"]["uri"]
    rows = cls["classTemplateInfo"]["cardTemplateOverride"]["cardRowTemplateInfos"]
    assert "custom_0" in str(rows) and "tier" not in str(rows)
    obj = fake.store[f"loyaltyObject/{ISSUER}.{m['serial_number']}"]
    assert {"id": "custom_0", "header": "Advisor", "body": "Dana"} in obj["textModulesData"]  # refreshed
    assert len([1 for _, u, _ in fake.calls if u.endswith("/addMessage")]) == notified  # silently
    with TestClient(public_app) as pub:
        img = Image.open(io.BytesIO(pub.get(f"/brand/{suffix('jo@acme.example.com')}/banner.png").content))
    assert img.size == (1032, 812)

    c.put("/api/studio/draft", json=d | {"hero_asset": None})
    c.post("/api/studio/publish")
    assert fake.store[key]["heroImage"] is None


def test_google_refusal_is_shown_and_can_be_retried(make_client, google_env):
    fake, c = google_env["fake"], make_client("jo@acme.example.com", "Acme")
    fake.fail[("POST", "loyaltyClass")] = FakeResp(400, {"error": {"message": "bad logo"}})
    g = c.post("/api/studio/publish").json()["google"]
    assert g["live"] is False and "bad logo" in g["error"]
    fake.fail.clear()
    g = c.post("/api/studio/publish").json()["google"]
    assert g["live"] is True and g["error"] is None


def test_test_pass_needs_a_published_design(make_client, google_env):
    c = make_client("jo@acme.example.com", "Acme")
    assert c.post("/api/studio/test-pass").status_code == 409
    c.post("/api/studio/publish")
    one, two = (c.post("/api/studio/test-pass").json()["url"] for _ in range(2))
    assert one == two and one.startswith("https://tunnel.example.test/join/")


def test_apple_is_off_until_credentials_exist(make_client, google_env, monkeypatch):
    c = make_client("jo@acme.example.com", "Acme")
    assert c.get("/api/studio").json()["apple"]["available"] is False


def test_uploads_must_be_images(make_client):
    c = make_client("jo@acme.example.com", "Acme")
    assert c.post("/api/studio/assets/logo", files={"file": ("x.png", b"<svg/>")}).status_code == 400
    assert c.post("/api/studio/assets/other", files={"file": ("x.png", png())}).status_code == 404
    assert c.get("/api/studio/assets/..%2F..%2F.env").status_code == 404


@pytest.mark.parametrize("n,shape", [(1, ["oneItem"]), (2, ["twoItems"]), (3, ["threeItems"]),
                                     (4, ["twoItems", "twoItems"]), (5, ["threeItems", "twoItems"]),
                                     (6, ["threeItems", "threeItems"])])
def test_card_rows_never_exceed_two(n, shape):
    from app.services.google_wallet import card_rows
    assert [next(iter(r)) for r in card_rows([str(i) for i in range(n)])] == shape
