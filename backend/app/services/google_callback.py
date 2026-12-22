"""Verification and parsing of Google Wallet save/delete callbacks.

Google POSTs to the `callbackOptions.url` we set on the loyalty class whenever a user saves or
deletes one of its objects. The body is an ECv2SigningOnly envelope (the Google Pay token format);
the pass event itself is the JSON string in `signedMessage`, with `classId`, `objectId`,
`eventType` ("save" | "del"), `expTimeMillis` and `nonce`.

Google's own sample verifies this with Tink's `PaymentMethodTokenRecipient`, which is Java-only, so
the ECDSA work is done here with `cryptography`.

TWO INDEPENDENT CONTROLS guard the endpoint:
  1. an unguessable token in the URL path, derived from APP_SECRET_KEY: always enforced, and on its
     own enough to keep strangers out, since the URL is only ever given to Google;
  2. the signature check below, enforced only when GOOGLE_CALLBACK_REQUIRE_SIGNATURE is true.

The signature construction follows Google's published ECv2 scheme, but it has NOT been checked
against live Google traffic. The unit tests prove it is self-consistent, not that it matches
Google byte for byte. So it defaults to OFF: every callback is verified and the result is written
to the delivery events either way, and once a real callback is seen there as "verified" the
requirement can be turned on.
"""
import base64
import json
import struct
import threading
import time
from dataclasses import dataclass

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from ..config import Settings, get_settings

KEY_CACHE_SECONDS = 3600


class CallbackError(ValueError):
    """The body is not a callback envelope at all; nothing can be done with it."""


@dataclass
class CallbackMessage:
    class_id: str
    object_id: str
    event_type: str  # "save" | "del"
    exp_time_millis: int
    nonce: str
    verified: bool
    reason: str

    @property
    def expired(self) -> bool:
        return bool(self.exp_time_millis) and self.exp_time_millis <= time.time() * 1000


def _length_prefixed(*parts: str) -> bytes:
    """Google's ECv2 to-be-signed form: each part is its UTF-8 bytes behind a 4-byte LE length."""
    out = b""
    for part in parts:
        raw = part.encode()
        out += struct.pack("<I", len(raw)) + raw
    return out


def _load_public_key(b64_spki: str) -> ec.EllipticCurvePublicKey:
    return serialization.load_der_public_key(base64.b64decode(b64_spki))


def _verify(public_key, signature_b64: str, payload: bytes) -> bool:
    try:
        public_key.verify(base64.b64decode(signature_b64), payload, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# ---------------------------------------------------------------- Google's root signing keys
_keys_lock = threading.Lock()
_keys_cache: tuple[float, list[dict]] | None = None


def root_keys(s: Settings) -> list[dict]:
    global _keys_cache
    with _keys_lock:
        if _keys_cache and _keys_cache[0] > time.time():
            return _keys_cache[1]
    resp = httpx.get(s.google_callback_public_keys_url, timeout=10)
    resp.raise_for_status()
    keys = resp.json().get("keys", [])
    with _keys_lock:
        _keys_cache = (time.time() + KEY_CACHE_SECONDS, keys)
    return keys


def reset_key_cache() -> None:
    global _keys_cache
    with _keys_lock:
        _keys_cache = None


def set_key_cache(keys: list[dict]) -> None:
    """Used by the tests to stand in for pay.google.com."""
    global _keys_cache
    with _keys_lock:
        _keys_cache = (time.time() + KEY_CACHE_SECONDS, keys)


# ---------------------------------------------------------------- verification
def _check_signature(envelope: dict, signed_message: str, s: Settings) -> tuple[bool, str]:
    protocol = envelope.get("protocolVersion")
    if protocol != s.google_callback_protocol:
        return False, f"unexpected protocolVersion {protocol!r}"
    isk = envelope.get("intermediateSigningKey") or {}
    signed_key = isk.get("signedKey")
    key_signatures = isk.get("signatures") or []
    signature = envelope.get("signature")
    if not (isinstance(signed_key, str) and key_signatures and isinstance(signature, str)):
        return False, "envelope has no intermediateSigningKey/signature"

    try:
        keys = root_keys(s)
    except Exception as exc:  # noqa: BLE001 - a key-server outage must not look like a forged message
        return False, f"could not fetch Google public keys: {type(exc).__name__}: {exc}"

    # 1. Google's long-lived key signed the intermediate key (no recipient id in this one).
    to_sign = _length_prefixed(s.google_callback_sender_id, protocol, signed_key)
    roots = [pub for pub in (_safe_key(k) for k in keys if k.get("protocolVersion") == protocol) if pub]
    if not any(_verify(pub, sig, to_sign) for pub in roots for sig in key_signatures):
        return False, "intermediate signing key is not signed by any current Google key"

    # 2. The intermediate key signed the message, bound to our recipient id.
    try:
        key_obj = json.loads(signed_key)
        intermediate = _load_public_key(key_obj["keyValue"])
    except Exception as exc:  # noqa: BLE001
        return False, f"unreadable signedKey: {type(exc).__name__}: {exc}"
    expiration = key_obj.get("keyExpiration")
    if expiration and int(expiration) <= time.time() * 1000:
        return False, "intermediate signing key has expired"

    payload = _length_prefixed(s.google_callback_sender_id, s.callback_recipient_id, protocol, signed_message)
    if not _verify(intermediate, signature, payload):
        return False, "message signature does not verify"
    return True, "signature verified"


def _safe_key(entry: dict):
    try:
        return _load_public_key(entry["keyValue"])
    except Exception:  # noqa: BLE001 - one unusable entry must not stop the others
        return None


def parse(body: bytes, s: Settings | None = None) -> CallbackMessage:
    """Raise CallbackError if this is not a callback at all; otherwise always return a message,
    with `verified` saying whether the signature held."""
    s = s or get_settings()
    try:
        envelope = json.loads(body)
    except ValueError as exc:
        raise CallbackError(f"body is not JSON: {exc}") from exc
    if not isinstance(envelope, dict):
        raise CallbackError("body is not a JSON object")

    signed_message = envelope.get("signedMessage")
    if not isinstance(signed_message, str):
        raise CallbackError("envelope has no signedMessage")
    try:
        message = json.loads(signed_message)
    except ValueError as exc:
        raise CallbackError(f"signedMessage is not JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise CallbackError("signedMessage is not a JSON object")

    event_type = str(message.get("eventType", "")).lower()
    if event_type not in ("save", "del"):
        raise CallbackError(f"unknown eventType {message.get('eventType')!r}")

    verified, reason = _check_signature(envelope, signed_message, s)
    try:
        exp = int(message.get("expTimeMillis") or 0)
    except (TypeError, ValueError):
        exp = 0
    return CallbackMessage(
        class_id=str(message.get("classId") or ""),
        object_id=str(message.get("objectId") or ""),
        event_type=event_type,
        exp_time_millis=exp,
        nonce=str(message.get("nonce") or "")[:128],
        verified=verified,
        reason=reason,
    )
