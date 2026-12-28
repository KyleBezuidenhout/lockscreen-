"""All configuration comes from environment variables (or a gitignored backend/.env).

Wallet keys, certificates and service-account files are never stored in the repository. They are
referenced by PATH, or, on a host without a private disk, the Google key comes from a secret variable. See README.md for the full list.
"""
import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://wallet:wallet@127.0.0.1:55441/wallet"

    # Used to derive per-pass Apple auth tokens (HMAC) and to encrypt push tokens at rest.
    # Must be set to a long random value; changing it invalidates installed Apple passes.
    app_secret_key: str = Field(default="", min_length=0)

    # Public HTTPS base URL that phones can reach (a tunnel to the PUBLIC server, port 8001).
    # Example: https://abc.trycloudflare.com  (no trailing slash)
    public_base_url: str = ""

    storage_dir: Path = BACKEND_DIR / "storage"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # The only address that can ever hold the admin account. Clients join by its invites only.
    admin_email: str = ""
    # Where the web app is served. Invite links point here. HTTPS turns on Secure cookies.
    app_base_url: str = "http://localhost:5173"

    # The built web app, served by the admin app when hosted. Empty locally, where Vite serves it.
    web_dir: str = ""
    # Only behind a proxy that always sets X-Real-IP itself (Railway does). Otherwise callers could forge it.
    trust_real_ip: bool = False

    # Superwave's own workspace, created on first start.
    org_name: str = "Maison Noir (internal test)"
    store_name: str = "Maison Noir"
    store_domain: str = "maisonnoir.test"
    points_per_currency_unit: int = 1  # 1 point per 1.00 of order total

    # Google Wallet
    google_issuer_id: str = ""
    google_service_account_file: str = ""  # path to the service-account JSON (outside git)
    google_service_account_json: str = ""  # or the JSON itself
    google_class_suffix: str = "loyalty_v1"
    google_program_logo_url: str = ""  # optional override; else PUBLIC_BASE_URL/assets/...

    # Google save/delete callbacks. The callback URL is PUBLIC_BASE_URL + /google/v1/callback/<token>,
    # where <token> is derived from APP_SECRET_KEY, so the path itself authenticates the caller.
    google_callbacks_enabled: bool = True
    # Signature verification follows Google's published ECv2SigningOnly scheme but has not been
    # checked against live Google traffic. Leave this off until a real callback shows up in the
    # delivery events as verified, then turn it on so unsigned posts are rejected.
    google_callback_require_signature: bool = False
    google_callback_public_keys_url: str = "https://pay.google.com/gp/m/issuer/keys"
    google_callback_sender_id: str = "GooglePayPasses"
    google_callback_protocol: str = "ECv2SigningOnly"
    google_callback_recipient_id: str = ""  # defaults to the issuer id, per Google's sample

    # Apple Wallet: pass signing. Either a .p12 (+ password) or a PEM cert + PEM key.
    apple_pass_type_id: str = ""
    apple_team_id: str = ""
    apple_pass_p12_path: str = ""
    apple_pass_p12_password: str = ""
    apple_pass_cert_path: str = ""
    apple_pass_key_path: str = ""
    apple_pass_key_password: str = ""
    apple_wwdr_cert_path: str = ""  # Apple WWDR G4 intermediate (PEM or DER)

    # Shared demo passes at /go/<name>, for showing iPhone before our own Apple signing exists. JSON:
    # {"name": {"title", "text", "color", "apple": <.pkpass address>, "google": <save address>}}
    demo_passes: dict[str, dict[str, str]] = {}

    # The hosted service that makes every pass, for iPhone and Android (services/walletwallet.py).
    # Once the key is set, our own Google and Apple connections are not used at all.
    walletwallet_api_key: str = ""
    walletwallet_webhook_secret: str = ""  # whsec_...; without it, "on phone" is only checked when a pass updates

    # APNs for pass updates uses the SAME pass type certificate (certificate-based TLS).
    # Wallet passes always use the production APNs gateway, even in development.
    apns_host: str = "https://api.push.apple.com"

    # App Store Connect API: programmatic Pass Type ID + signing certificate issuing.
    # The key must be a TEAM key with the Admin role - individual keys cannot call the
    # Provisioning endpoints. The .p8 downloads exactly once; keep it outside the repo.
    asc_issuer_id: str = ""          # UUID, same for every key on the team
    asc_key_id: str = ""             # 10 chars, e.g. 2X9R4HXF34
    asc_private_key_path: str = ""   # path to AuthKey_<KEYID>.p8
    asc_pass_type_prefix: str = "pass.com.meetautom8"  # per-client id is <prefix>.<slug>
    org_legal_name: str = "Superwave"  # CSR subject organization
    vault_dir: Path = BACKEND_DIR / "vault"  # local stand-in for the real secret store

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """Hosts hand out postgres:// or postgresql://; we use the psycopg 3 driver."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v.removeprefix(prefix)
        return v

    @property
    def hosted(self) -> bool:
        return self.app_base_url.startswith("https://")

    def google_service_account(self) -> dict:
        if self.google_service_account_json:
            return json.loads(self.google_service_account_json)
        return json.loads(Path(self.google_service_account_file).read_text())

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in f"{self.cors_origins},{self.app_base_url}".split(",") if o.strip()]

    @property
    def google_configured(self) -> bool:
        return bool(self.google_issuer_id and (self.google_service_account_file or self.google_service_account_json))

    @property
    def walletwallet_configured(self) -> bool:
        return bool(self.walletwallet_api_key)

    @property
    def passes_configured(self) -> bool:
        return self.walletwallet_configured or self.google_configured

    @property
    def callback_recipient_id(self) -> str:
        return self.google_callback_recipient_id or self.google_issuer_id

    @property
    def public_https_base(self) -> str | None:
        base = self.public_base_url.rstrip("/")
        return base if base.startswith("https://") else None

    @property
    def asc_configured(self) -> bool:
        return bool(self.asc_issuer_id and self.asc_key_id and self.asc_private_key_path)

    @property
    def apple_configured(self) -> bool:
        has_cert = bool(self.apple_pass_p12_path) or bool(self.apple_pass_cert_path and self.apple_pass_key_path)
        return bool(self.apple_pass_type_id and self.apple_team_id and self.apple_wwdr_cert_path and has_cert)


@lru_cache
def get_settings() -> Settings:
    return Settings()
