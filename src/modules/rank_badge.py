"""Flat competitive and Stadium badges with a division in the right panel."""
from functools import lru_cache
from pathlib import Path
from typing import Any

from .font_resolver import load_font


@lru_cache(maxsize=32)
def _rank_frame(path: Path):
    """Keep the hexagon and enlarge only the artwork on the dark panel."""
    from PIL import Image, ImageChops, ImageOps

    with Image.open(path) as source:
        icon = source.convert("RGBA")
    if icon.size != (460, 156):
        return icon

    # All 16 flat badges have a solid inset around the emblem, centered at (173, 78).
    inset = icon.crop((109, 10, 237, 146)).convert("RGB")
    background = Image.new("RGB", inset.size, inset.getpixel((0, 0)))
    bounds = ImageChops.difference(inset, background).getbbox()
    if not bounds or bounds == (0, 0, *inset.size):
        return icon
    emblem = ImageOps.contain(inset.crop(bounds), (146, 124), Image.Resampling.LANCZOS)
    # Preserve the slanted edges of the frame at the corners of the enlarged inset.
    icon.paste(background, (109, 10))
    solid = Image.new("RGB", emblem.size, background.getpixel((0, 0)))
    mask = ImageChops.difference(emblem, solid).convert("L").point(lambda v: 255 if v else 0)
    icon.paste(emblem, (173 - emblem.width // 2, 78 - emblem.height // 2), mask)
    return icon


def load_rank_badge(path: Path, tier: Any, font: Any = None) -> Any | None:
    from PIL import ImageDraw

    try:
        icon = _rank_frame(path).copy()
    except (OSError, ValueError):
        return None

    text = str(tier or "").strip()
    if text:
        font = font or load_font(116, name="GrotaRoundedExtraBold.otf", fallback="en.ttf")
        # On the 460 px artwork the light panel is centered at x=332.
        # Center the visible digit vertically before resizing to the display size.
        draw = ImageDraw.Draw(icon)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        x = icon.width * 332 / 460 - (left + right) / 2
        y = (icon.height - top - bottom) / 2
        draw.text((round(x), round(y)), text, font=font, fill=(22, 25, 32, 255))
    return icon
