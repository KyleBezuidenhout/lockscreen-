"""Public image addresses for Google. The address says how to render the image and is signed, so it
works for unpublished designs, changes whenever the image does (Google caches by address), and
nobody can ask the server to render anything else."""
import base64
import json

from ..config import get_settings
from ..security import check_image_sig, image_sig
from . import assets

BANNER_WIDTH, DETAILS_WIDTH, STRIP_WIDTH, STRIP_HEIGHT = 1032, 1860, 1600, 80


def ink(background: str) -> str:
    """Black or white, whichever reads better (WCAG luminance). Clients choose only the background."""
    r, g, b = ((c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
               for c in (int(background[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    return "#171a22" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.2 else "#ffffff"


def _url(spec: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(spec, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("=")
    return f"{get_settings().public_base_url.rstrip('/')}/img/{image_sig(raw)}/{raw}.png"


def block_url(image, width: int) -> str:
    size = [width, round(width * image.ratio)]
    if width == STRIP_WIDTH:  # Google shows these 20dp tall at most, so the height is what is fixed
        size = [min(STRIP_WIDTH, round(STRIP_HEIGHT / image.ratio)), STRIP_HEIGHT]
    return _url({"a": image.asset, "s": size, "f": image.fit, "x": image.x, "y": image.y, "z": image.zoom})


def wide_logo_url(asset: str | None) -> str:
    return _url({"a": asset, "s": [1280, 400], "f": "contain", "x": 50, "y": 50, "z": 100})


def logo_url(d) -> str:
    color = d.layout.logo_color or d.background_color
    asset = d.logo_asset or d.icon_asset
    return _url({"logo": asset, "i": None if asset else assets.initials(d.brand_name), "c": color,
                 "z": d.layout.logo_scale})


def render(sig: str, raw: str) -> bytes | None:
    if not check_image_sig(raw, sig):
        return None
    spec = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    if "logo" in spec:
        return assets.png_bytes(assets.logo_tile(spec["logo"], spec["i"], spec["c"], ink(spec["c"]), spec["z"]))
    img = assets.load_asset(spec["a"])
    return img and assets.png_bytes(assets.crop(img, tuple(spec["s"]), spec["f"], spec["x"], spec["y"], spec["z"]))
