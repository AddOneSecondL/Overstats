from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
import json
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Optional
from urllib.parse import unquote

from .registry import get_http_ui_bootstrap_payload, get_http_ui_module_specs


ASSET_DIR = Path(__file__).resolve().parent / "assets"


@dataclass(frozen=True)
class HTTPUIAssetResponse:
    status: HTTPStatus
    content_type: str
    body: bytes


def _read_text_asset(name: str) -> str:
    return (ASSET_DIR / name).read_text(encoding="utf-8")


def _read_binary_asset(name: str) -> bytes:
    return (ASSET_DIR / name).read_bytes()


@lru_cache(maxsize=200)
def _thumbnail(path, modified, hero, banner=False, *, size=112):
    from PIL import Image, ImageOps
    with Image.open(path) as source:
        image = ImageOps.contain(source.convert("RGBA"), (size, size)) if hero else ImageOps.fit(
            source.convert("RGB"), (1280, 180) if banner else (320, 160))
        data = BytesIO()
        # Small HUD icons are white glyphs. Avoid retransmitting a multi-KB source
        # color profile with each resized PNG, leaving the shared original intact.
        if hero and size == 48:
            image.info.clear()
        image.save(data, "PNG" if hero else "JPEG", quality=84)
        return data.getvalue()


def _filter_catalog(catalog):
    from ..modules.map_modes import MODE_ICONS
    from ..modules.query_tool import get_cached_asset_path
    from ..constants.chara import iter_hero_alias_pairs
    from ..modules.dashen_match.requests import MAP_MODE_ALIASES
    result = {"hero": [], "map": [], "icons": MODE_ICONS,
              "aliases": {"hero": dict(iter_hero_alias_pairs()), "map_mode": MAP_MODE_ALIASES}}
    for kind, collection, category in (("hero", "heroList", "heroes"), ("map", "mapList", "maps")):
        items = {}
        for row in catalog.get(collection, []):
            name = row.get("name")
            group = row.get("roleType" if kind == "hero" else "mode") or "其他"
            if not name or items.get((group, name), {}).get("image"):
                continue
            asset = get_cached_asset_path(row["icon"], category) if row.get("icon") else None
            image = ""
            if asset and asset.is_file():
                key = str(row.get("guid") or row.get("heroGuid") or row.get("id"))
                image = f"/ui/thumb/{kind}/{key}"
                images[image] = asset
            items[group, name] = dict(name=name, group=group, image=image)
        result[kind] = list(items.values())
    return result


images = {}


