"""APNs pushes for Wallet pass updates.

Wallet uses certificate-based TLS with the pass type ID certificate, the empty payload `{}`,
topic = pass type id, and always the production gateway. A 200 means APNs ACCEPTED the
signal; it does not mean the device fetched the pass. That is recorded separately when the
device calls GET /v1/passes/... on our web service.
"""
import atexit
import os
import shutil
import tempfile
from dataclasses import dataclass

import httpx
from cryptography.hazmat.primitives import serialization

from ..config import Settings, get_settings
from .apple_pass import load_signing_material


@dataclass
class ApnsResult:
    ok: bool
    status: int
    reason: str = ""
    apns_id: str = ""

    @property
    def token_dead(self) -> bool:
        return self.status == 410 or self.reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic")


_tmpdir: str | None = None


def _pem_files(s: Settings) -> tuple[str, str]:
    """httpx needs files; write the signing cert/key as 0600 PEM in a private temp dir, removed at exit."""
    global _tmpdir
    if _tmpdir is None:
        _tmpdir = tempfile.mkdtemp(prefix="apns-")
        os.chmod(_tmpdir, 0o700)
        atexit.register(shutil.rmtree, _tmpdir, True)
    m = load_signing_material(s)
    cert_path, key_path = os.path.join(_tmpdir, "cert.pem"), os.path.join(_tmpdir, "key.pem")
    for path, data in ((cert_path, m.cert.public_bytes(serialization.Encoding.PEM)),
                       (key_path, m.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    return cert_path, key_path


class ApnsClient:
    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        self.s = settings or get_settings()
        self.client = client or httpx.Client(http2=True, cert=_pem_files(self.s), timeout=15)

    def send_pass_update(self, push_token: str) -> ApnsResult:
        try:
            resp = self.client.post(f"{self.s.apns_host}/3/device/{push_token}", content=b"{}",
                                    headers={"apns-topic": self.s.apple_pass_type_id})
        except httpx.HTTPError as exc:
            return ApnsResult(False, 0, f"network error: {exc}")
        reason = ""
        if resp.status_code != 200:
            try:
                reason = resp.json().get("reason", "")
            except Exception:  # noqa: BLE001
                reason = resp.text[:200]
        return ApnsResult(resp.status_code == 200, resp.status_code, reason, resp.headers.get("apns-id", ""))

    def close(self) -> None:
        self.client.close()
