"""The ONE shared pass definition. Both the Apple and Google renderers consume a PassView,
built from the saved PassTemplate plus the member's committed ledger state."""
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..models import Member, PassTemplate, Store
from ..tenancy import get_template
from .consent import stop_url
from .design import Design, Layout, to_next


@dataclass
class PassView:
    serial_number: str
    brand_name: str
    program_name: str
    description: str
    background_color: str
    foreground_color: str
    label_color: str
    balance: int
    balance_label: str
    tier: str
    tier_label: str
    member_name: str | None
    member_since: str | None
    barcode_value: str
    message: str | None
    template_version: int
    # Public "stop updates" link printed on the pass. None when PUBLIC_BASE_URL is not an HTTPS tunnel.
    stop_url: str | None = None
    # Passive lock-screen surfaces (Apple). Neither sends a push nor spends notification budget.
    relevant_date: str | None = None          # ISO 8601 with offset
    locations: list[dict] = field(default_factory=list)
    max_distance: int | None = None
    logo_asset: str | None = None
    icon_asset: str | None = None
    hero_asset: str | None = None
    show_balance: bool = True
    show_tier: bool = True
    custom_fields: list[dict] = field(default_factory=list)
    google_class_suffix: str | None = None
    website: str = ""
    layout: Layout = field(default_factory=Layout)
    facts: dict = field(default_factory=dict)  # what {name}, {points} and friends stand for
    extra: dict = field(default_factory=dict)


def live_design(t: PassTemplate) -> Design:
    keys = {*Design.model_fields, "show_balance", "show_tier", "show_member_name", "show_member_since",
            "custom_fields", "hero_asset"}
    return Design.model_validate({k: getattr(t, k) for k in keys})


def facts_for(serial: str, name: str | None, points: int, lifetime: int, thresholds: dict, year: int) -> dict:
    name = name or "Member"
    return {"name": name, "first_name": name.split()[0], "points": f"{points:,}",
            "level": tier_for(lifetime, thresholds), "to_next": to_next(lifetime, thresholds),
            "since": str(year), "member_id": serial[:8]}


def tier_for(lifetime_points: int, thresholds: dict) -> str:
    tier = None
    for name, minimum in sorted(thresholds.items(), key=lambda kv: kv[1]):
        if lifetime_points >= minimum:
            tier = name
    return tier or (min(thresholds, key=thresholds.get) if thresholds else "Member")


def build_pass_view(db: Session, member_id: int, template: PassTemplate | None = None) -> PassView:
    """Reads from the database (not from an in-memory object), so it reflects committed ledger state."""
    member = db.get(Member, member_id, populate_existing=True)
    t = template or get_template(db, member.store_id)
    return PassView(
        serial_number=member.serial_number,
        brand_name=t.brand_name,
        program_name=t.program_name,
        description=t.description,
        background_color=t.background_color,
        foreground_color=t.foreground_color,
        label_color=t.label_color,
        balance=member.points_balance,
        balance_label=t.balance_label,
        tier=tier_for(member.lifetime_points, t.tier_thresholds or {}),
        tier_label=t.tier_label,
        member_name=member.display_name if t.show_member_name else None,
        member_since=str(member.created_at.year) if t.show_member_since else None,
        barcode_value=f"MEMBER-{member.serial_number}",
        message=member.pass_message,
        template_version=t.version,
        stop_url=stop_url(member.serial_number),
        relevant_date=member.pass_relevant_date.isoformat() if member.pass_relevant_date else None,
        locations=list(t.pass_locations or []),
        max_distance=t.pass_max_distance,
        logo_asset=t.logo_asset,
        icon_asset=t.icon_asset,
        hero_asset=t.hero_asset,
        show_balance=t.show_balance,
        show_tier=t.show_tier,
        custom_fields=list(t.custom_fields or []),
        google_class_suffix=t.google_class_suffix,
        website=db.get(Store, member.store_id).website,
        layout=live_design(t).layout,
        facts=facts_for(member.serial_number, member.display_name, member.points_balance, member.lifetime_points,
                        t.tier_thresholds or {}, member.created_at.year),
    )
