"""Hero-select art for the Dashen most-played card and progression badges."""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Callable

from PIL import Image, ImageDraw, ImageOps

from ..font_resolver import resolve_resource_dir

_ASSETS = resolve_resource_dir() / "hero_progression"
_SIZE = 188
_LANCZOS = Image.Resampling.LANCZOS


@lru_cache(maxsize=3)
def _sheet(name: str) -> Image.Image | None:
    try:
        with Image.open(_ASSETS / (name + ".webp")) as image:
            return image.convert("RGBA")
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=1)
def _portrait_index() -> dict[str, int]:
    # The keys follow the exported sheet, never the order of the online hero list.
    try:
        keys = json.loads((_ASSETS / "portraits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(keys, list) or not all(isinstance(k, str) and k.isdecimal() for k in keys):
        return {}
    return {key: index for index, key in enumerate(keys)}


def _portrait(guid: str) -> Image.Image | None:
    if guid.lower().startswith("0x"):
        try:
            guid = str(int(guid, 16))
        except ValueError:
            return None
    index = _portrait_index().get(guid)
    if index is None:
        return None
    sheet = _sheet("portraits")
    if sheet is None:
        return None
    side = 200
    cols = sheet.width // side
    if not cols or sheet.width % side or index >= cols * (sheet.height // side):
        return None
    y, x = divmod(index, cols)
    image = sheet.crop((x * side, y * side, (x + 1) * side, (y + 1) * side))
    return image if image.getchannel("A").getextrema()[1] >= 100 else None


def _fallback_portrait(icon: Image.Image | None) -> Image.Image:
    # Dashen icons are already close-ups. Hide their square edges inside the frame.
    tile = Image.new("RGBA", (200, 200))
    if icon is None:
        draw = ImageDraw.Draw(tile)
        draw.ellipse((73, 69, 127, 123), fill="#bdcce2")
        draw.ellipse((48, 125, 152, 200), fill="#bdcce2")
    else:
        tile.alpha_composite(ImageOps.fit(icon.convert("RGBA"), (110, 110), method=_LANCZOS), (45, 44))
    mask = Image.new("L", tile.size)
    ImageDraw.Draw(mask).polygon([(100, 45), (146, 71), (146, 133), (100, 160),
                                 (54, 133), (54, 71)], fill=255)
    return Image.composite(tile, Image.new("RGBA", tile.size), mask)


def hero_art(guid: str, level: int, fallback: Callable[[], Image.Image | None]) -> Image.Image:
    stage = min(4, max(0, level // 20))
    head = _portrait(str(guid))
    if head is None:
        head = _fallback_portrait(fallback())
    frames = _sheet("frames")
    if frames is None or frames.width % 5 or frames.height < frames.width // 5 * 2:
        return head.resize((_SIZE, _SIZE), _LANCZOS)
    side = frames.width // 5
    # Only the back layer extends above the square. Keep every portrait at the same scale.
    extra = frames.height - 2 * side
    overhang = extra if stage >= 3 else 0
    x = side * stage
    art = frames.crop((x, extra - overhang, x + side, extra + side))
    # Leave a little more room for the wing crest on high-level portraits.
    offset = -round(side * .025) if level >= 125 else 0
    art.alpha_composite(head.resize((side, side), _LANCZOS), (0, overhang + offset))
    art.alpha_composite(frames.crop((x, extra + side, x + side, frames.height)), (0, overhang))
    return art.resize((_SIZE, _SIZE + round(overhang * _SIZE / side)), _LANCZOS)


def badge_tiers(level: int) -> tuple[int, int]:
    """Return (emblem, prestige). Hero tiers advance twice as fast as account tiers."""
    if level <= 0:
        return 0, 0
    prestige, colour = divmod(min(level, 725) // 25, 5)
    return colour + 1, prestige


def level_badge(level: int, size: int) -> Image.Image | None:
    return _badge(*badge_tiers(level), size)


@lru_cache(maxsize=64)
def _badge(emblem: int, prestige: int, size: int) -> Image.Image | None:
    if not emblem:
        return None
    sheet = _sheet("badges")
    if sheet is None or sheet.size != (800, 260):
        # The earlier round set still works if a deployment lacks WebP support.
        try:
            with Image.open(_ASSETS.parent / "rank_flat" / f"lv_tier{emblem}.png") as icon:
                return icon.convert("RGBA").resize((size, size), _LANCZOS)
        except (OSError, ValueError):
            return None
    x = (emblem - 1) * 160
    base = sheet.crop((x, 0, x + 160, 160))
    if not prestige:
        return base.resize((size, size), _LANCZOS)
    x = (prestige - 1) * 160
    wings = sheet.crop((x, 160, x + 160, 260))
    # Leave the lower point at the same height and overlap the upper tip.
    icon = Image.new("RGBA", (160, 172))
    icon.alpha_composite(base.resize((140, 140), _LANCZOS), (10, 32))
    icon.alpha_composite(wings.resize((120, 75), _LANCZOS), (20, 0))
    return icon.resize((size, round(size * icon.height / icon.width)), _LANCZOS)
