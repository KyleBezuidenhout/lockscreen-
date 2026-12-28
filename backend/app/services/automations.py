"""Client-defined inbound webhooks: turn an outside status change into one pass update.

An outside system (Salesforce, a CRM, n8n, Zapier) POSTs JSON to /hook/<slug>. Each client writes
rules that say, in their own JSON shape: when does this fire (`match`), which member is it about
(`identify`), and what should change on the pass (`change` + message). Nothing about any one CRM is
built in - the rules read whatever paths the client points at, so the system adapts to what they send.

The actual update reuses the ordinary send path (updates.commit -> push.run_job -> walletwallet.sync),
so the per-pass 24h notify cap is honoured exactly as it is in the studio. What this layer adds is a
machine-readable answer for the caller's workflow: did it fire, and if not, why.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import DeliveryEvent, Member, PushJob, Store, WebhookEndpoint, WebhookRule, utcnow
from ..tenancy import get_template
from . import push
from .updates import Change, UpdateIn, commit, notified_today, plan, store_cap
from .wallet import saved_member_ids

MAX_RULES = 40
MAX_BODY_BYTES = 128 * 1024
TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_.\[\]]+)\s*\}\}")  # {{deal.status}} - resolved from the payload


# ---------------------------------------------------------------- rule configuration (validated on save)
Op = Literal["equals", "not_equals", "exists", "missing", "contains", "one_of", "gt", "lt"]


class MatchCond(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    op: Op = "equals"
    value: Any = None

    @model_validator(mode="after")
    def _needs_value(self) -> "MatchCond":
        if self.op not in ("exists", "missing") and self.value is None:
            raise ValueError(f"the '{self.op}' test needs a value to compare against")
        if self.op == "one_of" and not isinstance(self.value, list):
            raise ValueError("'one_of' needs a list of values")
        return self


class Identify(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    by: Literal["email", "external_id", "serial"] = "email"


class ChangeConfig(BaseModel):
    kind: Literal["none", "level", "set", "add"] = "none"
    level: str = Field(default="", max_length=40)       # fixed target level
    from_path: str = Field(default="", max_length=200)  # read the value/level from the payload instead
    map: dict[str, str] = Field(default_factory=dict)   # route: payload value -> level
    value: int = Field(default=0, ge=0, le=1_000_000)   # fixed points for set/add

    @model_validator(mode="after")
    def _coherent(self) -> "ChangeConfig":
        if self.kind == "level" and not (self.level or (self.from_path and self.map)):
            raise ValueError("a level change needs a fixed level, or a payload field and a status map")
        if self.kind in ("set", "add") and not (self.value or self.from_path):
            raise ValueError(f"a '{self.kind}' change needs a number, or a payload field to read it from")
        return self


class RuleConfig(BaseModel):
    model_config = {"extra": "forbid"}
    match: list[MatchCond] = Field(default_factory=list, max_length=10)  # all must pass (AND); empty = always
    identify: Identify
    change: ChangeConfig = Field(default_factory=ChangeConfig)
    title: str = Field(default="", max_length=200)    # before token expansion; may hold {{...}}
    message: str = Field(default="", max_length=600)
    notify: bool = True

    @model_validator(mode="after")
    def _notify_needs_message(self) -> "RuleConfig":
        if self.notify and not self.message.strip():
            raise ValueError("a rule that notifies must have a message")
        if self.change.kind == "none" and not self.message.strip():
            raise ValueError("a rule must change the pass, carry a message, or both")
        return self


def validate_config(raw: dict) -> dict:
    """Raises pydantic ValidationError if the client's rule is not coherent; returns the clean dict."""
    return RuleConfig.model_validate(raw).model_dump()


# ---------------------------------------------------------------- reading the client's JSON
def dig(obj: Any, path: str) -> Any:
    """Walk a dotted path like deal.owner.email or items[0].id. Missing -> None."""
    cur = obj
    for part in re.split(r"\.|\[(\d+)\]", path):
        if part in (None, ""):
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if -len(cur) <= idx < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


def render(template: str, payload: dict) -> str:
    """Fill {{path}} placeholders from the payload. Member tokens like {first_name} are left for the
    normal send path to fill in afterwards."""
    def sub(m: re.Match) -> str:
        v = dig(payload, m.group(1))
        return "" if v is None else _text(v)
    return TOKEN.sub(sub, template).strip()


def _text(v: Any) -> str:
    """A value the way the sender's JSON shows it: true, not Python's True."""
    return str(v).lower() if isinstance(v, bool) else str(v)


