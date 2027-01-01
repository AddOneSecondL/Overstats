"""Use QueryTool's on-disk artwork for the tactical viewer, including clean installations."""
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
import threading

import httpx

from ...modules.query_tool import cache_query_tool_asset_bytes, get_cached_asset_path, read_query_tool
from ...modules.query_tool.service import QUERY_TOOL_PATH, QUERY_TOOL_RUNTIME_PATH, _asset_hash


PREFIX = "/ui/replay-icons/"
_SKILL = "https://ld5.res.netease.com/images/"
_PERK = "https://d15f34w2p8l1cc.cloudfront.net/overwatch/"
_ALIASES = {"屏障充能": "粒子屏障", "疾冲充能": "疾冲", "闪现充能": "闪现", "恢复包充能": "恢复包"}
_PAGE = Path(__file__).resolve().parents[1] / "assets" / "replay-tactical.html"
_MARKER = b'<script type="application/json" id="replay-art">'
_KEY = re.compile(r"[0-9a-f]{24}")
_SKILL_FILE = re.compile(r"\d{8}/[a-zA-Z0-9_-]+[.]png")
_PERK_FILE = re.compile(r"[0-9a-f]{64}[.]png")
_LOCKS = tuple(threading.Lock() for _ in range(16))


def _stamp(path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def catalog():
    """Return the viewer HTML and its exact set of permitted image filenames."""
    return _read_catalog(_stamp(_PAGE), _stamp(QUERY_TOOL_PATH), _stamp(QUERY_TOOL_RUNTIME_PATH))


@lru_cache(maxsize=2)
def _read_catalog(*_versions):
    # Keep just one manifest. Older preview processes serve the HTML verbatim
    # and use its public CDN base until their next restart.
    page = _PAGE.read_bytes()
    head, marker, tail = page.partition(_MARKER)
    raw, end, body = tail.partition(b"</script>")
    if not marker or not end:
        return page, {}
    art = json.loads(raw)
    art["base"] = PREFIX
    # Use the same URLs and cache categories as QueryTool. Keep the shipped resource
    # as a fallback for removed or renamed skills and perks in old recordings.
    config = read_query_tool()
    skills, perks, allowed = {}, {}, {}
    for hero in (config.get("heroConfig") or {}).values():
        if not isinstance(hero, dict) or not hero.get("IsHero"):
            continue
        for row in hero.get("Loadouts") or ():
            url = str(row.get("IconUrl") or "")
            if ((url.startswith(_SKILL) and _SKILL_FILE.fullmatch(url[len(_SKILL):])) or
                    (url.startswith(_PERK) and _PERK_FILE.fullmatch(url[len(_PERK):]))):
                skills[hero.get("Name"), row.get("Name")] = url
    for choices in (config.get("heroPerkList") or {}).values():
        for item in choices or ():
            if not isinstance(item, dict):
                continue
            key = str(item.get("id") or "")[-4:].upper()
            url = str(item.get("icon") or "")
            if key in art["perk"] and url.startswith(_PERK) and _PERK_FILE.fullmatch(url[len(_PERK):]):
                perks[key] = url
    for name, (order, fallback, hero) in art["skills"].items():
        # Some skill textures (e.g. Domina-era hero updates) use the same
        # content-addressed host as perks. QueryTool still stores them as extra.
        root = _PERK if _PERK_FILE.fullmatch(fallback + ".png") else _SKILL
        url = skills.get((hero, _ALIASES.get(name, name)), root + fallback + ".png")
        key = _asset_hash(url)
        allowed[key] = (url, "extra")
        art["skills"][name] = [order, key]
    for code, fallback in art["perk"].items():
        url = perks.get(code, _PERK + fallback + ".png")
        key = _asset_hash(url)
        allowed[key] = (url, "perk")
        art["perk"][code] = key
    data = json.dumps(art, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return head + marker + data.encode("utf-8") + end + body, allowed


def resolve(filename: str):
    """Only download a PNG named in the packaged replay or the current perk catalog."""
    if not filename.endswith(".png"):
        return None
    stem = filename[:-4]
    if not _KEY.fullmatch(stem):
        return None
    item = catalog()[1].get(stem)
    if not item:
        return None
    url, category = item
    with _LOCKS[int(stem[0], 16)]:
        cached = get_cached_asset_path(url, category)
        if cached:
            return cached
        try:
            response = httpx.get(url, timeout=8.0)
            response.raise_for_status()
            data = response.content
            if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 512 * 1024:
                return None
            return cache_query_tool_asset_bytes(url, data, category)
        except (OSError, httpx.HTTPError) as exc:
            logging.getLogger("overstats").warning("Cannot load replay icon %s: %s", filename, exc)
            return None
