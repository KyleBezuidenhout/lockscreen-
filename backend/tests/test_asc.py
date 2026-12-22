"""App Store Connect provisioning: JWT shape, request bodies, and the vault write.

No network. FakeAsc stands in for the HTTP session and asserts on what we send, because the
request body shape (especially the passTypeId *relationship*) is the part Apple rejects.
"""
import base64
import datetime as dt
import json

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from app.config import get_settings
from app.services import asc


class FakeResp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.content = json.dumps(self._body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


def _signed_cert_b64(public_key=None) -> str:
    """A throwaway cert for `public_key`, base64 DER, standing in for `certificateContent`.

    Apple issues against the CSR's public key, so the fake must too: pkcs12 bundling checks
    that the certificate and the private key actually match.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = public_key or key.public_key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pass Type ID: pass.io.superwave.acme")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(public_key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=1))
            .not_valid_after(now + dt.timedelta(days=365))
            .sign(key, hashes.SHA256()))
    return base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()


class FakeAsc:
    """In-memory App Store Connect. `fail` maps (method, path-fragment) -> FakeResp."""

    def __init__(self):
        self.calls, self.fail = [], {}
        self.pass_type_ids = {}

    def request(self, method, url, headers=None, json=None, params=None):
        self.calls.append({"method": method, "url": url, "headers": headers or {},
                           "json": json, "params": params})
        for (m, frag), resp in list(self.fail.items()):
            if m == method and frag in url:
                return resp
        if method == "POST" and url.endswith("/v1/passTypeIds"):
            attrs = json["data"]["attributes"]
            if attrs["identifier"] in self.pass_type_ids:
                return FakeResp(409, {"errors": [{"code": "ENTITY_ERROR", "title": "already exists",
                                                  "detail": attrs["identifier"]}]})
            rid = f"rid-{len(self.pass_type_ids) + 1}"
            self.pass_type_ids[attrs["identifier"]] = rid
            return FakeResp(201, {"data": {"type": "passTypeIds", "id": rid, "attributes": attrs}})
        if method == "POST" and url.endswith("/v1/certificates"):
            csr = x509.load_pem_x509_csr(json["data"]["attributes"]["csrContent"].encode())
            return FakeResp(201, {"data": {"type": "certificates", "id": "cert-1", "attributes": {
                "certificateType": json["data"]["attributes"]["certificateType"],
                "certificateContent": _signed_cert_b64(csr.public_key()),
                "serialNumber": "ABC123",
                "expirationDate": "2027-12-18T12:00:00.000+00:00",
            }}})
        if method == "GET" and url.endswith("/v1/passTypeIds"):
            return FakeResp(200, {"data": [
                {"id": rid, "attributes": {"identifier": ident, "name": ident}}
                for ident, rid in self.pass_type_ids.items()
            ]})
        if method == "GET" and url.endswith("/certificates"):
            return FakeResp(200, {"data": [{"id": "cert-1", "attributes": {
                "expirationDate": "2027-12-18T12:00:00.000+00:00"}}]})
        raise AssertionError(f"unexpected {method} {url}")


@pytest.fixture
def asc_env(tmp_path, monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    p8 = tmp_path / "AuthKey_2X9R4HXF34.p8"
    p8.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                     serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    monkeypatch.setenv("ASC_ISSUER_ID", "57246542-96fe-1a63-e053-0824d011072a")
    monkeypatch.setenv("ASC_KEY_ID", "2X9R4HXF34")
    monkeypatch.setenv("ASC_PRIVATE_KEY_PATH", str(p8))
    monkeypatch.setenv("ASC_PASS_TYPE_PREFIX", "pass.io.superwave")
    monkeypatch.setenv("VAULT_DIR", str(tmp_path / "vault"))
    get_settings.cache_clear()
    return {"public_key": key.public_key(), "vault": tmp_path / "vault"}


# ---------------------------------------------------------------- auth

def test_not_configured_without_credentials():
    get_settings.cache_clear()
    with pytest.raises(asc.AscNotConfigured):
        asc.AppStoreConnectClient(session=FakeAsc())


def test_token_is_es256_with_apple_required_claims(asc_env):
    c = asc.AppStoreConnectClient(session=FakeAsc())
    token = c.token(["POST /v1/passTypeIds"])
    header = jwt.get_unverified_header(token)
    assert header == {"alg": "ES256", "kid": "2X9R4HXF34", "typ": "JWT"}
    claims = jwt.decode(token, asc_env["public_key"], algorithms=["ES256"],
                        audience=asc.AUDIENCE)
    assert claims["iss"] == "57246542-96fe-1a63-e053-0824d011072a"
    assert claims["aud"] == "appstoreconnect-v1"
    assert claims["scope"] == ["POST /v1/passTypeIds"]
    # Apple rejects anything more than 20 minutes out.
    assert 0 < claims["exp"] - claims["iat"] <= 20 * 60


# ---------------------------------------------------------------- request shapes

def test_create_pass_type_id_body(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    r = c.create_pass_type_id("pass.io.superwave.acme", "Acme Deal Status")
    assert r.ok and r.status == 201
    body = fake.calls[-1]["json"]
    assert body == {"data": {"type": "passTypeIds", "attributes": {
        "identifier": "pass.io.superwave.acme", "name": "Acme Deal Status"}}}
    assert fake.calls[-1]["headers"]["Authorization"].startswith("Bearer ")


def test_identifier_must_be_pass_prefixed(asc_env):
    c = asc.AppStoreConnectClient(session=FakeAsc())
    with pytest.raises(ValueError):
        c.create_pass_type_id("io.superwave.acme", "Acme")


def test_create_certificate_sends_relationship_not_identifier(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    _, csr_pem = asc.generate_key_and_csr("pass.io.superwave.acme", "Superwave")
    r = c.create_certificate(csr_pem, "rid-1")
    assert r.ok
    data = fake.calls[-1]["json"]["data"]
    assert data["attributes"]["certificateType"] == "PASS_TYPE_ID"
    assert data["attributes"]["csrContent"].startswith("-----BEGIN CERTIFICATE REQUEST-----")
    # The relationship carries the opaque resource id, never the 'pass.' string.
    assert data["relationships"]["passTypeId"]["data"] == {"type": "passTypeIds", "id": "rid-1"}


def test_nfc_flag_switches_certificate_type(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    _, csr_pem = asc.generate_key_and_csr("pass.io.superwave.acme", "Superwave")
    c.create_certificate(csr_pem, "rid-1", with_nfc=True)
    assert fake.calls[-1]["json"]["data"]["attributes"]["certificateType"] == "PASS_TYPE_ID_WITH_NFC"


# ---------------------------------------------------------------- csr + bundling

def test_generated_csr_is_valid_and_carries_the_identifier(asc_env):
    key_pem, csr_pem = asc.generate_key_and_csr("pass.io.superwave.acme", "Superwave")
    csr = x509.load_pem_x509_csr(csr_pem.encode())
    assert csr.is_signature_valid
    assert csr.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "pass.io.superwave.acme"
    key = serialization.load_pem_private_key(key_pem, None)
    assert key.key_size == 2048


def test_p12_round_trips(asc_env):
    key_pem, csr_pem = asc.generate_key_and_csr("pass.io.superwave.acme", "Superwave")
    csr = x509.load_pem_x509_csr(csr_pem.encode())
    cert_pem = asc.certificate_pem_from_content(_signed_cert_b64(csr.public_key()))
    blob = asc.bundle_p12(key_pem, cert_pem, "hunter2", "pass.io.superwave.acme")
    key, cert, _ = pkcs12.load_key_and_certificates(blob, b"hunter2")
    assert key is not None and cert is not None


# ---------------------------------------------------------------- orchestration

def test_provision_client_end_to_end_and_vault_layout(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    material = c.provision_client("acme", "Acme Deal Status")

    assert material.pass_type_identifier == "pass.io.superwave.acme"
    assert material.asc_resource_id == "rid-1"
    assert material.certificate_id == "cert-1"
    assert material.expiration_date.startswith("2027-")
    assert material.p12_password  # generated, not blank

    # The private key is never sent to Apple - only the CSR is.
    sent = json.dumps([c["json"] for c in fake.calls])
    assert "PRIVATE KEY" not in sent

    target = asc.write_to_vault(material, asc_env["vault"])
    names = sorted(p.name for p in target.iterdir())
    assert names == ["acme.key", "acme.p12", "acme.pem", "manifest.json", "p12_password"]
    assert (target / "acme.key").stat().st_mode & 0o777 == 0o600
    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["pass_type_identifier"] == "pass.io.superwave.acme"
    assert manifest["asc_resource_id"] == "rid-1"


def test_rotate_reuses_the_identifier(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    c.provision_client("acme", "Acme Deal Status")
    before = len(fake.pass_type_ids)
    rotated = c.provision_client("acme", "Acme Deal Status", reuse_resource_id="rid-1")
    assert len(fake.pass_type_ids) == before  # no new identifier created
    assert rotated.asc_resource_id == "rid-1"
    assert all(c["url"].endswith("/v1/certificates") or c["method"] == "GET"
               for c in fake.calls[2:])


def test_duplicate_identifier_surfaces_as_conflict(asc_env):
    fake = FakeAsc()
    c = asc.AppStoreConnectClient(session=fake)
    c.provision_client("acme", "Acme")
    with pytest.raises(asc.AscError) as exc:
        c.provision_client("acme", "Acme")
    assert exc.value.result.conflict


def test_api_errors_are_reported_not_swallowed(asc_env):
    fake = FakeAsc()
    fake.fail[("POST", "/v1/certificates")] = FakeResp(403, {"errors": [
        {"code": "FORBIDDEN_ERROR", "title": "not permitted", "detail": "requires Admin"}]})
    c = asc.AppStoreConnectClient(session=fake)
    with pytest.raises(asc.AscError) as exc:
        c.provision_client("acme", "Acme")
    assert exc.value.result.status == 403
    assert "requires Admin" in exc.value.result.error


def test_rate_limit_is_flagged(asc_env):
    fake = FakeAsc()
    fake.fail[("GET", "/v1/passTypeIds")] = FakeResp(429, {"errors": [{"code": "RATE_LIMIT"}]})
    c = asc.AppStoreConnectClient(session=fake)
    assert c.list_pass_type_ids().rate_limited
