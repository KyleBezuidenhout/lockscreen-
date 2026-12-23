"""What changes when the app runs on a host instead of this Mac."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.config import Settings, get_settings
from app.db import get_db
from app.main import create_admin_app, create_public_app


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<title>Studio</title>")
    for k, v in {"APP_BASE_URL": "https://app.example.test", "TRUST_REAL_IP": "true",
                 "WEB_DIR": str(tmp_path / "web")}.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    with TestClient(create_admin_app(), base_url="https://app.example.test") as c:
        yield c


@pytest.mark.parametrize("url", ["postgres://u:p@h/d", "postgresql://u:p@h/d", "postgresql+psycopg://u:p@h/d"])
def test_database_urls_from_hosts_work(url):
    assert Settings(database_url=url).database_url == "postgresql+psycopg://u:p@h/d"


def test_google_key_can_come_from_a_secret_variable():
    s = Settings(google_issuer_id="1", google_service_account_file="", google_service_account_json=json.dumps({"a": 1}))
    assert s.google_configured and s.google_service_account() == {"a": 1}


def test_studio_is_served_and_locked_down(hosted):
    r = hosted.get("/")
    assert "Studio" in r.text and r.headers["x-frame-options"] == "DENY" and "strict-transport-security" in r.headers
    assert hosted.get("/api/auth/me").status_code == 401
    assert hosted.get("/openapi.json").status_code == 404 and hosted.get("/docs").status_code == 404


def test_health_check_notices_a_lost_database(hosted):
    class Broken:
        def execute(self, *_):
            raise OperationalError("select 1", {}, Exception("secret host name"))
    assert hosted.get("/healthz").json() == {"ok": True}
    hosted.app.dependency_overrides[get_db] = lambda: Broken()
    r = hosted.get("/healthz")
    assert r.status_code == 503 and "secret" not in r.text


def test_public_app_never_serves_the_studio(hosted):
    with TestClient(create_public_app()) as c:
        assert c.get("/").status_code == 404 and c.get("/api/auth/me").status_code == 404


def test_rate_limit_follows_the_real_visitor(hosted):
    def attempt(ip, email):
        return hosted.post("/api/auth/login", json={"email": email, "password": "wrong-password"},
                           headers={"X-Real-IP": ip}).status_code
    codes = [attempt("1.1.1.1", f"a{i}@x.co") for i in range(51)]
    assert codes[0] == 401 and codes[-1] == 429
    assert attempt("2.2.2.2", "z@x.co") == 401


def test_a_stranger_guessing_does_not_lock_the_owner_out(hosted):
    def attempt(ip):
        return hosted.post("/api/auth/login", json={"email": "a@x.co", "password": "wrong-password"},
                           headers={"X-Real-IP": ip}).status_code
    assert [attempt("1.1.1.1") for _ in range(11)][-1] == 429
    assert attempt("2.2.2.2") == 401


def test_a_forged_address_is_ignored_when_not_behind_a_proxy(anon):
    codes = [anon.post("/api/auth/login", json={"email": f"a{i}@x.co", "password": "wrong-password"},
                       headers={"X-Real-IP": f"3.3.3.{i}"}).status_code for i in range(51)]
    assert codes[-1] == 429


def _pack(sql):
    import base64
    import gzip
    return base64.b64encode(gzip.compress(sql.encode())).decode()


def _pack_files(files):
    import base64
    import io
    import tarfile
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(out.getvalue()).decode()


def test_a_copy_loads_once_and_a_broken_one_changes_nothing(client, monkeypatch):
    from sqlalchemy import text

    from app import load_copy
    from app.db import engine

    def count(table):
        with engine.connect() as c:
            return c.execute(text(f"select count(*) from {table}")).scalar()

    try:
        assert load_copy.run() is False  # nothing set: nothing happens
        monkeypatch.setenv("LOAD_COPY_ID", "bad")
        monkeypatch.setenv("LOAD_COPY_SQL", _pack("CREATE TABLE public.t (a int); INSERT INTO nope VALUES (1);"))
        with pytest.raises(Exception):
            load_copy.run()
        assert count("stores") == 1
        monkeypatch.setenv("LOAD_COPY_ID", "good")
        monkeypatch.setenv("LOAD_COPY_SQL", _pack("\\restrict x\nCREATE TABLE public.t (a int);\nINSERT INTO public.t VALUES (7);\n"))
        packed = _pack_files({"s1-logo-a.png": b"img" * 9000})
        monkeypatch.setenv("LOAD_COPY_FILES_1", packed[:100])
        monkeypatch.setenv("LOAD_COPY_FILES_2", packed[100:])
        assert load_copy.run() is True and count("public.t") == 1
        assert (get_settings().storage_dir / "assets" / "s1-logo-a.png").read_bytes() == b"img" * 9000
        with engine.begin() as c:
            c.execute(text("insert into public.t values (8)"))
        assert load_copy.run() is False and count("public.t") == 2
    finally:
        with engine.begin() as c:
            c.execute(text("drop schema if exists load_copy cascade; drop schema public cascade; create schema public"))
        engine.dispose()
