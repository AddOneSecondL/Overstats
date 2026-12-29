"""Flat competitive and Stadium badges with a division in the right panel."""
from pathlib import Path
from typing import Any


def load_rank_badge(path: Path, tier: Any, font: Any) -> Any | None:
    from PIL import Image, ImageDraw

    try:
        with Image.open(path) as source:
            icon = source.convert("RGBA")
    except (OSError, ValueError):
        return None

    text = str(tier or "").strip()
    if text:
        # On the 460 px artwork the light panel is centered at x=332.
        # Center the visible digit vertically before resizing to the display size.
        draw = ImageDraw.Draw(icon)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        x = icon.width * 332 / 460 - (left + right) / 2
        y = (icon.height - top - bottom) / 2
        draw.text((round(x), round(y)), text, font=font, fill=(22, 25, 32, 255))
    return icon
