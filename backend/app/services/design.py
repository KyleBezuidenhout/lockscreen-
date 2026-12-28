"""The pass design: which blocks sit where. Only places Google Wallet really has exist here, so
anything the studio can save is something Google can show.

    front    rows (up to 3 rows of 3), banner, one button
    code     up to two items above it, one below
    details  what customers see when they open the pass: images, text, links
"""
import re
from typing import Annotated, Literal
from urllib.parse import quote, quote_plus, urlparse

from pydantic import BaseModel, EmailStr, Field, TypeAdapter, field_validator, model_validator

from ..config import get_settings
from . import assets

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
TOKEN = re.compile(r"\{(name|first_name|points|level|to_next|since|member_id)\}")
FACTS = {"points": "points", "level": "level", "to_next": "to_next", "name": "name", "since": "since",
         "member_id": "member_id"}
BlockId = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,40}$")]


class Block(BaseModel):
    id: BlockId
    type: Literal["text", "points", "level", "to_next", "name", "since", "member_id"]
    label: str = Field(default="", max_length=60)
    value: str = Field(default="", max_length=500)  # "text" blocks only


class ImageBlock(BaseModel):
    id: BlockId
    type: Literal["image"] = "image"
    asset: str | None = None
    ratio: float = Field(default=0.787, ge=0.05, le=1.5)  # height / width
    fit: Literal["cover", "contain"] = "cover"
    x: int = Field(default=50, ge=0, le=100)  # which part stays in view
    y: int = Field(default=50, ge=0, le=100)
    zoom: int = Field(default=100, ge=100, le=400)
    alt: str = Field(default="", max_length=120)


class LinkBlock(BaseModel):
    id: BlockId
    type: Literal["link"] = "link"
    kind: Literal["web", "phone", "email", "map"] = "web"
    label: str = Field(default="", max_length=60)
    value: str = Field(default="", max_length=500)


class Code(BaseModel):
    type: Literal["QR_CODE", "AZTEC", "PDF_417", "NONE"] = "QR_CODE"
    content: str = Field(default="", max_length=300)  # empty = the customer's member code
    caption: str = Field(default="{member_id}", max_length=60)


Item = Annotated[Block | ImageBlock, Field(discriminator="type")]


class Layout(BaseModel):
    rows: list[Annotated[list[Block], Field(min_length=1, max_length=3)]] = Field(default_factory=list, max_length=3)
    banner: ImageBlock | None = None
    button: LinkBlock | None = None
    code: Code = Field(default_factory=Code)
    above: list[Item] = Field(default_factory=list, max_length=2)
    below: list[Item] = Field(default_factory=list, max_length=1)
    images: list[ImageBlock] = Field(default_factory=list, max_length=2)
    text: list[Block] = Field(default_factory=list, max_length=8)
    links: list[LinkBlock] = Field(default_factory=list, max_length=10)
    logo_style: Literal["round", "wide"] = "round"
    wide_logo: str | None = None
    logo_scale: int = Field(default=80, ge=40, le=100)
    logo_color: str | None = None  # None = the pass color
    show_website: bool = True

    @field_validator("logo_color")
    @classmethod
    def _hex(cls, v: str | None) -> str | None:
        if v is not None and not HEX.match(v):
            raise ValueError("must be a #rrggbb color")
        return v and v.lower()

    @model_validator(mode="after")
    def _unique(self):
        ids = [b.id for b in self.blocks()]
        if len(ids) != len(set(ids)) or "stop_updates" in ids:
            raise ValueError("every block needs its own id")
        return self

    def items(self) -> list:
        return [*self.above, *self.below]

    def text_blocks(self) -> list[Block]:
        """Details first: the details page lists text in this order and stops after ten."""
        return [*self.text, *(b for r in self.rows for b in r), *(b for b in self.items() if b.type != "image")]

    def image_blocks(self) -> list[ImageBlock]:
        return [i for i in (self.banner, *self.images, *(b for b in self.items() if b.type == "image")) if i]

    def blocks(self) -> list:
        return [*self.text_blocks(), *self.image_blocks(), *self.links, *([self.button] if self.button else [])]

    def uses(self, fact: str) -> bool:
        return any(b.type == fact or (b.type == "text" and f"{{{fact}}}" in b.value) for b in self.text_blocks())


class PassLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    relevantText: str | None = Field(default=None, max_length=100)


class Design(BaseModel):
    brand_name: str = Field(min_length=1, max_length=100)
    program_name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=200)
    background_color: str
    foreground_color: str = "#ffffff"  # Apple only: Google picks its own text color
    label_color: str = "#ffffff"       # Apple only
    balance_label: str = Field(min_length=1, max_length=40)
    tier_label: str = Field(min_length=1, max_length=40)
    tier_thresholds: dict[str, int] = Field(max_length=8)
    logo_asset: str | None = None
    icon_asset: str | None = None
    pass_locations: list[PassLocation] = Field(default_factory=list, max_length=10)
    pass_max_distance: int | None = Field(default=None, ge=1, le=100_000)
    layout: Layout

    @model_validator(mode="before")
    @classmethod
    def _from_before_blocks(cls, data):
        if isinstance(data, dict) and not data.get("layout"):
            data = data | {"layout": legacy_layout(data)}
        return data

    @field_validator("background_color", "foreground_color", "label_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not HEX.match(v):
            raise ValueError("must be a #rrggbb color")
        return v.lower()

    @field_validator("tier_thresholds")
    @classmethod
    def _tiers(cls, v: dict[str, int]) -> dict[str, int]:
        if not v or min(v.values()) != 0 or any(not k.strip() or len(k) > 40 for k in v):
            raise ValueError("levels need a name each, and one level starting at 0")
        return v

    def asset_names(self) -> set[str]:
        names = {self.logo_asset, self.icon_asset, self.layout.wide_logo, *(i.asset for i in self.layout.image_blocks())}
        return {n for n in names if n}


def legacy_layout(d: dict) -> dict:
    """Designs made before blocks existed. Same ids and rows, so passes already saved keep working."""
    front = [b for on, b in (
        ("show_balance", {"id": "points", "type": "points"}),
        ("show_tier", {"id": "tier", "type": "level"}),
        ("show_member_name", {"id": "member_name", "type": "name", "label": "Name"}),
        ("show_member_since", {"id": "member_since", "type": "since", "label": "Member since"}),
    ) if d.get(on, True)]
    front += [{"id": f"custom_{i}", "type": "text", "label": f["label"], "value": f["value"]}
              for i, f in enumerate(d.get("custom_fields") or [])]
    front, rest = front[:6], front[6:]
    size = 3 if len(front) > 4 or len(front) == 3 else 2
    out = {"rows": [front[i:i + size] for i in range(0, len(front), size)], "text": rest}
    if d.get("hero_asset"):
        out["banner"] = {"id": "banner", "asset": d["hero_asset"]}
    return out


# ---------------------------------------------------------------- filling in a customer
def fill(text: str, facts: dict) -> str:
    return TOKEN.sub(lambda m: str(facts.get(m[1], "")), text)


def shown(block: Block, d, facts: dict) -> tuple[str, str]:
    """(label, value) as this customer sees it. `d` carries balance_label and tier_label."""
    label = {"points": d.balance_label, "level": d.tier_label}.get(block.type, block.label)
    return label, fill(block.value, facts) if block.type == "text" else str(facts.get(FACTS[block.type], ""))


def sample_points(thresholds: dict) -> int:
    """Points for a test pass: on the way to the top level, so a 0 to 100 scale shows 80, not 1,240."""
    top = max(thresholds.values(), default=0)
    return top * 4 // 5 if 0 < top < 1240 else 1240


def to_next(lifetime: int, thresholds: dict) -> str:
    ahead = [v for v in thresholds.values() if v > lifetime]
    return f"{min(ahead) - lifetime:,}" if ahead else "Top level"


# ---------------------------------------------------------------- links
def link_uri(link: LinkBlock) -> str:
    """The address Google opens. Raises ValueError with a message for the person designing the pass."""
    v = link.value.strip()
    if link.kind == "phone":
        digits = re.sub(r"[^\d+]", "", v)
        if not re.fullmatch(r"\+?\d{5,15}", digits):
            raise ValueError("needs a phone number")
        return f"tel:{digits}"
    if link.kind == "email":
        try:
            return f"mailto:{quote(TypeAdapter(EmailStr).validate_python(v), safe='@+')}"
        except ValueError:
            raise ValueError("needs an email address")
    if link.kind == "map":
        if not v:
            raise ValueError("needs a street address")
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(v)}"
    try:
        url = urlparse(v if "://" in v else f"https://{v}")
        ok = url.scheme in ("http", "https") and "." in (url.hostname or "") and not url.username
    except ValueError:
        ok = False
    if not ok or re.search(r"\s", v):
        raise ValueError("needs a web address like example.com")
    return url.geturl()


