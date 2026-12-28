"""Data model. Every client is a Store; everything a client owns hangs off its store_id."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_serial() -> str:
    return uuid.uuid4().hex


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))


class Store(Base):
    __tablename__ = "stores"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")  # active | suspended
    website: Mapped[str] = mapped_column(String(300), default="", server_default="")
    support_email: Mapped[str] = mapped_column(String(320), default="", server_default="")
    about: Mapped[str] = mapped_column(String(600), default="", server_default="")
    # The client confirmed that everyone they add has agreed to receive pass updates.
    consent_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    onboarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The public join page is /c/<join_code>. It ends up on printed QR codes, so it never changes.
    join_code: Mapped[str | None] = mapped_column(String(60), unique=True)
    join_open: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Most notifying pushes one pass may receive in 24h before the rest go in quietly. Google's own
    # ceiling is 3 per pass per day; a higher value risks bouncing off Google on the Android side.
    notify_cap: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


class User(Base):
    """store_id is None for the Superwave admin, who opens clients through the session instead."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invite(Base):
    """A single-use emailed link. Only the hash of its token is stored."""
    __tablename__ = "invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), default="client")  # client | reset | admin
    email: Mapped[str] = mapped_column(String(320), index=True)
    business_name: Mapped[str] = mapped_column(String(100), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    acting_store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"))  # admin only
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("store_id", "email"),
        CheckConstraint("points_balance >= 0", name="ck_member_balance_nonnegative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    email: Mapped[str | None] = mapped_column(String(320))  # optional when added by hand
    first_name: Mapped[str] = mapped_column(String(100), default="")
    last_name: Mapped[str] = mapped_column(String(100), default="")
    external_customer_id: Mapped[str | None] = mapped_column(String(100))  # stand-in for a Shopify customer id
    # Public, unguessable id used for the pass serial number and the install page URL.
    serial_number: Mapped[str] = mapped_column(String(64), unique=True, default=new_serial)
    # Cached balance. Only ever written by services.ledger inside the same transaction as the ledger row.
    points_balance: Mapped[int] = mapped_column(Integer, default=0)
    lifetime_points: Mapped[int] = mapped_column(Integer, default=0)
    # Latest operator message shown on the pass (Apple back field with changeMessage / Google message).
    pass_message: Mapped[str | None] = mapped_column(String(300))
    # Passive lock-screen surface. Near this moment iOS shows the pass on the lock screen on its own:
    # no APNs push, no notification sent, nothing spent from the 3-per-pass-per-day notification budget.
    pass_relevant_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the holder uses the pass's own "stop updates" link. Pass content still refreshes on
    # demand; what stops is every notifying push (APNs signal and Google TEXT_AND_NOTIFY).
    updates_suppressed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the client's CRM was last told by services/crm.py. Null: never told anything.
    crm_has_pass: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")  # manual | import | join
    # join: the customer ticked the box themselves. import: the client confirmed it for the whole file.
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    passes: Mapped[list["WalletPass"]] = relationship(back_populates="member")

    @property
    def display_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip() or self.email or "Member"

    @property
    def updates_suppressed(self) -> bool:
        return self.updates_suppressed_at is not None


class Order(Base):
    """A manually created test order standing in for a Shopify order."""
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("store_id", "external_order_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    external_order_id: Mapped[str] = mapped_column(String(100))
    total_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LedgerEntry(Base):
    """Append-only. Rows are never updated or deleted."""
    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("store_id", "idempotency_key", name="uq_ledger_idempotency"),
        CheckConstraint("(kind = 'earn' AND points > 0) OR (kind = 'redeem' AND points < 0) OR kind = 'adjust'",
                        name="ck_ledger_sign"),
        CheckConstraint("balance_after >= 0", name="ck_ledger_balance_after_nonnegative"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    points: Mapped[int] = mapped_column(Integer)
    balance_after: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    source_type: Mapped[str] = mapped_column(String(50))
    source_id: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PassTemplate(Base):
    """One shared pass definition that feeds both the Apple and Google renderers."""
    __tablename__ = "pass_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), unique=True)
    brand_name: Mapped[str] = mapped_column(String(100), default="Maison Noir")
    program_name: Mapped[str] = mapped_column(String(100), default="Maison Noir Rewards")
    description: Mapped[str] = mapped_column(String(200), default="Maison Noir loyalty card")
    background_color: Mapped[str] = mapped_column(String(7), default="#292c26")
    foreground_color: Mapped[str] = mapped_column(String(7), default="#ffffff")
    label_color: Mapped[str] = mapped_column(String(7), default="#e76338")
    balance_label: Mapped[str] = mapped_column(String(40), default="POINTS")
    tier_label: Mapped[str] = mapped_column(String(40), default="TIER")
    show_member_name: Mapped[bool] = mapped_column(Boolean, default=True)
    show_member_since: Mapped[bool] = mapped_column(Boolean, default=True)
    # {"Bronze": 0, "Silver": 500, "Gold": 1500}: tier by lifetime points
    tier_thresholds: Mapped[dict] = mapped_column(JSON, default=lambda: {"Bronze": 0, "Silver": 500, "Gold": 1500})
    # Passive lock-screen geofences, shared by every member's pass:
    # [{"latitude": -26.2041, "longitude": 28.0473, "relevantText": "Welcome to Maison Noir"}]
    pass_locations: Mapped[list] = mapped_column(JSON, default=list)
    # Metres. How near the device must be before a pass_locations entry surfaces the pass.
    pass_max_distance: Mapped[int | None] = mapped_column(Integer)
    logo_asset: Mapped[str | None] = mapped_column(String(200))  # filename under STORAGE_DIR/assets
    icon_asset: Mapped[str | None] = mapped_column(String(200))
    hero_asset: Mapped[str | None] = mapped_column(String(200))
    show_balance: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    show_tier: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    custom_fields: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")  # [{"label","value"}]
    # Blocks (services/design.py). Null for designs published before blocks: derived from the columns above.
    layout: Mapped[dict | None] = mapped_column(JSON)
    # The columns above are what is LIVE. Unpublished studio edits wait here.
    draft: Mapped[dict | None] = mapped_column(JSON)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Google classes can never be deleted or renamed, so this is random and never changes.
    google_class_suffix: Mapped[str | None] = mapped_column(String(80), unique=True)
    google_error: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    google_class_synced_version: Mapped[int | None] = mapped_column(Integer)
    google_callback_synced_url: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SavedDesign(Base):
    """A named design to start from again. Shared ones come from the admin and every client sees them."""
    __tablename__ = "saved_designs"
    __table_args__ = (UniqueConstraint("store_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(60))
    design: Mapped[dict] = mapped_column(JSON)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SavedMessage(Base):
    """An update a client sends often."""
    __tablename__ = "saved_messages"
    __table_args__ = (UniqueConstraint("store_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(60), default="")
    message: Mapped[str] = mapped_column(String(300), default="")
    link: Mapped[dict | None] = mapped_column(JSON)


class PastDesign(Base):
    """Every pass ever published, plus drafts that were set aside, so nothing is lost by moving on."""
    __tablename__ = "past_designs"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    version: Mapped[int | None] = mapped_column(Integer)  # null = a draft that was never published
    design: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WalletPass(Base):
    __tablename__ = "wallet_passes"
    __table_args__ = (UniqueConstraint("member_id", "platform"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    platform: Mapped[str] = mapped_column(String(10))  # "apple" | "google"
    identifier: Mapped[str] = mapped_column(String(200), unique=True)  # Apple serial / Google object id
    # Apple: changes whenever the rendered content changes; drives passesUpdatedSince + Last-Modified.
    content_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # What the platform last CONFIRMED (Google API 2xx / Apple device fetched the pass).
    confirmed_balance: Mapped[int | None] = mapped_column(Integer)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    google_has_users: Mapped[bool | None] = mapped_column(Boolean)
    # The published design version this customer's pass was last confirmed on.
    design_version: Mapped[int | None] = mapped_column(Integer)
    # Set from a Google `del` callback; cleared by a later `save`. Apple removal needs no column:
    # it is the absence of AppleRegistration rows.
    google_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # platform "wallet" only (services/walletwallet.py): one row for both phones, where google_has_users
    # means "on any phone".
    apple_devices: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    google_saves: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_note: Mapped[str | None] = mapped_column(Text)   # the notification the pass carries now
    quiet_note: Mapped[str | None] = mapped_column(Text)  # a newer message that went out silently
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    member: Mapped[Member] = relationship(back_populates="passes")
    registrations: Mapped[list["AppleRegistration"]] = relationship(back_populates="wallet_pass")


class TestPass(Base):
    """A designer's own test pass at the wallet service."""
    __test__ = False  # not a pytest class
    __tablename__ = "test_passes"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    identifier: Mapped[str | None] = mapped_column(String(200))


class AppleDevice(Base):
    __tablename__ = "apple_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    # HMAC of the deviceLibraryIdentifier: we can look it up but never store the raw value.
    device_library_hash: Mapped[str] = mapped_column(String(64), unique=True)
    push_token_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted APNs push token
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    registrations: Mapped[list["AppleRegistration"]] = relationship(back_populates="device")


class AppleRegistration(Base):
    """A device registered for updates to a pass. A member can have many devices."""
    __tablename__ = "apple_registrations"
    __table_args__ = (UniqueConstraint("device_id", "pass_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("apple_devices.id", ondelete="CASCADE"))
    pass_id: Mapped[int] = mapped_column(ForeignKey("wallet_passes.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[AppleDevice] = relationship(back_populates="registrations")
    wallet_pass: Mapped[WalletPass] = relationship(back_populates="registrations")


class GoogleCallbackNonce(Base):
    """Google warns that callbacks may be delivered more than once and says to dedupe on nonce."""
    __tablename__ = "google_callback_nonces"
    nonce: Mapped[str] = mapped_column(String(128), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PushJob(Base):
    __tablename__ = "push_jobs"
    __table_args__ = (UniqueConstraint("store_id", "key", name="uq_push_job_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | done | error
    member_ids: Mapped[list] = mapped_column(JSON)
    message: Mapped[str | None] = mapped_column(String(300))
    title: Mapped[str | None] = mapped_column(String(60))  # null = the pass title
    link: Mapped[dict | None] = mapped_column(JSON)
    silent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # no notification
    key: Mapped[str | None] = mapped_column(String(64))  # one per send, so a repeat request sends nothing
    summary: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryEvent(Base):
    """Every wallet platform call and device callback, with what the platform actually said.

    outcome:
      confirmed: the platform accepted the call (Google API 2xx, APNs 200) or the device fetched the pass
      failed:    the platform rejected the call or it errored; nothing was delivered
      skipped:   not attempted (platform not configured, no registered devices, ...)
      info:      device callbacks / logs
    """
    __tablename__ = "delivery_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("push_jobs.id"), index=True)
    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"), index=True)
    platform: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(50))
    outcome: Mapped[str] = mapped_column(String(10))
    detail: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentClient(Base):
    """An app that registered itself to connect (Claude, ChatGPT). Registering alone gives it nothing."""
    __tablename__ = "agent_clients"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    info: Mapped[str] = mapped_column(Text)  # encrypted: it can hold the app's own secret
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentAccess(Base):
    """One person let one app work on one client's passes. The switches are read on every call."""
    __tablename__ = "agent_access"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    client_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(80))
    host: Mapped[str] = mapped_column(String(200))
    can_publish: Mapped[bool] = mapped_column(Boolean, default=False)
    can_notify: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_edit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentToken(Base):
    """Only the hash is stored. A refresh gives a new pair, and the old refresh token soon stops working."""
    __tablename__ = "agent_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    access_id: Mapped[int] = mapped_column(ForeignKey("agent_access.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # access | refresh
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def new_slug() -> str:
    return uuid.uuid4().hex


class WebhookEndpoint(Base):
    """One inbound URL a client gives to an outside system (Salesforce, n8n, their CRM). The outside
    system POSTs a status change here; the rules below turn it into a pass update. The URL is
    /hook/<slug>; the slug is unguessable and the secret signs or bears the request."""
    __tablename__ = "webhook_endpoints"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    slug: Mapped[str] = mapped_column(String(64), unique=True, default=new_slug)
    secret_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted shared secret (whsec_...)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # When a rule asks to notify but the pass is already at its 24h cap: true rejects the call (429,
    # nothing applied) so the caller's workflow sees it did not fire; false applies the change and
    # lets the message go in quietly, like the studio does.
    reject_on_limit: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Dotted path to a stable id in the payload (e.g. "event.id"), so a redelivered webhook is a
    # no-op. Null falls back to a hash of the body.
    idempotency_path: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_called_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookRule(Base):
    """One client-defined rule under an endpoint: when the inbound JSON matches, find the member it
    is about and apply an update. All paths are the client's own, so the system adapts to whatever
    shape they send. `config` is validated by services.automations.RuleConfig before it is stored."""
    __tablename__ = "webhook_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)  # first match wins, lowest first
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    config: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CrmTarget(Base):
    """Where to tell a client's own system who has their pass (services/crm.py). One per client."""
    __tablename__ = "crm_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), unique=True)
    url_enc: Mapped[str] = mapped_column(Text)  # these addresses often carry a key, so it is kept like one
    secret_enc: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CrmEvent(Base):
    """One message to a client's system. The customer's details are read when it is sent, not stored here."""
    __tablename__ = "crm_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_serial)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # pass.added | pass.removed
    status: Mapped[str] = mapped_column(String(10), default="waiting", index=True)  # waiting | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
