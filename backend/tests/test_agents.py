"""Connecting an agent and what it may do, through the real HTTP endpoints an MCP client uses."""
import base64
import hashlib
import io
import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import auth
from app.agents import oauth
from app.db import SessionLocal
from app.main import public_app
from app.models import AgentAccess, AgentToken, Member, PushJob, WalletPass
from app.services import fetch

BASE = "https://tunnel.example.test"
BACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


@pytest.fixture
def pub():
    oauth.reset()
    with TestClient(public_app, base_url=BASE) as c:
        yield c


def register(pub, redirect=BACK, **more):
    return pub.post("/register", json={"client_name": "Claude", "redirect_uris": [redirect],
                                       "token_endpoint_auth_method": "none", **more})


def ask(pub, client_id, redirect=BACK, **more):
    return pub.get("/authorize", follow_redirects=False, params={
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "code_challenge": CHALLENGE,
        "code_challenge_method": "S256", "state": "s1", "scope": "passes offline_access", "resource": f"{BASE}/mcp",
        **more})


def request_id(r):
    assert r.status_code == 302 and "/#/connect/" in r.headers["location"], r.headers
    return r.headers["location"].rsplit("/", 1)[1]


def trade(pub, client_id, code, **more):
    return pub.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                    "redirect_uri": BACK, "code_verifier": VERIFIER, "resource": f"{BASE}/mcp", **more})