def _passes(cond: MatchCond, payload: dict) -> bool:
    actual = dig(payload, cond.path)
    if cond.op == "exists":
        return actual is not None
    if cond.op == "missing":
        return actual is None
    if cond.op == "one_of":
        return any(_text(actual) == _text(v) for v in cond.value)
    if cond.op == "contains":
        return actual is not None and str(cond.value).lower() in str(actual).lower()
    if cond.op in ("gt", "lt"):
        try:
            a, b = float(actual), float(cond.value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False
        return a > b if cond.op == "gt" else a < b
    equal = actual is not None and _text(actual) == _text(cond.value)
    return equal if cond.op == "equals" else not equal


def matches(cfg: RuleConfig, payload: dict) -> bool:
    return all(_passes(c, payload) for c in cfg.match)


def find_member(db: Session, store_id: int, ident: Identify, payload: dict) -> Member | None:
    key = dig(payload, ident.path)
    if key in (None, ""):
        return None
    key = str(key)
    col = {"email": Member.email, "external_id": Member.external_customer_id, "serial": Member.serial_number}[ident.by]
    crit = func.lower(col) == key.lower() if ident.by == "email" else col == key
    return db.scalar(select(Member).where(Member.store_id == store_id, crit).limit(1))


class BuildError(ValueError):
    pass


def build_update(cfg: RuleConfig, member: Member, payload: dict) -> UpdateIn:
    """Turn the matched rule into the same UpdateIn the studio sends."""
    c = cfg.change
    if c.kind == "level":
        level = c.level or c.map.get(_text(dig(payload, c.from_path)), "")
        if not level:
            raise BuildError("no_level_match")  # the payload's status is not in the route map
        change = Change(kind="level", level=level)
    elif c.kind in ("set", "add"):
        if c.from_path:
            raw = dig(payload, c.from_path)
            try:
                n = int(float(raw))
            except (TypeError, ValueError):
                raise BuildError("value_not_a_number")
        else:
            n = c.value
        if not 0 <= n <= 1_000_000:
            raise BuildError("value_out_of_range")
        change = Change(kind=c.kind, value=n)
    else:
        change = Change(kind="none")
    return UpdateIn(member_ids=[member.id], change=change, notify=cfg.notify,
                    title=render(cfg.title, payload), message=render(cfg.message, payload))


# ---------------------------------------------------------------- running one delivery
@dataclass
class Outcome:
    status: int           # HTTP status the caller receives
    reason: str           # machine code: sent | rate_limited | unsubscribed | ...
    applied: bool = False  # did the pass data change / message go on the pass
    fired: bool = False    # did a notification actually go out
    detail: str = ""
    member_id: int | None = None
    rule: str = ""
    job_id: int | None = None
    retry_after: int | None = None

    def body(self) -> dict:
        out = {"ok": self.status < 400, "applied": self.applied, "fired": self.fired, "reason": self.reason}
        for k in ("detail", "member_id", "rule", "job_id", "retry_after"):
            if getattr(self, k) not in (None, "", False):
                out[k] = getattr(self, k)
        return out


# why-code (from walletwallet.sync) -> (reason, applied, fired)
WHY = {
    "": ("applied", True, False),         # data applied, nothing to notify (or notify not asked)
    "quiet": ("silent", True, False),     # rule did not ask to notify
    "off": ("unsubscribed", True, False),
    "not_saved": ("pass_not_installed", True, False),
    "limit": ("rate_limited", True, False),
    "repeat": ("duplicate_message", True, False),
    "failed": ("delivery_failed", False, False),
}


def _retry_after(db: Session, member_id: int, cap: int) -> int | None:
    """Seconds until the oldest of today's notifications ages out, freeing a slot."""
    oldest = db.scalar(select(func.min(DeliveryEvent.created_at)).where(
        DeliveryEvent.member_id == member_id, DeliveryEvent.action == "add_message_notify",
        DeliveryEvent.outcome == "confirmed", DeliveryEvent.created_at > utcnow() - timedelta(hours=24)))
    if oldest is None:
        return None
    return max(1, int((oldest + timedelta(hours=24) - utcnow()).total_seconds()))


def run(db: Session, store: Store, endpoint: WebhookEndpoint, payload: dict, idem_key: str) -> Outcome:
    """Find the first matching rule and apply it. Everything is validated before anything is written."""
    if store.status != "active":
        return Outcome(403, "client_suspended")
    rules = list(db.scalars(select(WebhookRule).where(
        WebhookRule.endpoint_id == endpoint.id, WebhookRule.enabled.is_(True)).order_by(WebhookRule.position, WebhookRule.id)))
    hit: tuple[WebhookRule, RuleConfig] | None = None
    for r in rules:
        cfg = RuleConfig.model_validate(r.config)
        if matches(cfg, payload):
            hit = (r, cfg)
            break
    if hit is None:
        return Outcome(422, "no_rule_matched")
    rule, cfg = hit

    member = find_member(db, store.id, cfg.identify, payload)
    if member is None:
        return Outcome(404, "no_member", rule=rule.name, detail=f"no customer matched {cfg.identify.by}")

    # A redelivered webhook (same idempotency key) applies once; a repeat returns the first result.
    key = f"wh-{endpoint.id}-{idem_key}"[:64]
    if prior := db.scalar(select(PushJob).where(PushJob.store_id == store.id, PushJob.key == key)):
        return _read_job(db, prior, member.id, rule.name, already=True)

    try:
        body = build_update(cfg, member, payload)
    except BuildError as exc:
        return Outcome(422, str(exc), rule=rule.name, member_id=member.id)

    t = get_template(db, store.id)
    checks = plan(db, store, t, body, [member], saved_member_ids(db, store.id))["checks"]
    if checks and checks[0]["level"] == "error":
        return Outcome(422, "invalid_update", rule=rule.name, member_id=member.id, detail=checks[0]["message"])

    cap = store_cap(db, store.id)
    at_cap = notified_today(db, [member.id])[member.id] >= cap
    if body.notify and endpoint.reject_on_limit and at_cap:
        return Outcome(429, "rate_limited", rule=rule.name, member_id=member.id,
                       detail=f"this pass already had its {cap} notifications in 24h; nothing was changed",
                       retry_after=_retry_after(db, member.id, cap))

    # Lock the member and apply, reusing the ordinary send path (so the cap, ledger and logging all hold).
    locked = db.scalar(select(Member).where(Member.id == member.id).with_for_update())
    job = commit(db, store, t, body, key, [locked], user_id=0)
    push.run_job(job.id)  # one member: run inline so the caller gets a real result, not a guess
    return _read_job(db, db.get(PushJob, job.id), member.id, rule.name)


def _read_job(db: Session, job: PushJob, member_id: int, rule: str, *, already: bool = False) -> Outcome:
    db.refresh(job)  # run_job wrote the summary in its own session; drop any stale cached copy
    results = (job.summary or {}).get("results") or []
    res = next((r for r in results if r.get("member_id") == member_id), results[0] if results else {})
    w = res.get("google") or {}
    error = res.get("error") or w.get("error") or ""
    if error:
        return Outcome(502, "delivery_failed", rule=rule, member_id=member_id, job_id=job.id, detail=error)
    if w.get("notified"):
        reason, applied, fired = "sent", True, True
    else:
        reason, applied, fired = WHY.get(w.get("why", ""), ("applied", True, False))
    if already:
        reason = f"{reason} (already delivered)"
    return Outcome(200, reason, applied=applied, fired=fired, rule=rule, member_id=member_id, job_id=job.id)


def digest_key(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:40]


# ---------------------------------------------------------------- provisioning (create member, get link)
def provision_member(db: Session, store: Store, *, external_id: str | None, email: str | None,
                     first_name: str, last_name: str) -> tuple[Member, bool]:
    """Find or create the member a CRM is about, so the same submit twice does not make two. Matches on
    the CRM id first, then email. Returns (member, created)."""
    email = (email or "").strip().lower() or None
    external_id = (external_id or "").strip() or None
    existing = None
    if external_id:
        existing = db.scalar(select(Member).where(Member.store_id == store.id,
                                                  Member.external_customer_id == external_id).limit(1))
    if existing is None and email:
        existing = db.scalar(select(Member).where(Member.store_id == store.id,
                                                  func.lower(Member.email) == email).limit(1))
    if existing is not None:
        # Fill in anything the first call left blank, without overwriting what is already there.
        existing.external_customer_id = existing.external_customer_id or external_id
        existing.email = existing.email or email
        existing.first_name = existing.first_name or first_name
        existing.last_name = existing.last_name or last_name
        db.commit()
        return existing, False
    m = Member(store_id=store.id, email=email, first_name=first_name, last_name=last_name,
               external_customer_id=external_id, source="api", consented_at=utcnow())
    db.add(m)
    try:
        db.commit()
    except IntegrityError:  # a race on the (store_id, email) unique: the other writer won
        db.rollback()
        return db.scalar(select(Member).where(Member.store_id == store.id, func.lower(Member.email) == email).limit(1)), False
    return m, True
