"""A picture of a design, for agents: they cannot see the studio. Same sample customer and the same
crop maths as the studio preview. Fonts and spacing are approximate, as they are there."""
import io

import segno
from PIL import Image, ImageDraw, ImageFont

from . import assets
from .design import Design, fill, sample_points, shown
from .images import ink
from .pass_view import facts_for

W, PAD, GAP = 640, 32, 40
SAMPLE = ("8f3a21c7", "Jordan Lee")


def sample_facts(d: Design, year: int) -> dict:
    points = sample_points(d.tier_thresholds)
    return facts_for(*SAMPLE, points, points, d.tier_thresholds, year)


class _Sheet:
    """Draws downwards on a tall canvas that is cut to length at the end."""

    def __init__(self, background: str, color: str):
        self.img = Image.new("RGB", (W, 6000), background)
        self.draw, self.color, self.background, self.y = ImageDraw.Draw(self.img), color, background, PAD

    def text(self, x: float, y: float, text: str, size: int, width: float, *, center=False, color=None, lines=1) -> int:
        """Returns the height used. Text that does not fit ends in "...", as it does on a phone."""
        font, out, line = ImageFont.load_default(size=size), [], ""
        for word in " ".join(text.split()).split(" "):
            if line and self.draw.textlength(f"{line} {word}", font=font) > width:
                out.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        out.append(line)
        if len(out) > lines:
            out = [*out[:lines - 1], " ".join(out[lines - 1:])]
        for n, row in enumerate(out):
            if self.draw.textlength(row, font=font) > width:
                while row and self.draw.textlength(f"{row}...", font=font) > width:
                    row = row[:-1]
                row = f"{row.rstrip()}..."
            left = x + (width - self.draw.textlength(row, font=font)) / 2 if center else x
            self.draw.text((left, y + n * size * 1.3), row, font=font, fill=color or self.color)
        return round(len(out) * size * 1.3)

    def picture(self, block, x: int, width: int) -> None:
        height = max(1, round(width * block.ratio))
        src = assets.load_asset(block.asset)
        if src is None:
            self.draw.rectangle((x, self.y, x + width, self.y + height), outline=self.color)
            self.text(x, self.y + height / 2 - 14, "No image yet", 22, width, center=True)
        else:
            pic = assets.crop(src, (width, height), block.fit, block.x, block.y, block.zoom)
            self.img.paste(pic, (x, self.y), pic)
        self.y += height

    def cut(self) -> Image.Image:
        return self.img.crop((0, 0, W, min(self.y + PAD, self.img.height)))


def _front(d: Design, facts: dict) -> Image.Image:
    lay, color = d.layout, ink(d.background_color)
    s = _Sheet(d.background_color, color)
    inner = W - 2 * PAD
    wide = assets.load_asset(lay.wide_logo) if lay.logo_style == "wide" else None
    if wide:
        pic = assets.fit(wide, (320, 100))
        s.img.paste(pic, (PAD, s.y), pic)
        s.y += 116
    else:
        tile = assets.logo_tile(d.logo_asset or d.icon_asset, assets.initials(d.brand_name),
                                lay.logo_color or d.background_color, ink(lay.logo_color or d.background_color),
                                lay.logo_scale).resize((72, 72), Image.LANCZOS)
        mask = Image.new("L", (288, 288), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 287, 287), fill=255)
        s.img.paste(tile, (PAD, s.y), mask.resize((72, 72), Image.LANCZOS))
        s.text(PAD + 90, s.y + 20, d.brand_name, 26, inner - 90)
        s.y += 92
    s.y += s.text(PAD, s.y, d.program_name, 40, inner) + 20
    for row in lay.rows:
        cell = inner / len(row)
        for n, b in enumerate(row):
            label, value = shown(b, d, facts)
            s.text(PAD + n * cell, s.y, label, 20, cell - 14)
            s.text(PAD + n * cell, s.y + 28, value, 30, cell - 14)
        s.y += 88

    def beside(items) -> None:
        for b in items:
            if b.type == "image":
                width = min(inner, max(1, round(40 / b.ratio)))
                s.picture(b, (W - width) // 2, width)
                s.y += 12
            else:
                s.y += s.text(PAD, s.y, shown(b, d, facts)[1], 22, inner, center=True) + 12

    if lay.code.type != "NONE":
        beside(lay.above)
        make = {"QR_CODE": lambda t: segno.make(t, error="m", micro=False)}.get(lay.code.type)
        size = (240, 240) if lay.code.type != "PDF_417" else (440, 130)
        left = (W - size[0]) // 2
        s.draw.rounded_rectangle((left - 16, s.y, left + size[0] + 16, s.y + size[1] + 32), 14, fill="#ffffff")
        if make:
            buf = io.BytesIO()
            make("SAMPLE").save(buf, kind="png", scale=8, border=0)
            code = Image.open(buf).convert("RGB").resize(size, Image.NEAREST)
            s.img.paste(code, (left, s.y + 16))
        else:
            s.text(left, s.y + 16 + size[1] / 2 - 14, {"AZTEC": "Aztec code", "PDF_417": "PDF417 barcode"}[lay.code.type],
                   24, size[0], center=True, color="#171a22")
        s.y += size[1] + 44
        s.y += s.text(PAD, s.y, fill(lay.code.caption, facts), 20, inner, center=True) + 14 if lay.code.caption else 0
        beside(lay.below)
    if lay.banner:
        s.picture(lay.banner, 0, W)
    if lay.button:
        s.y += 18
        s.draw.rounded_rectangle((PAD, s.y, W - PAD, s.y + 60), 30, outline=color, width=2)
        s.text(PAD, s.y + 16, lay.button.label or "Button", 24, inner, center=True)
        s.y += 60
    return s.cut()


def _inside(d: Design, facts: dict, website: str) -> Image.Image:
    lay, s = d.layout, _Sheet("#ffffff", "#171a22")
    inner = W - 2 * PAD
    s.y += s.text(PAD, s.y, "Inside the pass", 30, inner) + 14
    for i in lay.images:
        s.picture(i, PAD, inner)
        s.y += 16
    for b in lay.text:
        label, value = shown(b, d, facts)
        s.text(PAD, s.y, label or "Label", 20, inner, color="#5d6472")
        s.y += 28
        s.y += s.text(PAD, s.y, value or "Text", 24, inner, lines=8) + 18
    links = [b.label or "Link" for b in lay.links] + (["Website"] if lay.show_website and website else [])
    for label in [*links, "Stop update notifications"]:
        s.y += s.text(PAD, s.y, label, 24, inner, color="#2a55c9") + 14
    return s.cut()


def render(d: Design, website: str, year: int) -> bytes:
    facts = sample_facts(d, year)
    sheets = [_front(d, facts), _inside(d, facts, website)]
    out = Image.new("RGB", (W * 2 + GAP * 3, max(i.height for i in sheets) + GAP * 2), "#e6e8ee")
    for n, sheet in enumerate(sheets):
        mask = Image.new("L", sheet.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, sheet.width - 1, sheet.height - 1), 28, fill=255)
        out.paste(sheet, (GAP + n * (W + GAP), GAP), mask)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