def refresh(pub, client_id, token):
    return pub.post("/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})


class Agent:
    def __init__(self, pub, client_id, tokens):
        self.pub, self.client_id, self.tokens = pub, client_id, tokens

    def rpc(self, method, params=None):
        return self.pub.post("/mcp", headers={"Authorization": f"Bearer {self.tokens['access_token']}",
                                              "Accept": "application/json, text/event-stream"},
                             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    def raw(self, tool, /, **args):
        r = self.rpc("tools/call", {"name": tool, "arguments": args})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    def __call__(self, tool, /, **args):
        out = self.raw(tool, **args)
        assert not out.get("isError"), out["content"][0]["text"]
        text = out["content"][0]["text"]
        return json.loads(text) if text[:1] in "[{" else text

    def refused(self, tool, /, **args):
        out = self.raw(tool, **args)
        assert out["isError"]
        return out["content"][0]["text"]


def connect(pub, browser, store_id=1, **may):
    client_id = register(pub).json()["client_id"]
    rid = request_id(ask(pub, client_id))
    r = browser.post(f"/api/agents/requests/{rid}/approve", json={"store_id": store_id, **may})
    assert r.status_code == 200, r.text
    back = urlparse(r.json()["redirect"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == BACK and parse_qs(back.query)["state"] == ["s1"]
    t = trade(pub, client_id, parse_qs(back.query)["code"][0])
    assert t.status_code == 200, t.text
    return Agent(pub, client_id, t.json())


# ---------------------------------------------------------------- signing in
def test_strangers_are_told_where_to_sign_in(pub):
    r = pub.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    where = f"{BASE}/.well-known/oauth-protected-resource/mcp"
    assert r.status_code == 401 and f'resource_metadata="{where}"' in r.headers["www-authenticate"]
    about = pub.get(where).json()
    assert about["resource"] == f"{BASE}/mcp" and about["authorization_servers"] == [BASE]
    server = pub.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == BASE and server["code_challenge_methods_supported"] == ["S256"]
    assert "none" in server["token_endpoint_auth_methods_supported"] and server["registration_endpoint"]


def test_connect_and_list_tools(client, pub):
    a = connect(pub, client)
    tools = {t["name"]: t for t in a.rpc("tools/list").json()["result"]["tools"]}
    assert len(tools) == 14 and tools["get_design"]["annotations"]["readOnlyHint"]
    assert tools["send_update"]["annotations"]["destructiveHint"]
    assert tools["wallet_analytics"]["annotations"]["readOnlyHint"]
    listed = client.get("/api/agents").json()
    assert listed["url"] == f"{BASE}/mcp"
    assert [(c["name"], c["host"], c["can_publish"], c["can_notify"]) for c in listed["connections"]] == [
        ("Claude", "claude.ai", False, False)]
    with SessionLocal() as db:  # nothing usable is stored
        assert a.tokens["access_token"] not in {t.token_hash for t in db.query(AgentToken)}


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "javascript://x/%0aalert(1)", "http://evil.example.com/cb",
                                 "data:text/html,x", "https://user@evil.example.com/cb"])
def test_unsafe_return_addresses_are_refused(pub, bad):
    assert register(pub, bad).status_code == 400


def test_return_address_must_be_the_registered_one(pub):
    cid = register(pub).json()["client_id"]
    r = ask(pub, cid, "https://evil.example.com/cb")
    assert r.status_code == 400 and "location" not in r.headers


def test_local_apps_may_change_port(pub):
    cid = register(pub, "http://localhost:3118/callback").json()["client_id"]
    request_id(ask(pub, cid, "http://localhost:9999/callback"))
    assert ask(pub, cid, "http://localhost:9999/other").status_code == 400
    assert ask(pub, cid, "http://127.0.0.1:9999/callback").status_code == 400


def test_other_resources_are_refused(pub):
    r = ask(pub, register(pub).json()["client_id"], resource="https://other.example.com/mcp")
    assert "error=invalid_target" in r.headers["location"]


def test_approval_needs_a_signed_in_person_and_the_same_site(client, pub, anon):
    rid = request_id(ask(pub, register(pub).json()["client_id"]))
    stranger = TestClient(client.app)
    assert stranger.get(f"/api/agents/requests/{rid}").status_code == 401
    r = client.post(f"/api/agents/requests/{rid}/approve", json={"store_id": 1}, headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403


def test_codes_work_once_and_only_with_the_right_proof(client, pub):
    cid = register(pub).json()["client_id"]
    rid = request_id(ask(pub, cid))
    to = client.post(f"/api/agents/requests/{rid}/approve", json={"store_id": 1}).json()["redirect"]
    code = parse_qs(urlparse(to).query)["code"][0]
    assert client.post(f"/api/agents/requests/{rid}/approve", json={"store_id": 1}).status_code == 404
    assert trade(pub, register(pub).json()["client_id"], code).status_code == 400
    assert trade(pub, cid, code, code_verifier="w" * 64).status_code == 400
    assert trade(pub, cid, code).status_code == 200
    assert trade(pub, cid, code).json()["error"] == "invalid_grant"


def test_saying_no(client, pub):
    rid = request_id(ask(pub, register(pub).json()["client_id"]))
    assert "error=access_denied" in client.post(f"/api/agents/requests/{rid}/deny").json()["redirect"]
    assert client.get(f"/api/agents/requests/{rid}").status_code == 404


def test_requests_expire(client, pub, monkeypatch):
    rid = request_id(ask(pub, register(pub).json()["client_id"]))
    later = time.time() + 601
    monkeypatch.setattr(oauth.time, "time", lambda: later)
    assert client.post(f"/api/agents/requests/{rid}/approve", json={"store_id": 1}).status_code == 404


def test_refresh_gives_new_tokens_and_retires_the_old(client, pub):
    a = connect(pub, client)
    first = a.tokens["refresh_token"]
    r = refresh(pub, a.client_id, first)
    assert r.status_code == 200 and r.json()["refresh_token"] != first
    with SessionLocal() as db:
        old = db.get(AgentToken, auth.digest(first))
        assert old.expires_at <= auth.now() + timedelta(seconds=60)
        old.expires_at = auth.now() - timedelta(seconds=1)
        db.commit()
    assert refresh(pub, a.client_id, first).json()["error"] == "invalid_grant"
    assert refresh(pub, register(pub).json()["client_id"], r.json()["refresh_token"]).json()["error"] == "invalid_grant"


def test_expired_and_swapped_tokens_do_not_work(client, pub):
    a = connect(pub, client)
    a.tokens["access_token"], keep = a.tokens["refresh_token"], a.tokens["access_token"]
    assert a.rpc("tools/list").status_code == 401
    a.tokens["access_token"] = keep
    with SessionLocal() as db:
        db.get(AgentToken, auth.digest(keep)).expires_at = auth.now() - timedelta(seconds=1)
        db.commit()
    assert a.rpc("tools/list").status_code == 401


def test_disconnect_pause_and_new_password_stop_an_agent(client, make_client, pub):
    shop = make_client("a@shop.example.com", "Shop")
    sid = next(c["id"] for c in client.get("/api/admin/clients").json()["clients"] if c["name"] == "Shop")
    a = connect(pub, shop, sid)
    assert a("get_design")["business"] == "Shop"
    client.post(f"/api/admin/clients/{sid}/status", json={"active": False})
    assert a.rpc("tools/list").status_code == 401
    client.post(f"/api/admin/clients/{sid}/status", json={"active": True})
    assert a.rpc("tools/list").status_code == 200
    link = client.post(f"/api/admin/clients/{sid}/reset-link").json()["link"]
    client.post("/api/auth/invite/accept", json={"token": link.rsplit("/", 1)[1], "password": "another-horse-2"})
    assert a.rpc("tools/list").status_code == 401 and refresh(pub, a.client_id, a.tokens["refresh_token"]).status_code == 400


def test_disconnecting(client, pub):
    a = connect(pub, client)
    cid = client.get("/api/agents").json()["connections"][0]["id"]
    assert client.delete(f"/api/agents/{cid}").json()["connections"] == []
    assert a.rpc("tools/list").status_code == 401 and refresh(pub, a.client_id, a.tokens["refresh_token"]).status_code == 400


def test_clients_only_connect_and_manage_their_own(client, make_client, pub):
    one, two = make_client("1@x.example.com", "One"), make_client("2@x.example.com", "Two")
    rid = request_id(ask(pub, register(pub).json()["client_id"]))
    seen = one.get(f"/api/agents/requests/{rid}").json()
    assert [c["name"] for c in seen["clients"]] == ["One"] and seen["host"] == "claude.ai"
    assert one.post(f"/api/agents/requests/{rid}/approve", json={"store_id": 1}).status_code == 404
    a = connect(pub, one, seen["clients"][0]["id"])
    a("edit_design", changes={"pass_title": "Only One"})
    assert two.get("/api/studio").json()["design"]["program_name"] != "Only One"
    cid = one.get("/api/agents").json()["connections"][0]["id"]
    assert two.get("/api/agents").json()["connections"] == []
    assert two.delete(f"/api/agents/{cid}").status_code == 404
    assert two.put(f"/api/agents/{cid}", json={"can_publish": True}).status_code == 404


def test_the_studio_api_does_not_accept_agent_tokens(client, pub):
    a = connect(pub, client)
    r = TestClient(client.app).get("/api/studio", headers={"Authorization": f"Bearer {a.tokens['access_token']}"})
    assert r.status_code == 401


# ---------------------------------------------------------------- designing
def png(size=(1200, 900), color="#c04020"):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def test_design_with_pictures(client, pub):
    a = connect(pub, client)
    pic = a("add_image", base64_data=base64.b64encode(png()).decode())
    out = a.raw("edit_design", changes={
        "pass_title": "Gold club", "background_color": "#0B1F4B", "points_label": "Stars", "levels": {"New": 0, "Gold": 100},
        "layout": {"rows": [[{"type": "points"}, {"type": "text", "label": "Hello", "value": "{first_name}"}]],
                   "banner": {"asset": pic["name"]}, "button": {"label": "Book a call", "value": "example.com"},
                   "code": {"caption": "Scan me"}, "text": None}})
    said = json.loads(out["content"][0]["text"])
    assert out["content"][1]["mimeType"] == "image/png"
    assert Image.open(io.BytesIO(base64.b64decode(out["content"][1]["data"]))).width == 1400
    assert said["must_fix_before_publishing"] == [] and said["status"].startswith("draft")
    d = client.get("/api/studio").json()["design"]
    assert (d["program_name"], d["background_color"], d["balance_label"]) == ("Gold club", "#0b1f4b", "Stars")
    assert d["layout"]["code"] == {"type": "QR_CODE", "content": "", "caption": "Scan me"}
    kept = d["layout"]["rows"]
    again = a("edit_design", changes={"layout": {"banner": None}})["design"]["layout"]
    assert again["banner"] is None and again["rows"] == kept and again["button"]["label"] == "Book a call"
    assert pic["name"] in [i["name"] for i in a("list_images")]


def test_bad_edits_explain_themselves_and_change_nothing(client, pub):
    a = connect(pub, client)
    before = client.get("/api/studio").json()["design"]
    assert "#rrggbb" in a.refused("edit_design", changes={"background_color": "navy"})
    assert "Upload that image again" in a.refused("edit_design", changes={"logo": "s99-logo-aaaaaaaaaaaa.png"})
    assert "font" in a.refused("edit_design", changes={"font": "Arial"})
    four = [[{"type": "name", "label": "N"}]] * 4
    assert "rows" in a.refused("edit_design", changes={"layout": {"rows": four}})
    assert client.get("/api/studio").json()["design"] == before


def test_the_persons_own_draft_is_kept(client, pub):
    d = client.get("/api/studio").json()["design"] | {"program_name": "Mine, unfinished"}
    client.put("/api/studio/draft", json=d)
    a = connect(pub, client)
    a("edit_design", changes={"pass_title": "Agent 1"})
    a("edit_design", changes={"pass_title": "Agent 2"})
    listed = a("list_designs")["passes"]
    assert [p["title"] for p in listed if p["kind"] == "old draft"] == ["Mine, unfinished"]
    a("open_design", kind="pass", id=next(p["id"] for p in listed if p["title"] == "Mine, unfinished"))
    assert client.get("/api/studio").json()["design"] == d


def test_templates(client, pub):
    a = connect(pub, client)
    a("edit_design", changes={"pass_title": "Base"})
    a("save_template", name="Start here")
    assert "already have" in a.refused("save_template", name="Start here")
    a("edit_design", changes={"pass_title": "Other"})
    tid = a("list_designs")["templates"][0]["id"]
    assert a("open_design", kind="template", id=tid)["design"]["pass_title"] == "Base"


# ---------------------------------------------------------------- the two switches
def test_switches_apply_at_once(client, pub, google_env):
    a = connect(pub, client)
    a("edit_design", changes={"pass_title": "New look"})
    for tool, args in (("prepare_publish", {}), ("publish", {"how": "silent", "confirmation": "1-a-b"}), ("list_customers", {}), ("preview_update", {"update": {"member_ids": [1], "message": "x"}}),
                       ("send_update", {"update": {"member_ids": [1], "message": "x"}, "confirmation": "1-a-b"})):
        assert "switched off" in a.refused(tool, **args)
    cid = client.get("/api/agents").json()["connections"][0]["id"]
    client.put(f"/api/agents/{cid}", json={"can_publish": True, "can_notify": False})
    assert "switched off" in a.refused("prepare_publish", message="Hello")
    asked = a("prepare_publish")
    assert [o["available"] for o in asked["options"]] == [True, False]
    out = a("publish", how="silent", confirmation=asked["confirmation"])
    assert out["on_google"] and out["google_check"]["confirmed"]
    assert client.get("/api/studio").json()["design"]["program_name"] == "New look"
    assert "switched off" in a.refused("list_customers")
    client.put(f"/api/agents/{cid}", json={"can_publish": False, "can_notify": False})
    assert "switched off" in a.refused("prepare_publish")


def test_a_design_with_errors_is_not_published(client, pub, google_env):
    a = connect(pub, client, can_publish=True)
    a("edit_design", changes={"layout": {"button": {"label": "Go", "value": ""}}})
    assert "needs a web address" in a.refused("prepare_publish")


def test_test_pass(client, pub, google_env):
    assert connect(pub, client)("test_on_phone").startswith(f"{BASE}/t/1-")


def test_notify_needs_a_preview_of_the_same_thing(client, pub, google_env, member):
    client.post("/api/studio/publish")
    assert client.get(f"/join/{member['serial_number']}/google", follow_redirects=False).status_code == 302
    with SessionLocal() as db:
        db.query(WalletPass).filter_by(member_id=member["id"]).one().google_has_users = True
        db.commit()
    for path, held in google_env["fake"].store.items():
        held["hasUsers"] = "Object/" in path
    a = connect(pub, client, can_notify=True)
    who = a("list_customers", search="tes use")["customers"]
    assert [(c["name"], c["has_pass"]) for c in who] == [("Test User", True)] and "email" not in who[0]
    update = {"member_ids": [who[0]["id"]], "message": "Hi {first_name}", "change": {"kind": "add", "value": 5}}
    seen = a("preview_update", update=update)
    assert seen["example"]["message"] == "Hi Test" and seen["counts"] == {"notify": 1}
    ok = seen["confirmation"]
    assert "something else" in a.refused("send_update", update=update | {"message": "Other"}, confirmation=ok)
    assert "something else" in a.refused("send_update", update=update, confirmation="nonsense")
    assert "something else" in a.refused("send_update", update=update, confirmation="é-é-é")
    sent = a("send_update", update=update, confirmation=ok)
    assert sent["notifications_accepted_by_google"] == 1 and sent["status"] == "done"
    a("send_update", update=update, confirmation=ok)  # a retry sends nothing more
    with SessionLocal() as db:
        assert db.query(PushJob).filter(PushJob.key.is_not(None)).count() == 1
        assert db.get(Member, member["id"]).points_balance == 5
    a_later = time.time() + 901
    import app.agents.tools as tools
    old, tools.time.time = tools.time.time, lambda: a_later
    try:
        assert "expired" in a.refused("send_update", update=update, confirmation=ok)
    finally:
        tools.time.time = old


def with_pass(client, google_env, member):
    """The customer has the pass on their phone."""
    client.post("/api/studio/publish")
    client.get(f"/join/{member['serial_number']}/google", follow_redirects=False)
    with SessionLocal() as db:
        db.query(WalletPass).filter_by(member_id=member["id"]).one().google_has_users = True
        db.commit()
    for path, held in google_env["fake"].store.items():
        held["hasUsers"] = "Object/" in path


def sends():
    with SessionLocal() as db:
        return [(j.title, j.message) for j in db.query(PushJob).filter(PushJob.key.is_not(None))]


def test_publishing_asks_first_and_sends_only_the_approved_words(client, pub, google_env, member):
    with_pass(client, google_env, member)
    a = connect(pub, client, can_publish=True, can_notify=True)
    assert "nothing to publish" in a.refused("prepare_publish")
    a("edit_design", changes={"pass_title": "New look"})
    asked = a("prepare_publish")
    assert asked["people_with_the_pass"] == 1 and [o["how"] for o in asked["options"] if o["available"]] == ["silent", "notify"]
    # The answer to the first question is no approval of any wording.
    assert "not what was confirmed" in a.refused("publish", how="notify", message="Hi", confirmation=asked["confirmation"])
    assert "sends no message" in a.refused("publish", how="silent", message="Hi", confirmation=asked["confirmation"])
    draft = a("prepare_publish", message="Hi {first_name}, new look")
    assert draft["example"]["title"] == "New look" and draft["example"]["message"] == "Hi Test, new look" and draft["can_notify"]
    ok = draft["confirmation"]
    assert "not what was confirmed" in a.refused("publish", how="notify", message="Other words", confirmation=ok)
    assert "not what was confirmed" in a.refused("publish", how="silent", confirmation=ok)
    assert "not what was confirmed" in a.refused("publish", how="notify", message="x", confirmation="nonsense")
    a("edit_design", changes={"pass_title": "Changed after"})
    assert "not what was confirmed" in a.refused("publish", how="notify", message="Hi {first_name}, new look", confirmation=ok)
    assert sends() == [] and client.get("/api/studio").json()["has_draft"]
    ok = a("prepare_publish", message="Hi {first_name}, new look")["confirmation"]
    out = a("publish", how="notify", message="Hi {first_name}, new look", confirmation=ok)
    assert out["on_google"] and out["notifications_accepted_by_google"] == 1
    again = a("publish", how="notify", message="Hi {first_name}, new look", confirmation=ok)  # a retry
    assert again["note"] and sends() == [(None, "Hi {first_name}, new look")]


def test_publishing_silently_sends_nothing_and_confirmations_expire(client, pub, google_env, member, monkeypatch):
    with_pass(client, google_env, member)
    a = connect(pub, client, can_publish=True, can_notify=True)
    a("edit_design", changes={"pass_title": "Quiet"})
    ok = a("prepare_publish")["confirmation"]
    import app.agents.tools as tools
    late = time.time() + 901
    with monkeypatch.context() as m:
        m.setattr(tools.time, "time", lambda: late)
        assert "expired" in a.refused("publish", how="silent", confirmation=ok)
    out = a("publish", how="silent", confirmation=ok)
    assert out["on_google"] and "Nobody was notified" in out["note"] and sends() == []


def test_wording_google_would_refuse_cannot_be_published(client, pub, google_env, member):
    with_pass(client, google_env, member)
    a = connect(pub, client, can_publish=True, can_notify=True)
    a("edit_design", changes={"pass_title": "New"})
    bad = a("prepare_publish", message="Card 4111 1111 1111 1111")
    assert not bad["can_notify"] and bad["confirmation"] is None and bad["checks"][0]["level"] == "error"


def test_updates_google_would_refuse_get_no_confirmation(client, pub, google_env, member):
    client.post("/api/studio/publish")
    a = connect(pub, client, can_notify=True)
    seen = a("preview_update", update={"member_ids": [member["id"]], "message": "Card 4111 1111 1111 1111"})
    assert not seen["will_send"] and seen["confirmation"] is None


# ---------------------------------------------------------------- fetching pictures
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "::ffff:127.0.0.1",
                                "100.64.0.1", "0.0.0.0", "fd00::1"])
def test_private_addresses_are_never_fetched(monkeypatch, ip):
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", (ip, 443))])
    with pytest.raises(ValueError, match="not public"):
        fetch.fetch_image("https://pictures.example.com/a.png")


@pytest.mark.parametrize("url", ["http://example.com/a.png", "file:///etc/passwd", "https://example.com:8000/a", "https://u@example.com/"])
def test_only_plain_https(url):
    with pytest.raises(ValueError, match="https"):
        fetch.fetch_image(url)


def test_fetching_goes_to_the_checked_address_and_rechecks_redirects(monkeypatch):
    import httpx
    where = {"good.example.com": "93.184.216.34", "inside.example.com": "10.0.0.1"}
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda h, *a, **k: [(0, 0, 0, "", (where[h], 443))])
    asked = []

    def answer(req):
        asked.append((req.url.host, req.headers["host"], req.extensions["sni_hostname"]))
        if req.url.path == "/hop":
            return httpx.Response(302, headers={"Location": "https://inside.example.com/x"})
        return httpx.Response(200, content=b"x" * (6 * 1024 * 1024) if req.url.path == "/big" else png())

    def go(path):
        return fetch.fetch_image(f"https://good.example.com{path}", httpx.Client(transport=httpx.MockTransport(answer)))

    assert go("/ok") == png() and asked == [("93.184.216.34", "good.example.com", "good.example.com")]
    with pytest.raises(ValueError, match="not public"):
        go("/hop")
    with pytest.raises(ValueError, match="5 MB"):
        go("/big")


def test_nothing_is_served_without_a_public_address(monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    get_settings.cache_clear()
    with TestClient(public_app) as c:
        assert c.post("/mcp").status_code == 404 and c.get("/authorize").status_code == 404


def test_access_is_recorded(client, pub):
    connect(pub, client)("get_design")
    with SessionLocal() as db:
        assert db.query(AgentAccess).one().last_used_at is not None
