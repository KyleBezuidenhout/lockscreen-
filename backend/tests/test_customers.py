"""CSV import, the public join page and the pass link export."""
import csv
import io
import re

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import public_app
from app.models import DeliveryEvent, Member
from app.services import customers

ANDROID = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36"}
IPHONE = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1"}


def phone():
    return TestClient(public_app, base_url="https://tunnel.example.test", headers=ANDROID, follow_redirects=False)


def upload(c, data, **form):
    data = data.encode() if isinstance(data, str) else data
    return c.post("/api/members/import", files={"file": ("c.csv", data, "text/csv")}, data=form)


def rows(c):
    return {m["email"]: m for m in c.get("/api/members").json()}


@pytest.fixture
def acme(make_client):
    c = make_client("jo@acme.example.com", "Acme & <b>Co</b>")
    assert c.post("/api/studio/publish").status_code == 200
    return c


@pytest.fixture
def page(acme):
    r = acme.put("/api/join-page", json={"open": True})
    assert r.status_code == 200 and r.json()["url"].startswith("https://tunnel.example.test/c/acme-b-co-b-")
    return r.json()["url"].removeprefix("https://tunnel.example.test")


def form(**kw):
    return {"first_name": "Dana", "last_name": "Lee", "email": "dana@x.co", "agree": "yes"} | kw


# ---------------------------------------------------------------- import
def test_preview_changes_nothing_and_confirm_adds(acme):
    data = "Email,First Name,Last Name,City\nA@x.co,Ann,Ode,Rome\nb@x.co,Bo,,Oslo\nnope,C,,\n,D,,\na@X.co,Ann,,\n"
    r = upload(acme, data).json()
    assert (r["new"], r["repeated"], r["invalid"], r["added"]) == (2, 1, 2, 0)
    assert [p["line"] for p in r["problems"]] == [4, 5] and r["ignored_columns"] == ["City"]
    assert rows(acme) == {}
    assert upload(acme, data, confirm="true").status_code == 422  # no consent
    assert rows(acme) == {}
    assert upload(acme, data, confirm="true", consent="true").json()["added"] == 2
    got = rows(acme)
    assert got["a@x.co"]["name"] == "Ann Ode" and got["a@x.co"]["source"] == "import" and got["a@x.co"]["saved"] is False
    with SessionLocal() as db:
        assert db.query(Member).filter_by(email="a@x.co").one().consented_at is not None


def test_running_a_file_twice_leaves_existing_customers_alone(acme):
    m = acme.post("/api/members", json={"email": "a@x.co", "first_name": "Original"}).json()
    acme.post(f"/api/members/{m['id']}/orders", json={"total": 40})
    data = "email,name\na@x.co,Changed Name\nb@x.co,Bo Van Dyk\n"
    r = upload(acme, data, confirm="true", consent="true").json()
    assert (r["added"], r["already"]) == (1, 1)
    r = upload(acme, data, confirm="true", consent="true").json()
    assert (r["added"], r["already"]) == (0, 2)
    got = rows(acme)
    assert got["a@x.co"]["name"] == "Original" and got["a@x.co"]["points_balance"] == 40
    assert (got["b@x.co"]["first_name"], got["b@x.co"]["last_name"]) == ("Bo", "Van Dyk")


@pytest.mark.parametrize("data", [
    "email;first name\nzoe@x.co;Zoë\n".encode("utf-8-sig"), "email,first name\nzoe@x.co,Zoë\n".encode("cp1252"),
    "email\tfirst name\nzoe@x.co\tZoë\n".encode("utf-16"), "\r\nE-mail,FIRST_NAME\r\nzoe@x.co,\"Zo\u00eb\"\r\n".encode()])
def test_files_from_excel_and_other_tools(data):
    assert customers.parse_csv(data).rows == [
        {"email": "zoe@x.co", "first_name": "Zoë", "last_name": "", "external_customer_id": None}]


