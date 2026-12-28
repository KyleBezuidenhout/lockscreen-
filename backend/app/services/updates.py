"""One update to some customers: change their progress, and tell them about it.

Everything Google would refuse, throttle or drop is worked out here before anything is sent. The
preview and the send use the same code, so what the sender was shown is what happens.
"""
import re
from collections import Counter
from datetime import timedelta
from html import escape
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import DeliveryEvent, Member, PassTemplate, PushJob, Store, WalletPass, utcnow
from . import walletwallet
from .design import TOKEN, LinkBlock, fill, link_uri
from .ledger import post_entry
from .pass_view import facts_for, live_design, tier_for

NOTIFY_LIMIT = 3      # Google: notifying messages per pass in 24 hours (default cap and safe ceiling)
MAX_MESSAGES = 10     # Google: messages a pass can hold
MAX_POINTS = 1_000_000_000
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")


class Change(BaseModel):
    kind: Literal["none", "level", "set", "add"] = "none"
    level: str = Field(default="", max_length=40)
    value: int = Field(default=0, ge=0, le=1_000_000)


class LinkIn(BaseModel):
    label: str = Field(default="", max_length=40)
    url: str = Field(default="", max_length=300)


class Text(BaseModel):
    title: str = Field(default="", max_length=60)
    message: str = Field(default="", max_length=300)
    link: LinkIn | None = None

    @field_validator("title", "message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("link")
    @classmethod
    def _empty(cls, v: LinkIn | None) -> LinkIn | None:
        return v if v and (v.label.strip() or v.url.strip()) else None


class UpdateIn(Text):
    member_ids: list[int] = Field(min_length=1, max_length=500)
    change: Change = Field(default_factory=Change)
    notify: bool = True


# ---------------------------------------------------------------- the per-pass daily notify cap
def cap_for(store: Store) -> int:
    """How many notifying pushes one pass may get in 24h. Per client, defaulting to Google's 3."""
    return store.notify_cap or NOTIFY_LIMIT


def store_cap(db: Session, store_id: int) -> int:
    row = db.scalar(select(Store.notify_cap).where(Store.id == store_id))
    return row or NOTIFY_LIMIT


# ---------------------------------------------------------------- what Google has already been sent
def notified_today(db: Session, ids: list[int]) -> Counter:
    rows = db.execute(select(DeliveryEvent.member_id, func.count()).where(
        DeliveryEvent.member_id.in_(ids), DeliveryEvent.action == "add_message_notify",
        DeliveryEvent.outcome == "confirmed", DeliveryEvent.created_at > utcnow() - timedelta(hours=24))
        .group_by(DeliveryEvent.member_id))
    return Counter(dict(rows.all()))


def personal(text: str, facts: dict) -> str:
    """Names can come from the public join page, and Google reads <a> tags in messages."""
    return fill(text, {k: re.sub(r"[<>]", "", str(v)) for k, v in facts.items()})


def with_link(body: str, link: dict | None) -> str:
    return f'{body}\n<a href="{escape(link["url"])}">{escape(link["label"])}</a>' if link else body


# ---------------------------------------------------------------- progress
def after(m: Member, change: Change, levels: dict[str, int]) -> tuple[int, int]:
    """(points, lifetime points) once the change is made. Levels follow lifetime points."""
    if change.kind == "level":
        if tier_for(m.lifetime_points, levels) == change.level:
            return m.points_balance, m.lifetime_points  # already there: do not pull them back to its start
        to = levels.get(change.level, m.lifetime_points)
        return max(0, m.points_balance + to - m.lifetime_points), to
    if change.kind == "set":
        return change.value, max(0, m.lifetime_points + change.value - m.points_balance)
    if change.kind == "add":
        return m.points_balance + change.value, m.lifetime_points + change.value
    return m.points_balance, m.lifetime_points


def is_percent(t: PassTemplate) -> bool:
    return any("{points}%" in b.value for b in live_design(t).layout.text_blocks())


# ---------------------------------------------------------------- the plan
def plan(db: Session, store: Store, t: PassTemplate, body: UpdateIn, members: list[Member], saved: set[int]) -> dict:
    levels, sent = t.tier_thresholds or {}, notified_today(db, [m.id for m in members])
    cap = cap_for(store)
    people = []
    for m in members:
        points, lifetime = after(m, body.change, levels)
        state = ("quiet" if not body.notify else "not_saved" if m.id not in saved else "off" if m.updates_suppressed
                 else "limit" if sent[m.id] >= cap else "notify")
        people.append({"id": m.id, "name": m.display_name, "state": state, "left": max(0, cap - sent[m.id]),
                       "before": {"points": m.points_balance, "level": tier_for(m.lifetime_points, levels)},
                       "after": {"points": points, "level": tier_for(lifetime, levels)}, "_lifetime": lifetime})
    first = next((i for i, p in enumerate(people) if p["state"] == "notify"), 0)
    m, p = members[first], people[first]
    facts = facts_for(m.serial_number, m.display_name, p["after"]["points"], p["_lifetime"], levels, m.created_at.year)
    checks = review(db, store, t, body, members, people)
    return {"people": people, "counts": dict(Counter(x["state"] for x in people)), "checks": checks,
            "sample": {"name": m.display_name, "title": personal(body.title or t.program_name, facts),
                       "message": personal(body.message, facts),
                       "link": body.link.label.strip() if body.link else ""}}


def _luhn(digits: str) -> bool:
    total = sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def _domain(url: str) -> str:
    return (urlparse(url if "://" in url else f"https://{url}").hostname or "").removeprefix("www.")


def review(db: Session, store: Store, t: PassTemplate, body: UpdateIn, members: list[Member], people: list[dict]) -> list[dict]:
    """"error" stops the send. "warn" is worth knowing first."""
    out, words = [], f"{body.title} {body.message}"

    def add(level: str, message: str) -> None:
        out.append({"level": level, "message": message})

    def who(rows: list) -> str:
        return rows[0]["name"] if len(rows) == 1 else f"{len(rows):,} people"

    if t.published_at is None:
        add("error", "Publish your pass design first")
    if not get_settings().passes_configured:
        add("error", "Passes are not connected yet")
    moved = [p for p in people if p["before"] != p["after"]]
    if body.notify and not body.message:
        add("error", "Write the message people will see")
    elif not body.message and not moved:
        add("error", "Nothing to send yet: change their progress or write a message")
    if body.link and not body.message:
        add("error", "A link needs a message to go with it")
    if re.search(r"[<>]", words):
        add("error", "Take out the < and > signs: Google may read them as code")
    odd = re.search(r"\{[^{}]*\}?|\}", TOKEN.sub("", words))
    if odd:
        add("error", f"{odd[0]} is not a detail we can fill in. Use the buttons under the message")
    if SSN.search(words) or any(_luhn(re.sub(r"\D", "", n)) for n in CARD.findall(words)):
        add("error", "This looks like a card or ID number. Google does not allow sensitive data in messages")

    # progress
    if body.change.kind == "level" and body.change.level not in (t.tier_thresholds or {}):
        add("error", "Pick a level from your published pass")
    if is_percent(t) and any(p["after"]["points"] > 100 for p in moved):
        add("error", f"{who([p for p in moved if p['after']['points'] > 100])} would go over 100%")
    if any(p["after"]["points"] > MAX_POINTS for p in people):
        add("error", "That number is too big for a pass")
    back = [p for p in moved if p["after"]["points"] < p["before"]["points"]]
    if back:
        add("warn", f"This moves {who(back)} backwards")
    same = [p for p in people if p["before"] == p["after"]]
    if body.change.kind != "none" and same:
        add("warn", f"{who(same)} {'is' if len(same) == 1 else 'are'} already there, so only the message goes out"
            if body.message else f"{who(same)} {'is' if len(same) == 1 else 'are'} already there, so nothing changes")

    # link: Google's policy only allows links that are about the pass
    if body.link:
        if not body.link.label.strip():
            add("error", "Give the link a name, like View your order")
        try:
            url = link_uri(LinkBlock(id="link", value=body.link.url))
            if not url.startswith("https://"):
                add("error", "Links must start with https://")
            lay = live_design(t).layout
            known = {_domain(u) for u in [store.website, *(k.value for k in [*lay.links, *([lay.button] if lay.button else [])]
                                                           if k.kind == "web")] if u}
            host = _domain(url)
            if not any(host == k or host.endswith(f".{k}") for k in known):
                add("warn", "This link goes to a site that is not on your pass. Google only allows links about the pass")
        except ValueError as exc:
            add("error", f"The link {exc}")

    # who will really hear it
    if body.notify:
        by = {s: [p for p in people if p["state"] == s] for s in ("notify", "not_saved", "off", "limit")}
        if by["not_saved"]:
            add("warn", f"No notification for {who(by['not_saved'])}: the pass is not on a phone yet")
        if by["off"]:
            add("warn", f"No notification for {who(by['off'])}: they turned notifications off. Their pass still updates")
        if by["limit"]:
            add("warn", f"No notification for {who(by['limit'])}: the limit is {cap_for(store)} a day per pass. "
                        "It goes into the pass quietly")
        last = [p for p in by["notify"] if p["left"] == 1]
        if last:
            add("warn", f"This is the last notification {who(last)} can get in 24 hours")

    # wording
    if body.message and walletwallet.on():
        notes = dict(db.execute(select(WalletPass.member_id, WalletPass.last_note).where(
            WalletPass.platform == walletwallet.PLATFORM, WalletPass.member_id.in_([m.id for m in members]))).all())
        link = {"label": body.link.label.strip(), "url": body.link.url.strip()} if body.link else None
        long, same_note = [], []
        for m, p in zip(members, people):
            facts = facts_for(m.serial_number, m.display_name, p["after"]["points"], p["_lifetime"], t.tier_thresholds or {},
                              m.created_at.year)
            text = walletwallet.note_text(personal(body.title, facts) if body.title else None, personal(body.message, facts),
                                          link, t.program_name)
            long += [p] if len(text) > walletwallet.MAX_NOTE - (8 if link else 0) else []
            same_note += [p] if body.notify and text == notes.get(m.id) else []
        if long:
            add("error", f"Too long for {who(long)}: the title, message and link fit {walletwallet.MAX_NOTE} characters together")
        if same_note:
            add("warn", f"No notification for {who(same_note)}: it is the message they already have. Change a word to send it again")
    if body.message:
        ids = {m.id for m in members}
        recent = db.execute(select(PushJob.member_ids).where(
            PushJob.store_id == store.id, PushJob.message == body.message,
            PushJob.created_at > utcnow() - timedelta(hours=24)).limit(50)).scalars()
        if any(ids & set(r) for r in recent):
            add("warn", "You already sent this exact message in the last 24 hours. Repeats can look like spam to Google")
        letters = [c for c in words if c.isalpha()]
        if len(letters) > 12 and sum(c.isupper() for c in letters) / len(letters) > 0.6 or re.search(r"[!?]{2,}", words):
            add("warn", "Capitals and repeated !! can look like spam. Google slows down senders it thinks are spamming")
        if len(body.message) > 120:
            add("warn", "Long messages may be cut off on the lock screen. The full text stays in the pass")
        if re.search(r"\{(name|first_name)\}", words) and any(not (m.first_name or m.last_name) for m in members):
            add("warn", "Someone here has no name saved, so their email is used instead")
    return sorted(out, key=lambda c: c["level"] != "error")


# ---------------------------------------------------------------- doing it
def commit(db: Session, store: Store, t: PassTemplate, body: UpdateIn, key: str, members: list[Member], user_id: int) -> PushJob:
    """Every progress change and the send itself are saved together, or not at all. The caller has
    locked the members and submits the job afterwards."""
    link = {"label": body.link.label.strip(), "url": link_uri(LinkBlock(id="link", value=body.link.url))} if body.link else None
    job = PushJob(store_id=store.id, member_ids=[m.id for m in members], message=body.message or None,
                  title=body.title or None, link=link, silent=not body.notify, status="queued", key=key)
    db.add(job)
    db.flush()  # a second click with the same key stops here
    for m in members:
        points, lifetime = after(m, body.change, t.tier_thresholds or {})
        if points != m.points_balance:
            post_entry(db, member_id=m.id, kind="adjust", points=points - m.points_balance,
                       idempotency_key=f"update:{key}:{m.id}", source_type="update", source_id=key, note=f"user {user_id}")
        m.lifetime_points = lifetime
    db.commit()
    return job