# ---------------------------------------------------------------- publish checks
def review(d: Design) -> list[dict]:
    """Everything worth fixing. "error" stops publishing; "warn" is Google's own design advice."""
    lay, out = d.layout, []

    def add(level: str, message: str, block: str = "") -> None:
        out.append({"level": level, "message": message, "block": block})

    def name(b) -> str:
        return f'"{b.label}"' if getattr(b, "label", "") else "A block"

    front = {b.id for r in lay.rows for b in r}
    beside_code = {b.id for b in lay.items()}
    for b in lay.text_blocks():
        if b.type not in ("points", "level") and not b.label.strip() and b.id not in beside_code:
            add("error", "A text block needs a label", b.id)
        if b.type == "text" and not b.value.strip():
            add("error", f"{name(b)} needs some text", b.id)
        if b.id in front:
            label = {"points": d.balance_label, "level": d.tier_label}.get(b.type, b.label)
            if len(label) > 20:
                add("warn", f'"{label}" may be cut off: keep front labels under 20 characters', b.id)
            if b.type == "text" and not TOKEN.search(b.value) and len(b.value) > 15:
                add("warn", f"{name(b)} may be cut off: keep front text under 15 characters", b.id)
    for link in [*lay.links, *([lay.button] if lay.button else [])]:
        what = f'{"Button" if link is lay.button else "Link"} {name(link) if link.label else ""}'.strip()
        if not link.label.strip():
            add("error", f"{what} needs a label", link.id)
        elif len(link.label) > (30 if link is lay.button else 60):
            add("error", f"{what} is too long: 30 characters at most", link.id)
        elif len(link.label) > 20:
            add("warn", f"{what} may be cut off: keep it under 20 characters", link.id)
        try:
            link_uri(link)
        except ValueError as exc:
            add("error", f"{what} {exc}", link.id)
    for i in lay.image_blocks():
        img = assets.load_asset(i.asset)
        if img is None:
            add("error", "An image block has no image yet", i.id)
        elif i.id not in beside_code and img.width < 700:
            add("warn", f"An image is only {img.width} pixels wide and may look blurry. Aim for 1032 or more.", i.id)
        if i is lay.banner and i.ratio < 0.5:
            add("warn", "Google recommends a taller banner, about 5:4. Thin ones can look lost.", i.id)
    if lay.logo_style == "wide" and assets.load_asset(lay.wide_logo) is None:
        add("error", "Upload your wide logo, or switch back to the round one", "logo")
    if lay.logo_style == "round" and assets.load_asset(d.logo_asset) is None:
        add("warn", "No logo yet, so your initials are used", "logo")
    for text, what in ((d.brand_name, "Brand name"), (d.program_name, "Pass title")):
        if len(text) > 20:
            add("warn", f"{what} may be cut off on small phones after 20 characters", "title")
    if lay.code.type == "NONE" and lay.items():
        add("warn", "Blocks beside the code are hidden while the code is off", "code")
    if not lay.rows:
        add("warn", "The front has no text blocks yet")
    if any(len(r) == 3 for r in lay.rows):
        add("warn", "Google recommends two blocks per row so the text has space")
    if get_settings().walletwallet_configured:
        from .walletwallet import review as fits_the_service
        out += fits_the_service(d)
    return sorted(out, key=lambda c: c["level"] != "error")
