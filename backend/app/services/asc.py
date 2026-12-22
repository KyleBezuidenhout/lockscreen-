"""App Store Connect API: mint one Pass Type ID + signing certificate per client.

Trust model: the client's RSA private key is generated here and never leaves this process
except to the vault directory. Apple only ever sees the CSR and only ever returns the public
certificate, so a compromise of the Apple account cannot yield a client's signing key.

Auth is an ES256 JWT signed with the team API key's .p8. The key MUST be a *Team* key with the
Admin role: individual keys cannot call the Provisioning endpoints that own passTypeIds and
certificates. There is no sandbox - every call here hits production.
"""
import base64
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from ..config import Settings, get_settings

API = "https://api.appstoreconnect.apple.com"
AUDIENCE = "appstoreconnect-v1"
# Apple rejects tokens that expire more than 20 minutes out; stay well inside it.
TOKEN_TTL_SECONDS = 10 * 60

PASS_TYPE_ID = "PASS_TYPE_ID"
PASS_TYPE_ID_WITH_NFC = "PASS_TYPE_ID_WITH_NFC"


class AscNotConfigured(RuntimeError):
    pass


class AscError(RuntimeError):
    def __init__(self, result: "AscResult"):
        super().__init__(f"{result.action} failed ({result.status}): {result.error}")
        self.result = result


@dataclass
class AscResult:
    ok: bool
    status: int
    action: str
    data: dict = field(default_factory=dict)
    error: str = ""

    @property
    def conflict(self) -> bool:
        """409 on POST /v1/passTypeIds means the identifier is already taken - globally, not just
        on our team. Callers treat it as 'pick another slug', not as a retryable failure."""
        return self.status == 409

    @property
    def rate_limited(self) -> bool:
        return self.status == 429


@dataclass
class ClientMaterial:
    """Everything one client needs, ready for the vault."""
    slug: str
    pass_type_identifier: str
    asc_resource_id: str
    certificate_id: str
    serial_number: str
    expiration_date: str
    private_key_pem: bytes
    certificate_pem: bytes
    p12: bytes
    p12_password: str

    def manifest(self) -> dict:
        return {
            "slug": self.slug,
            "pass_type_identifier": self.pass_type_identifier,
            "asc_resource_id": self.asc_resource_id,
            "certificate_id": self.certificate_id,
            "serial_number": self.serial_number,
            "expiration_date": self.expiration_date,
        }


def _error_text(resp) -> str:
    try:
        errors = resp.json().get("errors", [])
    except Exception:  # noqa: BLE001
        return resp.text[:500]
    if not errors:
        return resp.text[:500]
    return " | ".join(
        f"{e.get('code', '')} {e.get('title', '')}: {e.get('detail', '')}".strip() for e in errors
    )[:1000]


# ---------------------------------------------------------------- key + CSR