def test_unusable_files_say_why(acme):
    for data, words in (("", "empty"), ("name\nAnn\n", "No email column"), ("email\n", "no customers"),
                        (b"PK\x03\x04rest", "Excel"), (b"x" * (customers.MAX_CSV_BYTES + 1), "2 MB"),
                        ("email\n" + "a@x.co\n" * (customers.MAX_CSV_ROWS + 1), "more than 5,000")):
        r = upload(acme, data)
        assert r.status_code == 422 and words in r.json()["detail"], words


def test_a_full_size_import_works(acme):
    data = "email,first name\n" + "".join(f"p{i}@x.co,P{i}\n" for i in range(customers.MAX_CSV_ROWS))
    assert upload(acme, data, confirm="true", consent="true").json()["added"] == customers.MAX_CSV_ROWS
    assert len(rows(acme)) == customers.MAX_CSV_ROWS


def test_control_characters_do_not_break_the_database(acme):
    assert upload(acme, b"email,first name\na@x.co,A\x00nn\x1b\n", confirm="true", consent="true").json()["added"] == 1
    assert rows(acme)["a@x.co"]["first_name"] == "Ann"


# ---------------------------------------------------------------- pass links
def test_pass_links_are_per_client_and_safe_in_excel(acme, make_client):
    other = make_client("z@other.example.com", "Other")
    other.post("/api/members", json={"email": "secret@x.co"})
    acme.post("/api/members", json={"email": "a@x.co", "first_name": "=HYPERLINK(1)"})
    r = acme.get("/api/members/links.csv")
    assert r.status_code == 200 and "secret@x.co" not in r.text
    row = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))[0]
    assert row["first_name"] == "'=HYPERLINK(1)" and row["saved_on_phone"] == "no"
    with phone() as p:
        assert p.get(row["pass_link"].removeprefix("https://tunnel.example.test")).status_code == 200


# ---------------------------------------------------------------- join page
def test_join_page_is_off_until_published_and_turned_on(make_client):
    c = make_client("jo@acme.example.com", "Acme")
    path = c.get("/api/join-page").json()["url"].removeprefix("https://tunnel.example.test")
    with phone() as p:
        assert c.put("/api/join-page", json={"open": True}).status_code == 409
        c.post("/api/studio/publish")
        assert p.get(path).status_code == 404
        c.put("/api/join-page", json={"open": True})
        assert p.get(path).status_code == 200
        c.put("/api/join-page", json={"open": False})
        assert p.get(path).status_code == 404 and p.post(path, data=form()).status_code == 404
        assert p.get("/c/unknown").text == p.get(path).text
    assert rows(c) == {}


def test_joining_creates_a_customer_and_opens_their_pass(acme, page):
    with phone() as p:
        html = p.get(page).text
        assert "Acme &amp; &lt;b&gt;Co&lt;/b&gt;" in html and "<b>Co" not in html
        r = p.post(page, data=form(first_name="  Dana ", email="Dana@X.co"))
        assert r.status_code == 303 and p.get(r.headers["location"]).status_code == 200
    m = rows(acme)["dana@x.co"]
    assert m["name"] == "Dana Lee" and m["source"] == "join"
    with SessionLocal() as db:
        assert db.query(DeliveryEvent).filter_by(member_id=m["id"], action="joined").count() == 1
        assert db.get(Member, m["id"]).consented_at is not None


def test_someone_elses_email_never_opens_their_pass(acme, page):
    m = acme.post("/api/members", json={"email": "vip@x.co", "first_name": "Vip"}).json()
    with phone() as p:
        r = p.post(page, data=form(email="VIP@x.co", first_name="Evil"))
        assert r.status_code == 409 and m["serial_number"] not in r.text + str(r.headers) and "Vip" not in r.text
    assert rows(acme)["vip@x.co"]["name"] == "Vip"


def test_the_same_browser_can_come_back_to_finish(acme, page):
    with phone() as p, phone() as stranger:
        first = p.post(page, data=form())
        assert p.post(page, data=form()).headers["location"] == first.headers["location"]
        assert p.post(page, data=form(email="friend@x.co")).headers["location"] != first.headers["location"]
        assert stranger.post(page, data=form()).status_code == 409
    assert len(rows(acme)) == 2


