"""Small crypto helpers. Everything is derived from APP_SECRET_KEY (env only)."""
import base64
import hashlib
import hmac

from cryptography.fernet import Fernet

from .config import get_settings


class SecretNotConfigured(RuntimeError):
    pass


def _secret() -> bytes:
    key = get_settings().app_secret_key
    if len(key) < 32:
        raise SecretNotConfigured("APP_SECRET_KEY must be set to at least 32 random characters")
    return key.encode()


def _hmac(purpose: str, value: str) -> str:
    return hmac.new(_secret(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def apple_auth_token(serial_number: str) -> str:
    """Per-pass authenticationToken. Deterministic, unique per serial, never stored."""
    return _hmac("apple-pass-auth", serial_number)


def check_apple_auth(serial_number: str, authorization_header: str | None) -> bool:
    if not authorization_header or not authorization_header.startswith("ApplePass "):
        return False
    return hmac.compare_digest(authorization_header[len("ApplePass "):].strip(), apple_auth_token(serial_number))


def device_library_hash(device_library_identifier: str) -> str:
    return _hmac("apple-device-library", device_library_identifier)


def google_callback_token() -> str:
    """Unguessable path segment for the Google callback URL. Google only ever calls the URL we
    gave it on the class, so the path itself is a shared secret and the first line of defence."""
    return _hmac("google-callback", "v1")[:32]


def check_google_callback_token(token: str) -> bool:
    return hmac.compare_digest(token, google_callback_token())


def suppress_token(serial_number: str) -> str:
    """Per-pass token for the 'stop updates' link printed on the pass itself."""
    return _hmac("pass-suppress", serial_number)[:32]


def check_suppress_token(serial_number: str, token: str) -> bool:
    return hmac.compare_digest(token, suppress_token(serial_number))


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"push-token-enc:" + _secret()).digest()))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


def image_sig(spec: str) -> str:
    return _hmac("public-image", spec)[:24]


def check_image_sig(spec: str, sig: str) -> bool:
    return hmac.compare_digest(sig.encode(), image_sig(spec).encode())


def test_pass_token(store_id: int, user_id: int) -> str:
    return f"{store_id}-{user_id}-{_hmac('test-pass', f'{store_id}:{user_id}')[:32]}"


def check_test_pass_token(token: str) -> tuple[int, int] | None:
    parts = token.split("-")
    if len(parts) != 3 or not (parts[0].isdecimal() and parts[1].isdecimal()):
        return None
    ids = int(parts[0]), int(parts[1])
    return ids if hmac.compare_digest(token.encode(), test_pass_token(*ids).encode()) else None


def agent_confirmation(what: str) -> str:
    """Proves an agent previewed exactly this update before asking to send it."""
    return _hmac("agent-send", what)[:32]


def new_webhook_secret() -> str:
    """A per-endpoint shared secret the client puts in their sender. Shown once, stored encrypted."""
    import secrets
    return "whsec_" + secrets.token_urlsafe(32)


def webhook_signature(secret: str, raw: bytes) -> str:
    """HMAC-SHA256 of the raw request body, hex. Senders put it in X-Signature: sha256=<hex>."""
    return hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def check_webhook_auth(secret: str, raw: bytes, *, authorization: str | None, signature: str | None) -> bool:
    """Accept either a bearer secret or an HMAC signature of the body. Constant-time either way."""
    if authorization and authorization.startswith("Bearer "):
        if hmac.compare_digest(authorization[len("Bearer "):].strip(), secret):
            return True
    if signature:
        want = webhook_signature(secret, raw)
        for part in signature.split():  # "sha256=<hex>" or several space-separated candidates
            cand = part.split("=", 1)[1] if "=" in part else part
            if hmac.compare_digest(cand.strip(), want):
                return True
    return False