def resolve_http_ui_asset(path: str) -> Optional[HTTPUIAssetResponse]:
    normalized = str(path or "").strip() or "/"
    if normalized == "/":
        return HTTPUIAssetResponse(
            status=HTTPStatus.OK,
            content_type="text/html; charset=utf-8",
            body=_render_index_html(),
        )
    if normalized.startswith(("/ui/maps/", "/ui/heroes/")):
        from ..modules.query_tool import get_cached_asset_path, read_query_tool

        category, key = normalized[4:].split("/", 1)
        if category == "maps":
            if not key.isascii() or not key.isdecimal() or len(key) > 24:
                return None
            collection, field = "mapList", "guid"
        else:
            collection, field = "heroList", "name"
            key = unquote(key)
        # Resolve only artwork listed in the local catalog.
        item = next((m for m in read_query_tool().get(collection, []) if str(m.get(field)) == key), None)
        asset = get_cached_asset_path(item.get("icon"), category) if item and item.get("icon") else None
        types = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
        if asset and asset.suffix.lower() in types:
            return HTTPUIAssetResponse(HTTPStatus.OK, types[asset.suffix.lower()], asset.read_bytes())
        return None
    if normalized.startswith(("/ui/thumb/", "/ui/banner/map/")):
        banner = normalized.startswith("/ui/banner/map/")
        asset = images.get(normalized.replace("/ui/banner/map/", "/ui/thumb/map/"))
        if asset:
            hero = normalized.startswith("/ui/thumb/hero/")
            try:
                return HTTPUIAssetResponse(HTTPStatus.OK, "image/png" if hero else "image/jpeg",
                                           _thumbnail(asset, asset.stat().st_mtime_ns, hero, banner))
            except (OSError, ValueError):
                return None
        return None
    if normalized.startswith("/ui/glyph/"):
        from ..modules.map_modes import MODE_ICONS
        key = normalized.removeprefix("/ui/glyph/")
        root = ASSET_DIR.parents[2] / "res"
        if key in MODE_ICONS.values():
            root /= "map_modes"
        elif key not in ("tank", "dps", "healer"):
            return None
        asset = root / (key + ".png")
        return HTTPUIAssetResponse(HTTPStatus.OK, "image/png", asset.read_bytes()) if asset.is_file() else None
    if normalized in ("/ui/hero-cloud.js", "/ui/hero-cloud.css", "/ui/rank-history.js", "/ui/rank-history.css", "/ui/match-picker.js", "/ui/match-picker.css"):
        mime = "text/css" if normalized.endswith(".css") else "application/javascript"
        return HTTPUIAssetResponse(HTTPStatus.OK, mime + "; charset=utf-8", _read_binary_asset(normalized[4:]))
    if normalized.startswith("/ui/ranks/"):
        name = normalized[len("/ui/ranks/"):]
        if name in {f"{i}_pure.png" for i in range(1, 10)} | {f"f{i}_pure.png" for i in range(1, 8)}:
            icon = ASSET_DIR.parents[2] / "res" / "rank_flat" / name
            if icon.is_file():
                return HTTPUIAssetResponse(HTTPStatus.OK, "image/png",
                                           _thumbnail(icon, icon.stat().st_mtime_ns, True))
            return None
        if name not in {f"{i}.png" for i in range(1, 10)} | {f"c{i}.png" for i in range(1, 8)}:
            return None
        icon = ASSET_DIR.parents[2] / "res" / "rank_flat" / name
        return HTTPUIAssetResponse(HTTPStatus.OK, "image/png", icon.read_bytes()) if icon.is_file() else None
    if normalized == "/ui/app.css":
        return HTTPUIAssetResponse(
            status=HTTPStatus.OK,
            content_type="text/css; charset=utf-8",
            body=_read_binary_asset("app.css"),
        )
    if normalized == "/ui/replay-tactical.html" or normalized.startswith("/ui/replay-icons/"):
        from .replays import icons
        if normalized == "/ui/replay-tactical.html":
            return HTTPUIAssetResponse(HTTPStatus.OK, "text/html; charset=utf-8", icons.catalog()[0])
        asset = icons.resolve(normalized.removeprefix(icons.PREFIX))
        if asset:
            try:
                # Keep the source in QueryTool. Cache only the small UI rendition in memory.
                body = _thumbnail(asset, asset.stat().st_mtime_ns, True, size=48)
                return HTTPUIAssetResponse(HTTPStatus.OK, "image/png", body)
            except (OSError, ValueError):
                return None
        return None
    if normalized in {"/ui/replay.css", "/ui/replay.js", "/ui/replay-timeline.js", "/ui/replay-map.js",
                      "/ui/replay-stats.js", "/ui/replay-stats.css",
                      "/ui/replay-waves.js", "/ui/replay-review.js", "/ui/replay-review-track.js", "/ui/replay-review.css",
                      "/ui/replay-ai.js", "/ui/replay-ai.css"}:
        mime = {".js": "application/javascript", ".css": "text/css", ".html": "text/html"}[Path(normalized).suffix]
        return HTTPUIAssetResponse(HTTPStatus.OK, mime + "; charset=utf-8", _read_binary_asset(normalized[4:]))
    if normalized == "/ui/app.js":
        return HTTPUIAssetResponse(
            status=HTTPStatus.OK,
            content_type="application/javascript; charset=utf-8",
            body=_read_binary_asset("app.js"),
        )
    if normalized == "/ui/profile/sample":
        from .profile_sample import sample_bytes
        return HTTPUIAssetResponse(HTTPStatus.OK, "application/json; charset=utf-8", sample_bytes())
    if normalized == "/ui/healthz":
        payload = {
            "ok": True,
            "service": "overstats-http-ui",
            "module_count": len(get_http_ui_module_specs()),
            "root_path": "/",
        }
        return HTTPUIAssetResponse(
            status=HTTPStatus.OK,
            content_type="application/json; charset=utf-8",
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
    return None


def _render_index_html() -> bytes:
    from ..modules.season_config import get_dashen_current_season, get_dashen_history_start_season
    payload = dict(get_http_ui_bootstrap_payload(), rankRange=[get_dashen_history_start_season(), get_dashen_current_season()])
    from ..modules.season_config import read_local_query_tool
    catalog = read_local_query_tool()
    from ..modules.season_config import app_config
    payload["heroCloudMini"] = str(getattr(app_config, "HERO_MODULE_MODE", 0)) == "1"
    # A running server may serve newer JS files before its routes have reloaded.
    payload["replayMaps"] = ((ASSET_DIR / "replay-map.js").is_file()
                             and (ASSET_DIR.parent / "replays" / "maps" / "index.gz").is_file())
    payload["matchGallery"] = _filter_catalog(catalog)
    payload["matchOptions"] = {
        key: sorted({row[field] for row in catalog.get(collection, []) if row.get(field)})
        for key, collection, field in (("hero", "heroList", "name"), ("map", "mapList", "name"),
                                       ("map_mode", "mapList", "mode"))
    }
    bootstrap_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    bootstrap_script = (
        "<script>"
        "window.__OVERSTATS_UI_BOOTSTRAP__ = "
        f"{bootstrap_json};"
        "</script>"
    )
    html_text = _read_text_asset("index.html").replace("__OVERSTATS_UI_BOOTSTRAP__", bootstrap_script)
    return html_text.encode("utf-8")