def test_join_form_mistakes_keep_what_was_typed(acme, page):
    with phone() as p:
        for bad in ({"email": "nope"}, {"agree": ""}, {"first_name": " "}):
            r = p.post(page, data=form(last_name='"><script>', **bad))
            assert r.status_code == 422 and "<script>" not in r.text and "&quot;&gt;&lt;script&gt;" in r.text
    assert rows(acme) == {}


def test_iphone_is_told_before_typing(acme, page):
    with phone() as p:
        r = p.get(page, headers=IPHONE)
        assert "Android phones for now" in r.text and "<form" not in r.text


def test_joining_is_rate_limited_per_client(acme, page, make_client):
    other = make_client("z@other.example.com", "Other")
    other.post("/api/studio/publish")
    path = other.put("/api/join-page", json={"open": True}).json()["url"].removeprefix("https://tunnel.example.test")
    with phone() as p:
        codes = [p.post(page, data=form(email="nope")).status_code for _ in range(61)]
        assert codes[59:] == [422, 429]
        assert p.post(path, data=form()).status_code == 303


def test_paused_client_has_no_join_page(client, acme, page):
    sid = acme.get("/api/auth/me").json()["client"]["id"]
    client.post(f"/api/admin/clients/{sid}/status", json={"active": False})
    with phone() as p:
        assert p.get(page).status_code == 404 and p.post(page, data=form()).status_code == 404


def test_the_same_email_can_join_two_clients(acme, page, make_client):
    other = make_client("z@other.example.com", "Other")
    other.post("/api/members", json={"email": "dana@x.co", "first_name": "Other Dana"})
    with phone() as p:
        assert p.post(page, data=form()).status_code == 303
    assert rows(other)["dana@x.co"]["name"] == "Other Dana" and rows(acme)["dana@x.co"]["name"] == "Dana Lee"


def test_qr_images_work_as_image_files(acme, page):
    m = acme.post("/api/members", json={"email": "a@x.co"}).json()
    for url in ("/api/join-page/qr.svg", f"/api/members/{m['id']}/qr.svg"):
        assert re.search(r'<svg[^>]+xmlns="http://www.w3.org/2000/svg"', acme.get(url).text)
    assert acme.get("/api/join-page/qr.png").content[:4] == b"\x89PNG"


@pytest.mark.parametrize("background,ink", [("#f5ead6", "#171a22"), ("#ffffff", "#171a22"), ("#1f2a44", "#ffffff"),
                                            ("#3446d8", "#ffffff")])
def test_public_pages_stay_readable_on_any_brand_color(acme, page, background, ink):
    design = acme.get("/api/studio").json()["design"]
    assert acme.put("/api/studio/draft", json=design | {"background_color": background}).status_code == 200
    acme.post("/api/studio/publish")
    with phone() as p:
        assert f"background:{background};color:{ink};" in p.get(page).text


def test_a_customer_added_by_hand_needs_a_name_but_no_email(make_client, google_env):
    c = make_client("noemail@acme.example.com", "Acme")
    two = [c.post("/api/members", json={"email": "", "first_name": " Sam ", "last_name": ""}) for _ in range(2)]
    assert [r.status_code for r in two] == [201, 201] and two[0].json()["name"] == "Sam"
    assert two[0].json()["email"] == ""
    assert c.post("/api/members", json={"email": "", "first_name": " "}).status_code == 422
    assert c.post("/api/members", json={"email": "nope", "first_name": "Sam"}).status_code == 422
    assert c.post("/api/members", json={"email": "sam@x.co", "first_name": "Sam"}).status_code == 201
    assert c.post("/api/members", json={"email": "SAM@x.co", "first_name": "Sam"}).status_code == 409
    c.post("/api/studio/publish")
    mid = two[0].json()["id"]
    assert c.get(f"/api/members/{mid}").json()["pass_view"]["facts"]["name"] == "Sam"
    assert c.post(f"/api/members/{mid}/google/save-link").status_code == 200
    assert ",Sam," in c.get("/api/members/links.csv").text
