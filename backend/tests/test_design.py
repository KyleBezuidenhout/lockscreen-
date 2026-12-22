"""Every design the studio can publish must be a pass Google can show. Checked against Google's own
API description (tests/google_wallet_schema.json, from its discovery document, revision 20261218)."""
import io
import json
import random
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db import SessionLocal
from app.main import public_app
from app.models import PassTemplate
from app.services import assets
from app.services.design import Design, LinkBlock, legacy_layout, link_uri, review
from tests.conftest import FakeResp
from tests.test_clients import ISSUER, png, suffix

SCHEMA = json.loads((Path(__file__).parent / "google_wallet_schema.json").read_text())
EMAIL = "jo@acme.example.com"


def follows(kind: str, value, path=""):
    for key, v in value.items():
        spec = SCHEMA[kind].get(key)
        assert spec, f"Google has no field {path}.{key}"
        assert not spec.get("deprecated"), f"{path}.{key} is deprecated"
        for one in v if spec.get("type") == "array" and v is not None else [v]:
            if one is None:
                continue
            if "ref" in spec:
                follows(spec["ref"], one, f"{path}.{key}")
            else:
                want = spec.get("of") or spec["type"]
                assert isinstance(one, {"string": str, "integer": int, "boolean": bool, "number": (int, float)}[want]), (path, key)
                assert "enum" not in spec or one in spec["enum"], f"{path}.{key}={one}"


def resolves(path: str, cls: dict, obj: dict) -> bool:
    root, rest = path.split(".", 1)
    here = {"class": cls, "object": obj}[root]
    for name, ident in re.findall(r"([A-Za-z]+)(?:\['([^']+)'\])?", rest):
        here = (here or {}).get(name)
        if ident:
            here = next((x for x in here or [] if x["id"] == ident), None)
    return bool(here)


