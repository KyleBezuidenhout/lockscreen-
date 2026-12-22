"""Brand assets on local disk (STORAGE_DIR/assets). Images are normalized to PNG."""
import io
import re
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..config import get_settings

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
BANNER_SIZE = (1032, 812)  # Google's recommended hero image


def assets_dir() -> Path:
    d = get_settings().storage_dir / "assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(store_id: int, kind: str, data: bytes) -> str:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("image is larger than 5 MB")
    try:
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_PIXELS:
            raise ValueError("image has too many pixels")
        img.load()
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError("not a readable image") from exc
    img = img.convert("RGBA")
    img.thumbnail((2400, 2400), Image.LANCZOS)
    name = f"s{store_id}-{kind}-{uuid.uuid4().hex[:12]}.png"
    img.save(assets_dir() / name, "PNG")
    return name


def load_asset(name: str | None) -> Image.Image | None:
    if not name:
        return None
    p = (assets_dir() / name).resolve()
    if p.parent != assets_dir().resolve() or not p.exists():
        return None
    return Image.open(p).convert("RGBA")


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def initials(brand: str) -> str:
    parts = [p for p in brand.split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def placeholder(size: tuple[int, int], brand: str, bg: str, fg: str) -> Image.Image:
    img = Image.new("RGBA", size, _hex_to_rgb(bg) + (255,))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=int(min(size) * 0.45))
    except TypeError:
        font = ImageFont.load_default()
    text = initials(brand)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((size[0] - (box[2] - box[0])) / 2 - box[0], (size[1] - (box[3] - box[1])) / 2 - box[1]), text,
              font=font, fill=_hex_to_rgb(fg) + (255,))
    return img


def fit(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Scale to fit inside size, centered on a transparent canvas."""
    img = img.copy()
    img.thumbnail(size, Image.LANCZOS)
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.paste(img, ((size[0] - img.width) // 2, (size[1] - img.height) // 2), img)
    return canvas


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render(kind: str, *, logo_asset: str | None, icon_asset: str | None, brand: str, bg: str, fg: str,
           size: tuple[int, int]) -> bytes:
    """kind: 'icon' (square) or 'logo'. Falls back logo->icon->generated initials."""
    src = load_asset(icon_asset if kind == "icon" else logo_asset) or load_asset(logo_asset or icon_asset)
    if src is None:
        return png_bytes(placeholder(size, brand, bg, fg))
    if kind == "icon":
        base = Image.new("RGBA", size, _hex_to_rgb(bg) + (255,))
        inner = fit(src, (int(size[0] * 0.8), int(size[1] * 0.8)))
        base.paste(inner, ((size[0] - inner.width) // 2, (size[1] - inner.height) // 2), inner)
        return png_bytes(base)
    return png_bytes(fit(src, size))


def owned_by(store_id: int, name: str | None) -> bool:
    """Uploads carry their client's id, so a client can only ever reference its own files."""
    return not name or bool(re.fullmatch(rf"s{store_id}-(logo|icon|hero)-[0-9a-f]{{12}}\.png", name))


def banner(name: str | None) -> bytes | None:
    src = load_asset(name)
    return png_bytes(ImageOps.fit(src, BANNER_SIZE, Image.LANCZOS)) if src else None