def generate_key_and_csr(identifier: str, organization: str) -> tuple[bytes, str]:
    """Return (private key PEM, CSR PEM). Apple wants a 2048-bit RSA key for pass certificates."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, identifier),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
        ]))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return key_pem, csr.public_bytes(serialization.Encoding.PEM).decode()


def certificate_pem_from_content(certificate_content: str) -> bytes:
    """`certificateContent` comes back as base64-wrapped DER. Normalise it to PEM."""
    der = base64.b64decode(certificate_content)
    try:
        cert = x509.load_der_x509_certificate(der)
    except ValueError:
        cert = x509.load_pem_x509_certificate(der)
    return cert.public_bytes(serialization.Encoding.PEM)


def bundle_p12(key_pem: bytes, cert_pem: bytes, password: str, friendly_name: str) -> bytes:
    key = serialization.load_pem_private_key(key_pem, None)
    cert = x509.load_pem_x509_certificate(cert_pem)
    encryption = (
        serialization.BestAvailableEncryption(password.encode())
        if password else serialization.NoEncryption()
    )
    return pkcs12.serialize_key_and_certificates(
        friendly_name.encode(), key, cert, None, encryption
    )


# ---------------------------------------------------------------- client

class AppStoreConnectClient:
    def __init__(self, settings: Settings | None = None, session: Any = None):
        self.s = settings or get_settings()
        if not self.s.asc_configured:
            raise AscNotConfigured(
                "ASC_ISSUER_ID, ASC_KEY_ID and ASC_PRIVATE_KEY_PATH are required. The .p8 downloads "
                "exactly once from App Store Connect > Users and Access > Integrations."
            )
        self._p8 = Path(self.s.asc_private_key_path).read_text()
        if session is None:
            import httpx
            session = httpx.Client(timeout=30.0)
        self._session = session

    # -- auth

    def token(self, scope: list[str] | None = None) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.s.asc_issuer_id,
            "iat": now,
            "exp": now + TOKEN_TTL_SECONDS,
            "aud": AUDIENCE,
        }
        if scope:
            payload["scope"] = scope
        return jwt.encode(payload, self._p8, algorithm="ES256",
                          headers={"kid": self.s.asc_key_id, "typ": "JWT"})

    def _request(self, method: str, path: str, action: str, body: dict | None = None,
                 params: dict | None = None) -> AscResult:
        scope = [f"{method} {path.split('?')[0]}"]
        resp = self._session.request(
            method, f"{API}{path}",
            headers={"Authorization": f"Bearer {self.token(scope)}",
                     "Content-Type": "application/json"},
            json=body, params=params,
        )
        ok = 200 <= resp.status_code < 300
        if not ok:
            return AscResult(False, resp.status_code, action, error=_error_text(resp))
        data = resp.json() if resp.content else {}
        return AscResult(True, resp.status_code, action, data=data)

    # -- pass type ids

    def create_pass_type_id(self, identifier: str, name: str) -> AscResult:
        """POST /v1/passTypeIds. `identifier` must start with 'pass.' and is permanent and
        globally unique; `name` is the human label in the account."""
        if not identifier.startswith("pass."):
            raise ValueError(f"pass type identifier must start with 'pass.': {identifier!r}")
        return self._request("POST", "/v1/passTypeIds", "create_pass_type_id", {
            "data": {
                "type": "passTypeIds",
                "attributes": {"identifier": identifier, "name": name},
            }
        })

    def list_pass_type_ids(self, limit: int = 200) -> AscResult:
        return self._request("GET", "/v1/passTypeIds", "list_pass_type_ids",
                             params={"limit": limit})

    def certificates_for_pass_type_id(self, resource_id: str) -> AscResult:
        return self._request("GET", f"/v1/passTypeIds/{resource_id}/certificates",
                             "list_certificates")

    # -- certificates

    def create_certificate(self, csr_pem: str, pass_type_resource_id: str,
                           with_nfc: bool = False) -> AscResult:
        """POST /v1/certificates.

        The link to the pass type is a *relationship object carrying the opaque resource id*,
        not the 'pass.' identifier string. Passing the string is the single most common cause
        of a 409/422 here.
        """
        return self._request("POST", "/v1/certificates", "create_certificate", {
            "data": {
                "type": "certificates",
                "attributes": {
                    "certificateType": PASS_TYPE_ID_WITH_NFC if with_nfc else PASS_TYPE_ID,
                    "csrContent": csr_pem,
                },
                "relationships": {
                    "passTypeId": {"data": {"type": "passTypeIds", "id": pass_type_resource_id}},
                },
            }
        })

    # -- orchestration

    def provision_client(self, slug: str, display_name: str, *, with_nfc: bool = False,
                         p12_password: str = "", reuse_resource_id: str = "") -> ClientMaterial:
        """Full per-client flow: keypair -> Pass Type ID -> certificate -> .p12.

        Pass `reuse_resource_id` to rotate an expiring certificate without recreating the
        identifier (the identifier is permanent and installed passes are bound to it).
        """
        identifier = self.pass_type_identifier(slug)
        key_pem, csr_pem = generate_key_and_csr(identifier, self.s.org_legal_name)

        if reuse_resource_id:
            resource_id = reuse_resource_id
        else:
            created = self.create_pass_type_id(identifier, display_name)
            if not created.ok:
                raise AscError(created)
            resource_id = created.data["data"]["id"]

        issued = self.create_certificate(csr_pem, resource_id, with_nfc=with_nfc)
        if not issued.ok:
            raise AscError(issued)

        attrs = issued.data["data"]["attributes"]
        cert_pem = certificate_pem_from_content(attrs["certificateContent"])
        password = p12_password or secrets.token_urlsafe(24)
        return ClientMaterial(
            slug=slug,
            pass_type_identifier=identifier,
            asc_resource_id=resource_id,
            certificate_id=issued.data["data"]["id"],
            serial_number=attrs.get("serialNumber", ""),
            expiration_date=attrs.get("expirationDate", ""),
            private_key_pem=key_pem,
            certificate_pem=cert_pem,
            p12=bundle_p12(key_pem, cert_pem, password, identifier),
            p12_password=password,
        )

    def pass_type_identifier(self, slug: str) -> str:
        prefix = self.s.asc_pass_type_prefix.rstrip(".")
        return f"{prefix}.{slug}"


# ---------------------------------------------------------------- vault

def write_to_vault(material: ClientMaterial, vault_dir: Path) -> Path:
    """Write the client's material 0600 under <vault>/clients/<slug>/ and return that directory.

    This is a local-filesystem stand-in for the real secret store: the file layout is what
    matters, so swapping in a vault backend is a change of this function only.
    """
    target = vault_dir / "clients" / material.slug
    target.mkdir(parents=True, exist_ok=True)
    target.chmod(0o700)
    files = {
        f"{material.slug}.key": material.private_key_pem,
        f"{material.slug}.pem": material.certificate_pem,
        f"{material.slug}.p12": material.p12,
        "p12_password": material.p12_password.encode(),
        "manifest.json": json.dumps(material.manifest(), indent=2).encode(),
    }
    for name, data in files.items():
        path = target / name
        path.write_bytes(data)
        path.chmod(0o600)
    return target
