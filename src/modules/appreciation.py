"""Official Dashen appreciation badges, with a bundled offline fallback."""
from PIL import Image

from .font_resolver import resolve_resource_dir
from .query_tool import get_cached_asset_path


def load_appreciation_icon(config, level, size):
    key = str(level).strip()
    if key not in {"1", "2", "3", "4", "5"}:
        return None
    icons = config.get("appreciationLevelIcon")
    url = icons.get(key) if isinstance(icons, dict) else None
    cached = get_cached_asset_path(url, "appreciation") if isinstance(url, str) and url else None
    for path in (cached, resolve_resource_dir() / "appreciation" / f"{key}.png"):
        if path is None:
            continue
        try:
            with Image.open(path) as image:
                return image.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except OSError:
            continue
    return None