def paths(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "fieldPath":
                yield v
            else:
                yield from paths(v)
    elif isinstance(node, list):
        for v in node:
            yield from paths(v)


def works_on_a_phone(cls: dict, obj: dict):
    """Right format, every block points at something that exists, every image downloads."""
    follows("LoyaltyClass", {k: v for k, v in cls.items() if k != "hasUsers"}, "class")
    follows("LoyaltyObject", {k: v for k, v in obj.items() if k != "hasUsers"}, "object")
    for p in paths(cls["classTemplateInfo"]):
        assert resolves(p, cls, obj), p
    uris = re.findall(r"https://tunnel\.example\.test(/img/[^\"]+)", json.dumps([cls, obj]))
    assert uris
    with TestClient(public_app) as pub:
        for u in uris:
            r = pub.get(u)
            assert r.status_code == 200 and r.headers["content-type"] == "image/png", u
            Image.open(io.BytesIO(r.content)).verify()


def upload(c, kind="image", size=(1200, 900), color="red"):
    return c.post(f"/api/studio/assets/{kind}", files={"file": ("x.png", png(size, color))}).json()["name"]


def text(i, label="Status", value="Approved", kind="text"):
    return {"id": i, "type": kind, "label": label, "value": value if kind == "text" else ""}


def full_layout(img, wide):
    return {
        "rows": [[text("p", kind="points"), text("l", kind="level")],
                 [text("a"), text("b", "Rep", "Dana"), text("c", "Next", kind="to_next")],
                 [text("n", "Name", kind="name")]],
        "banner": {"id": "ban", "asset": img, "ratio": 0.6, "zoom": 150, "x": 20},
        "button": {"id": "btn", "type": "link", "kind": "phone", "label": "Call us", "value": "+1 (555) 010-2030"},
        "code": {"type": "AZTEC", "caption": "{first_name} {member_id}", "content": "VIP-{member_id}"},
        "above": [{"id": "s1", "type": "image", "asset": img, "ratio": 0.1}, text("t1", "", "Hi {first_name}")],
        "below": [{"id": "s2", "type": "image", "asset": img, "ratio": 0.05, "fit": "contain"}],
        "images": [{"id": "d1", "asset": img, "ratio": 0.3}, {"id": "d2", "asset": img, "ratio": 1}],
        "text": [text("t", "How it works", "Hi {first_name}, you have {points} points."), text("m", "ID", kind="member_id")],
        "links": [{"id": "w", "kind": "web", "label": "Apply", "value": "acme.example.com/apply"},
                  {"id": "e", "kind": "email", "label": "Email", "value": "hi@acme.example.com"},
                  {"id": "g", "kind": "map", "label": "Visit", "value": "1 Main St, New York"}],
        "logo_style": "wide", "wide_logo": wide}


def put(c, layout, **more):
    d = c.get("/api/studio").json()["design"] | more
    d["layout"] = d["layout"] | layout
    return c.put("/api/studio/draft", json=d)


# ---------------------------------------------------------------- published passes really work
def test_every_block_type_from_publish_to_a_customer_joining(make_client, google_env):
    """The whole path: design, publish, a stranger opts in on the join page, their pass is complete."""
    fake, c = google_env["fake"], make_client(EMAIL, "Acme")
    assert put(c, full_layout(upload(c), upload(c, "wide", (1280, 400)))).status_code == 200
    s = c.post("/api/studio/publish").json()
    assert s["google"]["live"] and s["google_check"]["confirmed"], s
    url = c.put("/api/join-page", json={"open": True}).json()["url"]
    with TestClient(public_app, base_url="https://tunnel.example.test") as pub:
        r = pub.post(url.split(".test")[1], follow_redirects=False,
                     data={"first_name": "Sam", "last_name": "Lee", "email": "sam@x.co", "agree": "yes", "consent": "true"})
        assert r.status_code == 303, r.text
        r = pub.get(f"{r.headers['location']}/google", follow_redirects=False)
        assert r.headers["location"].startswith("https://pay.google.com/gp/v/save/")
    cls = fake.store[f"loyaltyClass/{ISSUER}.{suffix(EMAIL)}"]
    obj = next(v for k, v in fake.store.items() if k.startswith("loyaltyObject/"))
    works_on_a_phone(cls, obj)
    body = {m["id"]: m["body"] for m in obj["textModulesData"]}
    assert body["t"] == "Hi Sam, you have 0 points." and body["c"] == "500" and body["n"] == "Sam Lee"
    assert obj["barcode"]["type"] == "AZTEC" and obj["barcode"]["value"].startswith("VIP-")
    assert [m["id"] for m in obj["textModulesData"]][:2] == ["t", "m"]  # details first: Google shows ten
    assert cls["appLinkData"]["webAppLinkInfo"]["appTarget"]["targetUri"]["uri"] == "tel:+15550102030"
    assert obj["linksModuleData"]["uris"][0]["id"] == "stop_updates"  # never lost, whatever the design

    # Taking everything away again clears it at Google, instead of leaving old blocks behind.
    empty = {"rows": [], "banner": None, "button": None, "above": [], "below": [], "images": [], "text": [],
             "links": [], "logo_style": "round", "wide_logo": None, "code": {"type": "NONE"}}
    put(c, empty)
    assert c.post("/api/studio/publish").json()["google_check"]["confirmed"]
    for gone in ("heroImage", "appLinkData", "linksModuleData", "imageModulesData", "wideProgramLogo", "classTemplateInfo"):
        assert cls[gone] is None, gone
    assert obj["barcode"] is None and obj["textModulesData"] == [] and obj["loyaltyPoints"] is None


@pytest.mark.parametrize("seed", range(6))
def test_random_designs_are_valid_passes(make_client, google_env, seed):
    rnd, fake, c = random.Random(seed), google_env["fake"], make_client(EMAIL, "Acme")
    img, n = upload(c), iter(range(999))
    kinds = ["text", "points", "level", "to_next", "name", "since", "member_id"]

    def block():
        return text(f"x{next(n)}", kind=rnd.choice(kinds))

    def image():
        return {"id": f"x{next(n)}", "type": "image", "asset": img, "ratio": round(rnd.uniform(.05, 1.5), 3),
                "fit": rnd.choice(["cover", "contain"]), "x": rnd.randint(0, 100), "y": rnd.randint(0, 100),
                "zoom": rnd.randint(100, 400)}

    m = c.post("/api/members", json={"email": "cust@x.co", "first_name": "Sam"}).json()
    for _ in range(4):
        put(c, {"rows": [[block() for _ in range(rnd.randint(1, 3))] for _ in range(rnd.randint(0, 3))],
                "banner": rnd.choice([None, image()]), "images": [image() for _ in range(rnd.randint(0, 2))],
                "above": [rnd.choice([block, image])() for _ in range(rnd.randint(0, 2))],
                "below": [rnd.choice([block, image])() for _ in range(rnd.randint(0, 1))],
                "text": [block() for _ in range(rnd.randint(0, 8))],
                "code": {"type": rnd.choice(["QR_CODE", "AZTEC", "PDF_417", "NONE"])}})
        s = c.post("/api/studio/publish").json()
        assert s["google_check"]["confirmed"], s
        c.post(f"/api/members/{m['id']}/google/save-link")
        works_on_a_phone(fake.store[f"loyaltyClass/{ISSUER}.{suffix(EMAIL)}"],
                         fake.store[f"loyaltyObject/{ISSUER}.{m['serial_number']}"])


def test_designs_from_before_blocks_keep_their_pass(make_client, google_env):
    """Same field ids and rows, so a saved pass does not go blank when the server is upgraded."""
    old = {"show_balance": True, "show_tier": True, "show_member_name": True, "show_member_since": True,
           "custom_fields": [{"label": "Rep", "value": "Dana"}], "hero_asset": "s1-hero-62b270f7dba8.png"}
    lay = legacy_layout(old)
    assert [[b["id"] for b in r] for r in lay["rows"]] == [["points", "tier", "member_name"], ["member_since", "custom_0"]]
    assert lay["banner"]["asset"] == old["hero_asset"]
    c = make_client(EMAIL, "Acme")
    with SessionLocal() as db:  # a draft saved by the old studio
        t = db.query(PassTemplate).filter_by(google_class_suffix=suffix(EMAIL)).one()
        d = c.get("/api/studio").json()["design"]
        t.draft = {k: v for k, v in d.items() if k != "layout"} | old | {"hero_asset": None, "show_tier": False}
        db.commit()
    got = c.get("/api/studio").json()["design"]["layout"]["rows"]
    assert "level" not in {b["type"] for r in got for b in r}


# ---------------------------------------------------------------- publish checks
def test_unfinished_blocks_save_as_a_draft_but_cannot_be_published(make_client, google_env):
    c = make_client(EMAIL, "Acme")
    for layout, says in (
            ({"rows": [[text("a", "", "x")]]}, "needs a label"), ({"rows": [[text("a", "Rep", "")]]}, "needs some text"),
            ({"rows": [], "banner": {"id": "b"}}, "no image"), ({"banner": None, "logo_style": "wide"}, "wide logo"),
            ({"logo_style": "round", "links": [{"id": "l", "label": "Go", "value": "javascript:alert(1)"}]}, "web address"),
            ({"links": [], "button": {"id": "l", "kind": "phone", "label": "Go", "value": "abc"}}, "phone number")):
        s = put(c, layout)
        assert s.status_code == 200 and s.json()["checks"][0]["level"] == "error", layout
        for url in ("publish", "test-pass"):
            r = c.post(f"/api/studio/{url}")
            assert r.status_code == 422 and says in r.json()["detail"], (says, r.text)
    assert not google_env["fake"].calls


@pytest.mark.parametrize("bad", [
    {"rows": [[text(f"a{i}") for i in range(4)]]}, {"rows": [[text(f"a{i}")] for i in range(4)]}, {"rows": [[]]},
    {"rows": [[text("same"), text("same")]]}, {"text": [text("x'] | bad")]}, {"text": [text("stop_updates")]},
    {"banner": {"id": "b", "ratio": 9}}, {"banner": {"id": "b", "asset": "s999-image-aaaaaaaaaaaa.png"}},
    {"code": {"type": "CODE_128"}}, {"logo_color": "red"}])
def test_layouts_google_cannot_show_are_refused(make_client, bad):
    assert put(make_client(EMAIL, "Acme"), bad).status_code == 422


@pytest.mark.parametrize("kind,value,uri", [
    ("web", "acme.com/a?b=1", "https://acme.com/a?b=1"), ("phone", "(555) 010-2030", "tel:5550102030"),
    ("email", "a+b@acme.com", "mailto:a+b@acme.com"),
    ("map", "1 Main St & 2nd", "https://www.google.com/maps/search/?api=1&query=1+Main+St+%26+2nd")])
def test_links(kind, value, uri):
    assert link_uri(LinkBlock(id="l", kind=kind, label="x", value=value)) == uri


def test_google_disagreeing_is_reported(make_client, google_env):
    c, fake = make_client(EMAIL, "Acme"), google_env["fake"]
    c.post("/api/studio/publish")
    put(c, {}, background_color="#101010")
    fake.fail[("PATCH", "loyaltyClass")] = FakeResp(200, {})  # says yes, keeps the old one
    check = c.post("/api/studio/publish").json()["google_check"]
    assert check["confirmed"] is False and "hexBackgroundColor" in check["detail"]


# ---------------------------------------------------------------- images
def test_images_render_as_sized_and_only_when_signed(make_client):
    img = Image.new("RGBA", (200, 100), "red")
    img.paste("blue", (100, 0, 200, 100))
    left, right = (assets.crop(img, (50, 50), "cover", x, 50, 200).getpixel((25, 25))[:3] for x in (0, 100))
    assert left == (255, 0, 0) and right == (0, 0, 255)
    assert assets.crop(img, (100, 100), "contain", 50, 50, 100).getpixel((50, 2))[3] == 0
    with TestClient(public_app) as pub:
        assert pub.get("/img/0000/eyJhIjoieCJ9.png").status_code == 404


# ---------------------------------------------------------------- testing on a phone
def test_a_test_pass_shows_the_draft_and_never_touches_customers(make_client, google_env):
    fake, c = google_env["fake"], make_client(EMAIL, "Acme")
    put(c, {}, background_color="#445566")
    url = c.post("/api/studio/test-pass").json()["url"]
    assert c.get("/api/studio").json()["published_at"] is None and c.get("/api/members").json() == []
    assert list(fake.store) == [f"loyaltyClass/{ISSUER}.{suffix(EMAIL)}-test", next(k for k in fake.store if "Object" in k)]
    cls, obj = fake.store.values()
    works_on_a_phone(cls, obj)
    assert cls["hexBackgroundColor"] == "#445566" and "callbackOptions" not in cls and obj["classId"] == cls["id"]
    with TestClient(public_app) as pub:
        r = pub.get(url.split(".test")[1], follow_redirects=False)
        assert r.headers["location"].startswith("https://pay.google.com/gp/v/save/")
        for bad in (url[:-1] + ("0" if url[-1] != "0" else "1"), "x", "1-1-\u00e9"):
            assert pub.get(f"/t/{bad.rsplit('/', 1)[-1]}").status_code == 404


# ---------------------------------------------------------------- saved templates
def test_templates_save_replace_use_and_delete(make_client):
    c = make_client(EMAIL, "Acme")
    d = c.get("/api/studio").json()["design"] | {"background_color": "#abcdef"}
    [t] = c.post("/api/studio/templates", json={"name": " Summer ", "design": d}).json()
    assert t["name"] == "Summer" and t["mine"] and not t["shared"]
    assert c.post("/api/studio/templates", json={"name": "Summer", "design": d}).status_code == 409
    d["background_color"] = "#fedcba"
    assert c.post("/api/studio/templates", json={"name": "Summer", "design": d, "replace": True}).status_code == 200
    s = c.post(f"/api/studio/templates/{t['id']}/use").json()
    assert s["design"]["background_color"] == "#fedcba" and s["has_draft"]
    assert c.post("/api/studio/templates", json={"name": "S", "design": d, "shared": True}).status_code == 403
    assert c.delete(f"/api/studio/templates/{t['id']}").json() == []


def test_shared_templates_lend_the_look_but_not_the_brand(client, make_client):
    a, b = make_client("a@acme.example.com", "Acme"), make_client("b@bolt.example.com", "Bolt")
    aid = a.get("/api/auth/me").json()["client"]["id"]
    img = upload(a)
    client.post(f"/api/admin/clients/{aid}/open")
    d = client.get("/api/studio").json()["design"] | {"background_color": "#123123"}
    d["layout"]["banner"] = {"id": "ban", "asset": img}
    [private] = a.post("/api/studio/templates", json={"name": "Mine", "design": d}).json()
    shared = client.post("/api/studio/templates", json={"name": "House", "design": d, "shared": True}).json()[-1]
    assert [t["name"] for t in b.get("/api/studio/templates").json()] == ["House"]
    assert b.get(f"/api/studio/assets/{img}").status_code == 200  # thumbnail
    assert b.post(f"/api/studio/templates/{private['id']}/use").status_code == 404
    assert b.delete(f"/api/studio/templates/{shared['id']}").status_code == 403
    assert a.delete(f"/api/studio/templates/{shared['id']}").status_code == 403
    got = b.post(f"/api/studio/templates/{shared['id']}/use").json()["design"]
    assert got["brand_name"] == "Bolt" and got["background_color"] == "#123123"
    copy = got["layout"]["banner"]["asset"]
    assert copy != img and b.get(f"/api/studio/assets/{copy}").status_code == 200
    assert not [x for x in review(Design.model_validate(got)) if x["level"] == "error"]
