from ...stat_icons import draw_stat_icon
from ...map_modes import draw_map_mode_icon as _draw_map_mode_icon, gameplay_mode
from .world_route import draw_route, globe_data, itinerary
from .rank_histogram import draw_rank_histogram, rank_distribution_counts
from .season_panels import (
    build_season_data, draw_rank_panel, draw_season_heroes, draw_season_panel, mode_label, rank_panel_height, season_chip,
    season_glow, season_hero_columns, season_hero_height, season_map_wash, season_panel_height,
)
from ....constants.ranks import rank_info_score_to_strength, stadium_rank
from ...subroles import draw_subrole_badge, get_subrole
from ...dashen_promo import append_dashen_promo

import asyncio
import logging
import base64
import datetime
import hashlib
import json
import os
import random
import re
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from functools import lru_cache, partial
from math import atan2, ceil, cos, pi, sin
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from ....constants.backgrounds import build_random_map_background
from ....constants.ranks import is_unranked_placeholder, display_rank_label, get_rank_score, normalize_raw_rank_bucket, raw_rank_score_to_strength, get_rank_name, get_rank_sub_tier, rank_name_cn, rank_info_to_icon_level, strength_score_to_rank

from ...preview_progress import report
from ... import preview_history
from .dashen import (
    preview_regions,
    request_client,
    ds_get_single_fight_match,
    ds_get_single_match,
    get_icon,
    get_fight_match_list,
    get_live_dashen_season,
    match_rating_recent,
    ranking_dist2,
    season,
)
from ...match_performance import (
    DIMENSIONS, add_carry_game, carry_points, carry_ratio as _carry_ratio,
    display_adjustments, score_match, score_text, with_score_context,
)
from .match_awards import grade as _award_grade, team_strength, strength_label
from .match_awards import rates as _award_rates, select_awards, standout_match_keys, record_key as _award_key, METRICS as AWARD_METRICS
from .teammate_awards import accumulate_award_metrics, select_teammate_awards
from .season_baseline import count_info_used_heroes, parse_count_info, hero_baseline, number as _baseline_number
from .period_activity import hourly_activity, stacked_activity
from .summary_perks import PerkCatalog, hero_choices, period_choices, draw_choices
from ...appreciation import load_appreciation_icon
from ...query_tool import get_cached_asset_path
from .summary_style import (
    C,
    RADIUS_CARD,
    RADIUS_CHIP,
    RADIUS_TILE,
    enable_summary_theme,
    is_christmas,
    horizontal_gradient,
    horizontal_scrim,
    sticker_outline as _sticker_outline,
    themed,
    tinted,
    vertical_scrim,
    with_alpha,
)
from ...hero_portrait import portrait_backdrop
from ...dashen_stat_supplements import is_per_second_stat, match_total_guid
from .summary_typography import SmoothDraw, smooth_mask
from .db import IDPoolDB
from .ow_config import load_ow_config
from .perf_log import append_perf_log
from .render_gate import get_global_render_limit, get_global_render_semaphore
from .stat_reference import get_cached_statmap_summary as _shared_get_cached_statmap_summary

KDA_FIELDS = ("kill", "assist", "death")
MERCY_HERO_GUID = "207165582859042820"
MERCY_STICKERS = ("pink-mercy", "wings", "bunny-mercy", "rose-gold-heart", "cherry-blossom",
                  "compassion", "rose-gold-mercy", "duck", "ribbon")
MERCY_FRONT_STICKERS = ("bandage-cross", "plaster", "cute-mercy", "cute-vengeance", "swiss-athlete", "ornament")

try:
    from overstats.src.modules.font_resolver import load_font
    from overstats.src.modules.risk_status import (
        draw_risk_status_badge,
        measure_risk_status_badge,
        parse_risk_status,
    )
except ModuleNotFoundError:
    from src.modules.font_resolver import load_font
    from src.modules.risk_status import (
        draw_risk_status_badge,
        measure_risk_status_badge,
        parse_risk_status,
    )


def _read_env_int(name, default):
    raw_value = str(os.getenv(name, "") or "").strip()
    if not raw_value:
        return int(default)
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return int(default)


MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = Path(__file__).resolve().parents[4]
RESOURCE_DIR = PROJECT_ROOT / "res"
QUERY_TOOL_ASSET_DIR = RESOURCE_DIR / "query_tool_assets"
SUMMARY_EXTRA_ASSET_DIR = QUERY_TOOL_ASSET_DIR / "extra"
CONFIG_PATH = os.path.join(PROJECT_ROOT, "res", "query_tool.json")
RANK_DISTRIBUTION_CACHE_DIR = os.path.join(MODULE_DIR, "cache", "rank_distribution_daily")
SEASON_SUMMARY_URL_LIMIT = 6
SEASON_SUMMARY_RENDER_CONCURRENCY = get_global_render_limit()
SEASON_SUMMARY_RENDER_LOG_WAIT_MS = 200
_SEASON_SUMMARY_URL_SEMAPHORES = {}
_SEASON_SUMMARY_COMMAND_BUSY = False
_SUMMARY_IMAGE_CACHE = OrderedDict()
_SUMMARY_IMAGE_CACHE_BYTES_BY_URL = {}
_SUMMARY_COVER_CACHE = OrderedDict()
_SUMMARY_COVER_CACHE_BYTES_BY_KEY = {}
_SUMMARY_FONT_CACHE = {}
_SUMMARY_MASK_CACHE = {}
_SUMMARY_STATMAP_REFERENCE_CACHE = OrderedDict()
_SUMMARY_DETAIL_CACHE = OrderedDict()
SUMMARY_PRELOAD_IMAGES_ENABLED = os.getenv("OVERSTATS_PRELOAD_IMAGES", "1").strip().lower() not in {"0", "false", "no", "off"}
SUMMARY_PRELOAD_IMAGE_BUDGET_MB = max(64, _read_env_int("OVERSTATS_SUMMARY_PRELOAD_IMAGE_MB", 128))
SUMMARY_PRELOAD_IMAGE_BUDGET_BYTES = SUMMARY_PRELOAD_IMAGE_BUDGET_MB * 1024 * 1024
SUMMARY_IMAGE_CACHE_MAX_BYTES = SUMMARY_PRELOAD_IMAGE_BUDGET_BYTES
SUMMARY_COVER_CACHE_BUDGET_MB = max(32, _read_env_int("OVERSTATS_SUMMARY_COVER_CACHE_MB", 256))
SUMMARY_COVER_CACHE_MAX_BYTES = SUMMARY_COVER_CACHE_BUDGET_MB * 1024 * 1024
SUMMARY_STATMAP_REFERENCE_CACHE_MAX = max(128, _read_env_int("OVERSTATS_SUMMARY_STATMAP_REF_CACHE_MAX", 2048))
SUMMARY_DETAIL_CACHE_TTL = max(60, _read_env_int("OVERSTATS_SUMMARY_DETAIL_CACHE_TTL", 1800))
SUMMARY_DETAIL_CACHE_MAX = max(128, _read_env_int("OVERSTATS_SUMMARY_DETAIL_CACHE_MAX", 2048))
SUMMARY_IMAGE_JPEG_QUALITY = max(65, min(95, _read_env_int("OVERSTATS_SUMMARY_JPEG_QUALITY", 82)))
_SUMMARY_PRELOAD_IMAGE_BYTES = 0
_SUMMARY_COVER_CACHE_BYTES = 0
_SUMMARY_PRELOAD_IMAGE_COUNT = 0
_SUMMARY_PRELOAD_THREAD_STARTED = False
_SUMMARY_PRELOAD_LOCK = threading.Lock()
_GROUP_TITLE_DB = IDPoolDB()
MAX_GROUP_TITLES_PER_PLAYER = 3
ROLE_ICON_FILES = ("tank.png", "dps.png", "healer.png")
# Easter egg: the higher the bot share, the more menacing the omnic.
OMNIC_BOT_TIERS = (
    (.25, "207165582859042837"),  # Bastion
    (.5, "207165582859043134"),  # Orisa
    (1.01, "207165582859043469"),  # Ramattra
)
TIMELINE_COLUMNS = 8
TIMELINE_TILE_W = 150
TIMELINE_TILE_H = 156
TIMELINE_GAP = 10
TIMELINE_RIBBON_H = 26
GROUP_TITLE_COLOR_RE = re.compile(r"^(?:背景颜色)?#([0-9A-Fa-f]{6})$")

OW_CONFIG = load_ow_config()
PERK_CATALOG = PerkCatalog(OW_CONFIG)


async def _ensure_resolved_target_risk_status(resolved_target):
    if not isinstance(resolved_target, dict):
        return resolved_target

    existing = parse_risk_status(resolved_target.get("risk_status"))
    if existing is None and "riskStatus" in resolved_target:
        existing = parse_risk_status({"riskStatus": resolved_target.get("riskStatus")})
    if existing is not None:
        resolved_target["risk_status"] = existing.to_dict()
        return resolved_target

    customer_token = str(resolved_target.get("customer_token") or "").strip()
    if not customer_token:
        return resolved_target
    try:
        payload = await request_client().query_card(customer_token)
    except Exception:
        return resolved_target

    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        resolved_target["appreciation_level"] = data.get("level")
    risk_status = parse_risk_status(payload)
    resolved_target["risk_status"] = risk_status.to_dict() if risk_status else None
    return resolved_target


def _summary_png_b64(image):
    image = append_dashen_promo(image, compact=False)
    out = BytesIO()
    try:
        image.convert("RGB").save(
            out,
            format="JPEG",
            quality=SUMMARY_IMAGE_JPEG_QUALITY,
            optimize=False,
            progressive=False,
            subsampling=1,
        )
    except OSError:
        image.convert("RGB").save(
            out,
            format="JPEG",
            quality=max(65, SUMMARY_IMAGE_JPEG_QUALITY - 6),
            optimize=False,
            progressive=False,
            subsampling=1,
        )
    return "base64://" + base64.b64encode(out.getvalue()).decode("utf-8")


def _base64_payload_kb(image_b64):
    try:
        payload = str(image_b64 or "").replace("base64://", "", 1)
        return int(len(payload) * 3 / 4 / 1024)
    except Exception:
        return 0


def _get_summary_render_semaphore():
    return get_global_render_semaphore()


async def _run_summary_render_async(label, awaitable_factory):
    loop = asyncio.get_running_loop()
    queued_at = loop.time()
    async with _get_summary_render_semaphore():
        wait_ms = int((loop.time() - queued_at) * 1000)
        if wait_ms >= SEASON_SUMMARY_RENDER_LOG_WAIT_MS:
            logging.getLogger("overstats").debug(
                f"[season-summary-render] step={label} wait_ms={wait_ms} "
                f"limit={SEASON_SUMMARY_RENDER_CONCURRENCY}"
            )
        return await awaitable_factory()


async def _run_summary_render_sync(label, func, *args):
    loop = asyncio.get_running_loop()
    queued_at = loop.time()
    async with _get_summary_render_semaphore():
        wait_ms = int((loop.time() - queued_at) * 1000)
        if wait_ms >= SEASON_SUMMARY_RENDER_LOG_WAIT_MS:
            logging.getLogger("overstats").debug(
                f"[season-summary-render] step={label} wait_ms={wait_ms} "
                f"limit={SEASON_SUMMARY_RENDER_CONCURRENCY}"
            )
        return await loop.run_in_executor(None, partial(func, *args))


async def _summary_png_b64_async(image, label):
    return await _run_summary_render_sync(f"{label}:encode", _summary_png_b64, image)


def _format_summary_image_message(image_b64, image_message_formatter=None):
    if callable(image_message_formatter):
        return image_message_formatter(image_b64)
    return image_b64


async def _send_summary_image(bot, ev, image_b64, image_message_formatter=None):
    await bot.send(
        ev,
        _format_summary_image_message(
            image_b64,
            image_message_formatter=image_message_formatter,
        ),
    )

HERO_BY_GUID = {
    str(item.get("heroGuid")): item
    for item in OW_CONFIG.get("heroList", [])
    if item.get("heroGuid")
}
HERO_LOOKUP = {}
HERO_ALIASES_BY_GUID = defaultdict(list)
for item in OW_CONFIG.get("heroList", []):
    alias_keys = []
    for key in ("heroGuid", "id", "guid"):
        value = item.get(key)
        if not value:
            continue
        value = str(value)
        HERO_LOOKUP[value] = item
        alias_keys.append(value)
    canonical_guid = str(item.get("heroGuid") or (alias_keys[0] if alias_keys else ""))
    if canonical_guid:
        deduped_aliases = []
        for alias in [canonical_guid, *alias_keys]:
            if alias and alias not in deduped_aliases:
                deduped_aliases.append(alias)
        HERO_ALIASES_BY_GUID[canonical_guid] = deduped_aliases
MAP_BY_GUID = {
    str(item.get("guid")): item
    for item in OW_CONFIG.get("mapList", [])
    if item.get("guid")
}
HERO_ATTRS_BY_HERO = defaultdict(dict)
for item in OW_CONFIG.get("heroAttrList", []):
    hero_guid = str(item.get("heroGuid") or "")
    value_guid = str(item.get("valueGuid") or "")
    if hero_guid and value_guid:
        HERO_ATTRS_BY_HERO[hero_guid][value_guid] = item

HERO_AVG_PERCENT_KEYWORDS = ("率", "效率", "占比")
HERO_AVG_PERCENT_TEXTS = {"英雄获胜"}
HERO_AVG_RAW_VALUE_TEXTS = {"英雄获胜", "累计游戏时间", "累积游戏时间"}
HERO_AVG_RAW_VALUE_GUIDS = {"603482350067646497", "603482350067648623"}
HERO_AVG_SKIP_VALUE_GUIDS = {"603482350067646497"}
PERIOD_HIGHLIGHT_EXCLUDED_TEXTS = {"击杀", "助攻", "阵亡", "英雄获胜", "累计游戏时间", "累积游戏时间", "游戏时间"}
PERIOD_HIGHLIGHT_EXCLUDED_GUIDS = {"603482350067646495", "603482350067648392", "603482350067646506", "603482350067646497", "603482350067648623"}
GAME_TIME_GUID = "603482350067646497"
ATTR_TEXT_BY_GUID = {
    str(item.get("valueGuid")): item.get("valueText", str(item.get("valueGuid")))
    for item in OW_CONFIG.get("heroAttrList", [])
    if item.get("valueGuid")
}
QUICK_DIST_BUCKET_START = 500
QUICK_DIST_BUCKET_END = 4900
QUICK_DIST_BUCKET_STEP = 100
# v4 includes Emerald rankScore 445..449, omitted by older snapshots.
QUICK_DIST_SNAPSHOT_VERSION = 4
QUICK_DIST_RANK_SPANS = (
    (500, 1000, "青铜"),
    (1000, 1500, "白银"),
    (1500, 2000, "黄金"),
    (2000, 2500, "白金"),
    (2500, 3000, "翡翠"),
    (3000, 3500, "钻石"),
    (3500, 4000, "大师"),
    (4000, 4500, "宗师"),
    (4500, 5000, "英杰"),
)


def _extract_match_entries(payload, *preferred_keys):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    data = payload.get("data", payload)
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in preferred_keys or ("matchList", "recentMatchList"):
        value = data.get(key)
        if isinstance(value, list):
            return value
    return []


def _num(value, default=0):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value, default=0):
    return int(_num(value, default))


def _fmt_int(value):
    return f"{int(value):,}"


def _fmt_pct(wins, total):
    if not total:
        return "-"
    return f"{wins / total * 100:.1f}%"


def _fmt_time(seconds):
    seconds = int(seconds or 0)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _is_hero_avg_percent_stat(value_text):
    value_text = str(value_text or "")
    return value_text in HERO_AVG_PERCENT_TEXTS or any(keyword in value_text for keyword in HERO_AVG_PERCENT_KEYWORDS)


def _is_hero_avg_raw_stat(value_text, value_guid=None):
    return str(value_guid or "") in HERO_AVG_RAW_VALUE_GUIDS or str(value_text or "") in HERO_AVG_RAW_VALUE_TEXTS


def _clamp_percent_value(value):
    if value is None:
        return None
    return max(0.0, min(1.0, float(value)))


def _normalize_hero_rank_score(rank_score):
    return normalize_raw_rank_bucket(rank_score)


def _get_hero_avg_percent_guids(stat_guids=None):
    stat_guid_set = {str(guid) for guid in stat_guids} if stat_guids else None
    percent_guids = []
    for hero_attrs in HERO_ATTRS_BY_HERO.values():
        for value_guid, item in hero_attrs.items():
            if stat_guid_set is not None and value_guid not in stat_guid_set:
                continue
            if _is_hero_avg_percent_stat(item.get("valueText")):
                percent_guids.append(value_guid)
    return sorted(set(percent_guids))


def _format_hero_avg_value(value, value_text):
    if value is None:
        return "无数据"
    if _is_hero_avg_percent_stat(value_text):
        return f"{_clamp_percent_value(value):.1%}"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(value) >= 100:
        return _fmt_int(round(value))
    return f"{value:.1f}"


def normalize_dashen_hero_stat_value(value, user_time_sec, value_text=None, value_guid=None):
    if value is None:
        return None
    try:
        value = float(value)
        user_time_sec = float(user_time_sec or 0)
    except (TypeError, ValueError):
        return None
    if is_per_second_stat(value_guid):
        return value * 600
    if _is_hero_avg_percent_stat(value_text):
        return _clamp_percent_value(value)
    if _is_hero_avg_raw_stat(value_text, value_guid):
        return value
    time_coef = user_time_sec / 600
    if time_coef <= 0:
        return None
    return value / time_coef


def _classify_hero_average_band(current_value, ref):
    if current_value is None or not ref:
        return "unknown"
    if ref.get("top2") is not None and current_value >= ref["top2"]:
        return "top2"
    if ref.get("top5") is not None and current_value >= ref["top5"]:
        return "top5"
    if ref.get("top10") is not None and current_value >= ref["top10"]:
        return "top10"
    if ref.get("top20") is not None and current_value >= ref["top20"]:
        return "top20"
    if ref.get("avg") is not None and current_value > ref["avg"]:
        return "above_median"
    return "below_median"


def _mode_label(match):
    label = mode_label(match)
    if label == "角斗竞技":
        return "Comp Fight"
    if label == "角斗快速":
        return "Quick Fight"
    if _is_comp(match):
        return "Competitive"
    return "Quick Play"


def _is_comp(match):
    label = mode_label(match)
    if label != "模式未识别":
        return label.startswith("竞技") or label == "角斗竞技"
    return "sport" in str(match.get("gameMode") or match.get("_seasonSummaryMode") or "").lower()


def _is_fight(match):
    return "fight" in str(match.get("gameMode") or match.get("_seasonSummaryMode") or "").lower()


def _detail_root(detail):
    if not isinstance(detail, dict):
        return {}
    total_count = detail.get("totalCount")
    if isinstance(total_count, dict):
        # Some responses keep the roster beside totalCount rather than inside it.
        root = {key: value for key, value in detail.items() if key != "totalCount"}
        root.update(total_count)
        return root
    return detail


def _short_name(name, max_len=12):
    name = str(name or "Unknown")
    if len(name) <= max_len:
        return name
    return name[: max_len - 3] + "..."


def _hero_name(guid):
    hero = HERO_LOOKUP.get(str(guid), {}) or HERO_BY_GUID.get(str(guid), {})
    return hero.get("name") or "Unknown Hero"


def _map_name(guid):
    return MAP_BY_GUID.get(str(guid), {}).get("name") or "Unknown Map"


def _role_label(hero_guid):
    hero = HERO_LOOKUP.get(str(hero_guid), {}) or HERO_BY_GUID.get(str(hero_guid), {})
    role = str(hero.get("roleType") or "").lower()
    if role == "tank":
        return "Tank"
    if role in ("dps", "damage", "offense"):
        return "Damage"
    if role in ("healer", "support"):
        return "Support"
    return "Unknown"


def _estimate_summary_image_bytes(image):
    try:
        channels = max(1, len(image.getbands()))
    except Exception:
        channels = 4
    return max(1, int(image.width) * int(image.height) * channels)


def _get_cached_summary_image_copy(url):
    cached = _SUMMARY_IMAGE_CACHE.get(url)
    if cached is None:
        return None
    try:
        _SUMMARY_IMAGE_CACHE.move_to_end(url)
    except Exception:
        pass
    return cached.copy()


def _has_cached_summary_image(url):
    return str(url or "").strip() in _SUMMARY_IMAGE_CACHE


def _put_summary_image_cache(url, image):
    global _SUMMARY_PRELOAD_IMAGE_BYTES
    if not url or image is None:
        return False
    estimated_bytes = _estimate_summary_image_bytes(image)
    if estimated_bytes > SUMMARY_IMAGE_CACHE_MAX_BYTES:
        return False

    with _SUMMARY_PRELOAD_LOCK:
        old_image = _SUMMARY_IMAGE_CACHE.pop(url, None)
        if old_image is not None:
            _SUMMARY_PRELOAD_IMAGE_BYTES -= int(_SUMMARY_IMAGE_CACHE_BYTES_BY_URL.pop(url, 0))
        _SUMMARY_IMAGE_CACHE[url] = image.copy()
        _SUMMARY_IMAGE_CACHE_BYTES_BY_URL[url] = estimated_bytes
        _SUMMARY_PRELOAD_IMAGE_BYTES += estimated_bytes

        while (
            _SUMMARY_PRELOAD_IMAGE_BYTES > SUMMARY_IMAGE_CACHE_MAX_BYTES
            and len(_SUMMARY_IMAGE_CACHE) > 1
        ):
            old_url, _ = _SUMMARY_IMAGE_CACHE.popitem(last=False)
            _SUMMARY_PRELOAD_IMAGE_BYTES -= int(_SUMMARY_IMAGE_CACHE_BYTES_BY_URL.pop(old_url, 0))
    return True


def _get_cached_summary_cover_copy(cache_key):
    cached = _SUMMARY_COVER_CACHE.get(cache_key)
    if cached is None:
        return None
    try:
        _SUMMARY_COVER_CACHE.move_to_end(cache_key)
    except Exception:
        pass
    return cached.copy()


def _put_summary_cover_cache(cache_key, image):
    global _SUMMARY_COVER_CACHE_BYTES
    if image is None:
        return False
    estimated_bytes = _estimate_summary_image_bytes(image)
    if estimated_bytes > SUMMARY_COVER_CACHE_MAX_BYTES:
        return False

    with _SUMMARY_PRELOAD_LOCK:
        old_image = _SUMMARY_COVER_CACHE.pop(cache_key, None)
        if old_image is not None:
            _SUMMARY_COVER_CACHE_BYTES -= int(_SUMMARY_COVER_CACHE_BYTES_BY_KEY.pop(cache_key, 0))
        _SUMMARY_COVER_CACHE[cache_key] = image.copy()
        _SUMMARY_COVER_CACHE_BYTES_BY_KEY[cache_key] = estimated_bytes
        _SUMMARY_COVER_CACHE_BYTES += estimated_bytes

        while (
            _SUMMARY_COVER_CACHE_BYTES > SUMMARY_COVER_CACHE_MAX_BYTES
            and len(_SUMMARY_COVER_CACHE) > 1
        ):
            old_key, _ = _SUMMARY_COVER_CACHE.popitem(last=False)
            _SUMMARY_COVER_CACHE_BYTES -= int(_SUMMARY_COVER_CACHE_BYTES_BY_KEY.pop(old_key, 0))
    return True


async def _prefetch_summary_images(urls):
    deduped_urls = []
    seen = set()
    for url in urls or []:
        url = str(url or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        if _has_cached_summary_image(url):
            continue
        deduped_urls.append(url)
    if not deduped_urls:
        return
    await asyncio.gather(*(_load_summary_image(url) for url in deduped_urls), return_exceptions=True)


def _iter_summary_preload_urls():
    seen = set()
    for item in OW_CONFIG.get("heroList", []):
        for key in ("smallIconUrl", "ddHeroIcon", "circleIcon", "icon"):
            value = str(item.get(key) or "").strip()
            if value and value not in seen:
                seen.add(value)
                yield value
    for item in OW_CONFIG.get("mapList", []):
        value = str(item.get("icon") or "").strip()
        if value and value not in seen:
                seen.add(value)
                yield value


def _summary_extra_asset_path_for_url(url):
    raw_url = str(url or "").strip()
    if not raw_url:
        return None
    icon_name = raw_url.split("/")[-1].split("?")[0]
    suffix = Path(icon_name).suffix or ".png"
    digest = hashlib.sha256(raw_url.encode("utf-8")).hexdigest()
    SUMMARY_EXTRA_ASSET_DIR.mkdir(parents=True, exist_ok=True)
    return str(SUMMARY_EXTRA_ASSET_DIR / f"{digest}{suffix}")


def _summary_local_candidates_for_url(url):
    icon_name = str(url or "").split("/")[-1].split("?")[0]
    if not icon_name:
        return []
    candidates = []
    extra_path = _summary_extra_asset_path_for_url(url)
    if extra_path:
        candidates.append(extra_path)
    candidates.extend(
        [
            os.path.join(MODULE_DIR, "res", icon_name),
            os.path.join(MODULE_DIR, "cache", icon_name),
        ]
    )
    deduped = []
    for path in candidates:
        if path and path not in deduped:
            deduped.append(path)
    return deduped


def _preload_summary_local_images():
    global _SUMMARY_PRELOAD_IMAGE_COUNT
    loaded_any = False
    for url in _iter_summary_preload_urls():
        if _has_cached_summary_image(url):
            continue
        local_path = next((path for path in _summary_local_candidates_for_url(url) if os.path.exists(path)), None)
        if not local_path:
            continue
        try:
            with Image.open(local_path) as raw_img:
                image = raw_img.convert("RGBA")
        except Exception:
            continue
        if _put_summary_image_cache(url, image):
            _SUMMARY_PRELOAD_IMAGE_COUNT += 1
            loaded_any = True
    if loaded_any:
        logging.getLogger("overstats").debug(
            f"[season-summary-preload] warmed_images={_SUMMARY_PRELOAD_IMAGE_COUNT} "
            f"used_mb={_SUMMARY_PRELOAD_IMAGE_BYTES / (1024 * 1024):.1f}/{SUMMARY_PRELOAD_IMAGE_BUDGET_MB}"
        )


def _summary_preload_worker():
    started_at = datetime.datetime.now()
    try:
        _preload_summary_local_images()
    except Exception as exc:
        logging.getLogger("overstats").exception("Summary preload failed", extra={"file_only": True})
    finally:
        cost_ms = int((datetime.datetime.now() - started_at).total_seconds() * 1000)
        logging.getLogger("overstats").debug(f"[season-summary-preload] finished cost_ms={cost_ms}")


def _start_summary_preload():
    global _SUMMARY_PRELOAD_THREAD_STARTED
    if not SUMMARY_PRELOAD_IMAGES_ENABLED or _SUMMARY_PRELOAD_THREAD_STARTED:
        return
    _SUMMARY_PRELOAD_THREAD_STARTED = True
    thread = threading.Thread(
        target=_summary_preload_worker,
        name="season-summary-preload",
        daemon=True,
    )
    thread.start()


_start_summary_preload()


def _get_url_semaphore():
    loop = asyncio.get_running_loop()
    loop_key = id(loop)
    semaphore = _SEASON_SUMMARY_URL_SEMAPHORES.get(loop_key)
    if semaphore is None:
        semaphore = asyncio.Semaphore(SEASON_SUMMARY_URL_LIMIT)
        _SEASON_SUMMARY_URL_SEMAPHORES[loop_key] = semaphore
    return semaphore


async def _limited_call(awaitable_factory):
    async with _get_url_semaphore():
        return await awaitable_factory()


async def _fetch_normal_match_page(customer_token, game_mode, page):
    try:
        payload = await _limited_call(
            lambda: request_client().query_match_list(
                customer_token,
                game_mode,
                page=page,
                season=int(season),
            )
        )
    except Exception:
        logging.getLogger("overstats").exception(
            "Match list failed | mode=%s page=%s", game_mode, page, extra={"file_only": True}
        )
        return []
    if not payload or payload.get("code") != 0:
        return []
    return _extract_match_entries(payload, "matchList", "recentMatchList")


async def _fetch_normal_match_list(customer_token, game_mode):
    match_list = []
    page = 1
    batch_size = SEASON_SUMMARY_URL_LIMIT
    while True:
        pages = range(page, page + batch_size)
        results = await asyncio.gather(
            *[_fetch_normal_match_page(customer_token, game_mode, current_page) for current_page in pages]
        )
        batch_has_data = False
        for entries in results:
            if not entries:
                continue
            batch_has_data = True
            for item in entries:
                if not isinstance(item, dict):
                    continue
                item = dict(item)
                item["_seasonSummaryMode"] = game_mode
                item.setdefault("gameMode", game_mode)
                match_list.append(item)
        if not batch_has_data:
            break
        page += batch_size
    return match_list


async def _fetch_fight_match_list(customer_token):
    all_matches = []
    for game_mode in ("QuickFight", "LeisureFight", "SportFight"):
        page = 1
        while True:
            payloads = await asyncio.gather(
                *[
                    _limited_call(
                        lambda game_mode=game_mode, current_page=page + offset: get_fight_match_list(
                            customer_token,
                            game_mode,
                            current_page,
                            season,
                        )
                    )
                    for offset in range(SEASON_SUMMARY_URL_LIMIT)
                ]
            )
            batch_has_data = False
            for payload in payloads:
                entries = _extract_match_entries(payload, "matchList", "recentMatchList")
                if not entries:
                    continue
                batch_has_data = True
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    item = dict(item)
                    item["gameMode"] = game_mode
                    item["_seasonSummaryFight"] = True
                    all_matches.append(item)
            if not batch_has_data:
                break
            page += SEASON_SUMMARY_URL_LIMIT
    return all_matches


async def _fetch_season_match_lists(customer_token):
    quick, comp, fight = await asyncio.gather(
        _fetch_normal_match_list(customer_token, "leisure"),
        _fetch_normal_match_list(customer_token, "sport"),
        _fetch_fight_match_list(customer_token),
    )

    matches = []
    for source, mode in ((quick or [], "leisure"), (comp or [], "sport")):
        for item in source:
            if not isinstance(item, dict):
                continue
            item = dict(item)
            item["_seasonSummaryMode"] = mode
            item.setdefault("gameMode", mode)
            matches.append(item)
    matches.extend(fight or [])

    deduped = []
    seen = set()
    for item in matches:
        match_id = item.get("matchId")
        if match_id and match_id in seen:
            continue
        if match_id:
            seen.add(match_id)
        deduped.append(item)
    deduped.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    return deduped


async def _fetch_details(customer_token, matches, *, history=False):
    if not matches:
        return []
    label = "历史对局" if history else "对局详情"
    step = 6 if history else 5

    async def fetch_one(match):
        match_id = match.get("matchId")
        if not match_id:
            return match, None
        is_fight_match = _is_fight(match)
        if preview_history.namespace.get() is not None:
            method = ds_get_single_fight_match if is_fight_match else ds_get_single_match
            payload = await preview_history.detail(
                customer_token, match_id, is_fight_match,
                lambda: _limited_call(lambda: method(customer_token, match_id)))
            return match, (payload.get("data") or {}) if payload and payload.get("code") == 0 else None
        now_ts = time.time()
        cache_key = (str(customer_token), str(match_id), "fight" if is_fight_match else "normal")
        cached = _SUMMARY_DETAIL_CACHE.get(cache_key)
        if cached and cached.get("expiry", 0) > now_ts:
            try:
                _SUMMARY_DETAIL_CACHE.move_to_end(cache_key)
            except Exception:
                pass
            return match, cached.get("data")

        if is_fight_match:
            payload = await _limited_call(lambda: ds_get_single_fight_match(customer_token, match_id))
        else:
            payload = await _limited_call(lambda: ds_get_single_match(customer_token, match_id))
        if payload and payload.get("code") == 0:
            data = payload.get("data") or {}
            _SUMMARY_DETAIL_CACHE[cache_key] = {
                "expiry": now_ts + SUMMARY_DETAIL_CACHE_TTL,
                "data": data,
            }
            while len(_SUMMARY_DETAIL_CACHE) > SUMMARY_DETAIL_CACHE_MAX:
                _SUMMARY_DETAIL_CACHE.popitem(last=False)
            return match, data
        return match, None

    completed = 0

    async def fetch_counted(match):
        nonlocal completed
        pair = await fetch_one(match)
        completed += 1
        report(f"正在读取{label}（{completed}/{len(matches)}）", step)
        return pair

    report(f"正在读取{label}（0/{len(matches)}）", step)
    return await asyncio.gather(*(fetch_counted(match) for match in matches))


def _find_me(detail, resolved_target, *, roster_row=False):
    detail = _detail_root(detail)
    if not detail:
        return None, None, {}

    full_id = str(resolved_target.get("full_id") or "").strip().casefold()
    bnet_id = str(resolved_target.get("bnet_id") or "").strip()
    customer_token = str(resolved_target.get("customer_token") or "").strip()
    name_map = {str(k): v for k, v in (detail.get("nameMap") or {}).items()}

    players = []
    for side in ("teammateList", "enemyList"):
        for player in detail.get(side) or []:
            if not roster_row:
                player = dict(player)
                if not player.get("name") and player.get("bnetId") is not None:
                    player["name"] = name_map.get(str(player.get("bnetId")), "")
            players.append((side, player))

    # Prefer stable identifiers over display names, which may be stale or cased differently.
    for side, player in players:
        if customer_token and str(player.get("customerToken") or "") == customer_token:
            return side, player, name_map
    for side, player in players:
        if bnet_id and str(player.get("bnetId")) == bnet_id:
            return side, player, name_map
    candidates = [(side, player) for side, player in players
                  if full_id and "#" in full_id and full_id in {
                      str(player.get("name") or "").strip().casefold(),
                      str(name_map.get(str(player.get("bnetId"))) or "").strip().casefold(),
                  }]
    if len(candidates) == 1:
        side, player = candidates[0]
        return side, player, name_map
    return None, None, name_map


def _resolve_me_player_detail(detail, resolved_target):
    raw_detail = detail if isinstance(detail, dict) else {}
    root = _detail_root(raw_detail)
    _, me, _ = _find_me(root, resolved_target)

    top_level_hero_list = raw_detail.get("heroList") or root.get("heroList")
    if isinstance(top_level_hero_list, list) and top_level_hero_list:
        merged = dict(me or {})
        merged["heroList"] = top_level_hero_list
        if not merged.get("bnetId") and raw_detail.get("bnetId") is not None:
            merged["bnetId"] = raw_detail.get("bnetId")
        return merged

    return me


def _mercy_only_period(title, period_keys, period_players):
    minimum = {"今日总结": 5, "昨日总结": 5, "本周总结": 20}.get(title)
    if minimum is None or len(period_keys) < minimum or "" in period_keys:
        return False
    confirmed = set()
    for match, key, player in period_players:
        if match.get("heroGuid") and _canonical_hero_guid(match["heroGuid"]) != MERCY_HERO_GUID:
            return False
        heroes = (player or {}).get("heroList")
        if not isinstance(heroes, list) or not heroes:
            continue
        played = False
        for hero in heroes:
            if not isinstance(hero, dict):
                return False
            seconds = _baseline_number(hero.get("userTimeSec"))
            stat_map = hero.get("statMap")
            if not seconds and isinstance(stat_map, dict):
                stat_seconds = _baseline_number(_get_stat_value(stat_map, GAME_TIME_GUID, None))
                if stat_seconds is not None:
                    seconds = stat_seconds
            if seconds == 0:
                continue
            if _canonical_hero_guid(hero.get("heroGuid") or hero.get("heroId")) != MERCY_HERO_GUID:
                return False
            played = True
        if played:
            confirmed.add(key)
    return confirmed == period_keys


def _player_name(player, name_map):
    if not player:
        return "Unknown"
    return player.get("name") or name_map.get(str(player.get("bnetId"))) or str(player.get("bnetId") or "Unknown")


def _party_size(me):
    return min(5, max(1, len(me.get("friendBnetIds") or []) + 1))


def _champion_party_ids(roster, focus_id):
    # Roster entries can report only part of a party. Resolve overlapping
    # reports on the player's side before counting this match.
    groups = [
        {player_id, *(str(friend) for friend in player["friendBnetIds"] if friend)}
        for player_id, player in roster.items()
        if isinstance(player.get("friendBnetIds"), (list, tuple))
    ]
    members = {focus_id}
    while True:
        expanded = members.union(*(group for group in groups if group & members))
        if expanded == members:
            return members if len(members) > 1 and members <= roster.keys() else set()
        members = expanded


def _champion_hero(player, hero_list=None):
    hero = max(
        (item for item in (hero_list or player.get("heroList") or []) if isinstance(item, dict)),
        key=lambda item: _num(item.get("userTimeSec")),
        default={},
    )
    return _canonical_hero_guid(hero.get("heroGuid") or hero.get("heroId") or player.get("heroGuid"))


def _summary_performance(match, root):
    def role_of(player):
        for row in (player, *(player.get("heroList") or [])):
            if not isinstance(row, dict):
                continue
            for field in ("heroGuid", "heroId", "guid", "id"):
                if row.get(field):
                    role = _role_label(row[field])
                    if role and role != "Unknown":
                        return role
        return "Unknown"

    return score_match(with_score_context(root, match), role_of)


def _build_champion_squad(matches, detail_pairs, resolved_target):
    period = {_award_key({"match": match}): match for match in matches}
    squads = defaultdict(list)
    seen = set()
    for match, detail in detail_pairs:
        key = _award_key({"match": match})
        if not key or key not in period or key in seen:
            continue
        match = period[key]
        mode = str(match.get("gameMode") or match.get("_seasonSummaryMode") or "").strip().casefold()
        result = _num(match.get("matchRet"), None)
        if not mode or result not in (-1, 0, 1, 2):
            continue
        root = _detail_root(detail)
        side, me, names = _find_me(root, resolved_target)
        focus_id = str((me or {}).get("bnetId") or "")
        if not focus_id:
            continue
        allies = [player for player in root.get(side) or [] if isinstance(player, dict)]
        roster = {str(player["bnetId"]): player for player in allies if player.get("bnetId")}
        members = _champion_party_ids(roster, focus_id)
        if not members:
            continue
        seen.add(key)
        squads[mode, tuple(sorted(members))].append({
            "match": match, "root": root, "allies": allies, "side": side,
            "focus_id": focus_id, "names": names, "result": result,
            "timestamp": _baseline_number(match.get("beginTs")) or 0,
        })

    candidates = []
    for (_, members), games in squads.items():
        wins = [game for game in games if game["result"] == 1]
        losses = sum(game["result"] not in (0, 1) for game in games)
        net_wins = len(wins) - losses
        if len(games) >= 3 and len(wins) >= 2 and net_wins > 0:
            rank = (net_wins, len(wins) / len(games), max(game["timestamp"] for game in wins))
            candidates.append((rank, members, len(games), wins))
    if not candidates:
        return None

    _, members, game_count, wins = max(candidates, key=lambda candidate: candidate[0])
    for game in wins:
        root = game["root"]
        performance = _summary_performance(game["match"], root)
        scores = [performance.by_player[id(player)] for player in game["allies"]
                  if not performance.provisional and str(player.get("bnetId")) in members]
        game["score"] = min(scores) if len(scores) == len(members) else None

    best = max(
        wins,
        key=lambda game: (game["score"] is not None, game["score"] or 0, game["timestamp"]),
    )
    team = []
    for player in best["allies"]:
        player_id = str(player.get("bnetId") or "")
        is_focus = player_id == best["focus_id"]
        is_member = player_id in members
        team.append({
            "name": (resolved_target.get("full_id") if is_focus else None) or _player_name(player, best["names"]),
            "avatar": (resolved_target.get("icon_url") if is_focus else None)
                      or player.get("icon") or player.get("avatar") or player.get("playerIcon"),
            "hero": _champion_hero(player, best["root"].get("heroList") if is_focus else None),
            "member": is_member,
            "kda": tuple(_baseline_number(player.get(stat)) for stat in KDA_FIELDS),
        })
    role_order = {"Tank": 0, "Damage": 1, "Support": 2}
    team.sort(key=lambda player: role_order.get(_role_label(player["hero"]), len(role_order)))
    return {
        "lineup": [player for player in team if player["member"]], "team": team, "match": best["match"],
        "map_guid": best["match"].get("mapGuid") or best["root"].get("mapGuid"),
        "seconds": _baseline_number(best["root"].get("gameTimeSec")), "timestamp": best["timestamp"],
        "game_count": game_count,
    }


def _update_counter(counter, key, amount=1):
    if key:
        counter[str(key)] += amount


def _period_rank_counts(detail_pairs, period_keys):
    observations = []
    for match, detail in detail_pairs:
        if _award_key({"match": match}) not in period_keys or not mode_label(match).startswith("竞技"):
            continue
        root = _detail_root(detail)
        scores = {}
        for roster, key in (("teammateList", "team_scores"), ("enemyList", "enemy_scores")):
            scores[key] = [
                rank_info_score_to_strength(player.get("rankInfo") or player.get("rank_info"))
                for player in root.get(roster) or [] if isinstance(player, dict)
            ]
        observations.append(scores)
    return rank_distribution_counts(observations)


def _representative_hero(player):
    ref = player.get("heroGuid") or player.get("heroId")
    return _canonical_hero_guid(ref) if ref else _champion_hero(player)


def _build_stats(matches, detail_pairs, resolved_target):
    # Keep the pair together across renames and changes in friendship status.
    pair_totals = defaultdict(dict)
    stats = {
        "hero_popularity": Counter(),
        "strength_samples": [],
        "total": len(matches),
        "wins": 0,
        "ties": 0,
        "losses": 0,
        "total_time": 0,
        "total_kill": 0,
        "total_assist": 0,
        "total_death": 0,
        "total_damage": 0,
        "total_healing": 0,
        "total_blocked": 0,
        "total_final_hit": 0,
        "total_solo_kills": 0,
        "total_damage_taken": 0,
        "total_healing_taken": 0,
        "total_objective_time": 0,
        "maps": defaultdict(lambda: {"total": 0, "wins": 0}),
        "friends": defaultdict(lambda: {"games": 0, "wins": 0, "time": 0, "bnet_id": "", "risk_status": None, "objective_time": 0, "deaths": 0, "damage_taken": 0, "endorse_received": 0, "heroes": set()}),
        "strangers": Counter(),
        "stranger_details": defaultdict(lambda: {"games": 0, "wins": 0, "time": 0, "bnet_id": "", "risk_status": None, "objective_time": 0, "deaths": 0, "damage_taken": 0, "endorse_received": 0, "heroes": set()}),
        "party": Counter(),
        "party_wins": Counter(),
        "heroes": Counter(),
        "hero_medals": defaultdict(lambda: {"K": 0, "H": 0, "D": 0, "M": 0, "wins": 0}),
        "roles": Counter(),
        "perks": Counter(),
        "mods": Counter(),
        "hours": Counter(),
        "comp_hour_total": Counter(),
        "comp_hour_wins": Counter(),
        "endorse_received": Counter(),
        "endorse_given": Counter(),
        "endorse_received_team": 0,
        "endorse_received_enemy": 0,
        "mode_total": Counter(),
        "mode_wins": Counter(),
        "detail_count": 0,
        "top3_strongest": [],
        "top3_worst": [],
    }

    for match in matches:
        ret = _int(match.get("matchRet"))
        if ret == 1:
            stats["wins"] += 1
        elif ret == 0:
            stats["ties"] += 1
        else:
            stats["losses"] += 1

        map_guid = match.get("mapGuid")
        if map_guid:
            stats["maps"][str(map_guid)]["total"] += 1
            if ret == 1:
                stats["maps"][str(map_guid)]["wins"] += 1

        hero_guid = match.get("heroGuid")
        _update_counter(stats["heroes"], hero_guid)
        _update_counter(stats["roles"], _role_label(hero_guid))

        ts = match.get("beginTs")
        if ts:
            hour = datetime.datetime.fromtimestamp(_num(ts) / 1000).hour
            stats["hours"][hour] += 1
            if _is_comp(match):
                stats["comp_hour_total"][hour] += 1
                if ret == 1:
                    stats["comp_hour_wins"][hour] += 1

        mode = _mode_label(match)
        stats["mode_total"][mode] += 1
        if ret == 1:
            stats["mode_wins"][mode] += 1

        stats["total_kill"] += _int(match.get("kill"))
        stats["total_assist"] += _int(match.get("assist"))
        stats["total_death"] += _int(match.get("death"))
        stats["total_damage"] += _int(match.get("heroDamage"))
        stats["total_healing"] += _int(match.get("cure"))
        stats["total_blocked"] += _int(match.get("resistDamage"))

    for match, detail in detail_pairs:
        detail = _detail_root(detail)
        if not detail:
            continue
        for roster in ("teammateList", "enemyList"):
            for member in detail.get(roster) or []:
                hero = _representative_hero(member)
                if hero and hero != "0":
                    stats["hero_popularity"][hero] += 1
        side, me, name_map = _find_me(detail, resolved_target)
        if not me:
            continue
        stats["detail_count"] += 1
        ret = _int(match.get("matchRet"))
        game_time = _int(detail.get("gameTimeSec"))
        stats["total_time"] += game_time

        stats["total_kill"] += max(0, _int(me.get("kill")) - _int(match.get("kill")))
        stats["total_assist"] += max(0, _int(me.get("assist")) - _int(match.get("assist")))
        stats["total_death"] += max(0, _int(me.get("death")) - _int(match.get("death")))
        stats["total_damage"] += max(0, _int(me.get("heroDamage")) - _int(match.get("heroDamage")))
        stats["total_healing"] += max(0, _int(me.get("cure")) - _int(match.get("cure")))
        stats["total_blocked"] += max(0, _int(me.get("resistDamage")) - _int(match.get("resistDamage")))
        stats["total_final_hit"] += _int(me.get("finalHit") or me.get("finalBlows"))
        stats["total_solo_kills"] += _int(me.get("soloKills"))
        stats["total_damage_taken"] += _int(me.get("damageTaken"))
        stats["total_healing_taken"] += _int(me.get("healingTaken"))
        stats["total_objective_time"] += _num(me.get("targetCompetingTime"))

        if me.get("heroGuid") and not match.get("heroGuid"):
            _update_counter(stats["heroes"], me.get("heroGuid"))
            _update_counter(stats["roles"], _role_label(me.get("heroGuid")))

        current_hero_guid = me.get("heroGuid") or match.get("heroGuid")
        if current_hero_guid and (detail.get("teammateList") or []):
            teammates_for_medals = detail.get("teammateList") or []
            max_kill = max((_int(player.get("kill")) for player in teammates_for_medals), default=0)
            max_healing = max((_int(player.get("cure")) for player in teammates_for_medals), default=0)
            max_damage = max((_int(player.get("heroDamage")) for player in teammates_for_medals), default=0)
            max_blocked = max((_int(player.get("resistDamage")) for player in teammates_for_medals), default=0)
            medal_data = stats["hero_medals"][str(current_hero_guid)]
            if ret == 1:
                medal_data["wins"] += 1
            if _int(me.get("kill")) >= max_kill and max_kill > 0:
                medal_data["K"] += 1
            if _int(me.get("cure")) >= max_healing and max_healing > 0:
                medal_data["H"] += 1
            if _int(me.get("heroDamage")) >= max_damage and max_damage > 0:
                medal_data["D"] += 1
            if _int(me.get("resistDamage")) >= max_blocked and max_blocked > 0:
                medal_data["M"] += 1

        for perk_guid in me.get("traitGuids") or []:
            _update_counter(stats["perks"], perk_guid)
        for mod_guid in me.get("modGuids") or []:
            _update_counter(stats["mods"], mod_guid)

        party_size = _party_size(me)
        stats["party"][party_size] += 1
        if preview_regions.get() is not None:
            stats.setdefault("preview_parties", {}).setdefault(party_size, []).append(match)
        if ret == 1:
            stats["party_wins"][party_size] += 1

        friends = {str(item) for item in (me.get("friendBnetIds") or [])}
        lobby = []
        points = {}
        performance = None
        if not _is_fight(match):
            performance = _summary_performance(match, detail)
            mode = match.get("gameMode") or match.get("game_mode") or match.get("_seasonSummaryMode") or ""
            points = carry_points(
                detail, lambda p: _role_label(p.get("heroGuid") or p.get("heroId")),
                mode, match.get("matchRet"),
            )
            for member in (detail.get("teammateList") or []) + (detail.get("enemyList") or []):
                durations = [( _num(h.get("userTimeSec")), h.get("heroGuid") or h.get("heroId"))
                             for h in member.get("heroList") or [] if isinstance(h, dict)]
                main = max(durations, key=lambda item: item[0], default=(0, None))
                hero = main[1] if main[0] > 0 and main[1] else member.get("heroGuid")
                lobby.append((member, {"role": _role_label(hero), "rates": _award_rates(member, game_time)}))
            if game_time >= 180:
                split = len(detail.get("teammateList") or [])
                records = [record for _, record in lobby]
                allies, opponents = records[:split], records[split:]
                if side == "enemyList":
                    allies, opponents = opponents, allies
                sample = team_strength(allies, opponents)
                if sample is not None:
                    stats["strength_samples"].append(sample)
        received_from = {str(item) for item in me.get("endorserBnetIds") or []}
        my_id = str(me.get("bnetId") or "")
        for player in detail.get(side) or []:
            if str(player.get("bnetId")) == str(me.get("bnetId")):
                continue
            name = _player_name(player, name_map)
            contact = stats["friends" if str(player.get("bnetId")) in friends else "stranger_details"][name]
            player_id = str(player.get("bnetId") or "")
            if preview_regions.get() is not None:
                contact.setdefault("preview_matches", []).append(match)
            if contact.get("bnet_id") and contact["bnet_id"] != player_id:
                contact["ambiguous_id"] = True
            if player_id and my_id:
                given = any(str(item) == my_id for item in player.get("endorserBnetIds") or [])
                received = player_id in received_from
                contact["pair_endorsements"] = contact.get("pair_endorsements", 0) + given + received
                if given and received:
                    contact["mutual_games"] = contact.get("mutual_games", 0) + 1
            accumulate_award_metrics(contact, player, game_time)
            if ret not in (0, 1):
                contact["losses"] = contact.get("losses", 0) + 1
            teammate_kda = (_int(player.get("kill")) + _int(player.get("assist"))) / max(1, _int(player.get("death")))
            teammate_hero_guid = _representative_hero(player)
            if teammate_hero_guid and teammate_hero_guid != "0":
                contact["heroes"].add(teammate_hero_guid)
            usage = contact.setdefault("hero_usage", Counter())
            timed = [(h.get("heroGuid") or h.get("heroId"), _num(h.get("userTimeSec")))
                     for h in player.get("heroList") or [] if isinstance(h, dict)]
            if any(hero and seconds > 0 for hero, seconds in timed):
                for hero, seconds in timed:
                    if hero and seconds > 0:
                        usage[_canonical_hero_guid(hero)] += seconds
            elif teammate_hero_guid:
                usage[_canonical_hero_guid(teammate_hero_guid)] += max(1, game_time)
            if performance and not performance.provisional and id(player) in performance.by_player:
                contact["rated_games"] = contact.get("rated_games", 0) + 1
                contact["bot_games"] = contact.get("bot_games", 0) + (performance.grade_for(player) in ("C", "D"))
            teammate_risk_status = None
            if "riskStatus" in player:
                parsed_teammate_risk = parse_risk_status({"riskStatus": player.get("riskStatus")})
                teammate_risk_status = parsed_teammate_risk.to_dict() if parsed_teammate_risk else None
            teammate_entry = {
                "match_id": match.get("matchId"),
                "kda": teammate_kda,
                "name": name,
                "heroGuid": teammate_hero_guid,
                "mapGuid": match.get("mapGuid") or detail.get("mapGuid"),
                "risk_status": teammate_risk_status,
            }
            existing_best = next((item for item in stats["top3_strongest"] if item["name"] == name), None)
            if existing_best is None:
                stats["top3_strongest"].append(teammate_entry)
            elif teammate_kda > existing_best["kda"]:
                stats["top3_strongest"].remove(existing_best)
                stats["top3_strongest"].append(teammate_entry)
            stats["top3_strongest"].sort(key=lambda item: item["kda"], reverse=True)
            stats["top3_strongest"] = stats["top3_strongest"][:3]

            existing_worst = next((item for item in stats["top3_worst"] if item["name"] == name), None)
            if existing_worst is None:
                stats["top3_worst"].append(teammate_entry)
            elif teammate_kda < existing_worst["kda"]:
                stats["top3_worst"].remove(existing_worst)
                stats["top3_worst"].append(teammate_entry)
            stats["top3_worst"].sort(key=lambda item: item["kda"])
            stats["top3_worst"] = stats["top3_worst"][:3]

            if player_id not in friends:
                stats["strangers"][name] += 1
            if player_id:
                contact["bnet_id"] = player_id
                if player_id in points:
                    add_carry_game(pair_totals[player_id], points, my_id, player_id)
            if teammate_risk_status:
                contact["risk_status"] = teammate_risk_status
            contact["games"] += 1
            contact["time"] += game_time
            contact["objective_time"] += _num(player.get("targetCompetingTime"))
            contact["deaths"] += _int(player.get("death"))
            contact["damage_taken"] += _int(player.get("damageTaken"))
            contact["endorse_received"] += len(player.get("endorserBnetIds") or [])
            if ret == 1:
                contact["wins"] += 1

        all_players = (detail.get("teammateList") or []) + (detail.get("enemyList") or [])
        id_to_name = {
            str(player.get("bnetId")): _player_name(player, name_map)
            for player in all_players
            if player.get("bnetId") is not None
        }
        teammate_ids = {str(player.get("bnetId")) for player in detail.get(side) or []}

        for endorser_id in me.get("endorserBnetIds") or []:
            endorser_id = str(endorser_id)
            stats["endorse_received"][id_to_name.get(endorser_id, endorser_id)] += 1
            if endorser_id in teammate_ids:
                stats["endorse_received_team"] += 1
            else:
                stats["endorse_received_enemy"] += 1

        my_bnet_id = str(me.get("bnetId"))
        for player in all_players:
            if str(player.get("bnetId")) == my_bnet_id:
                continue
            if my_bnet_id in {str(item) for item in (player.get("endorserBnetIds") or [])}:
                stats["endorse_given"][_player_name(player, name_map)] += 1

    for bucket in ("friends", "stranger_details"):
        for contact in stats[bucket].values():
            if not contact.get("ambiguous_id"):
                contact.update(pair_totals.get(contact["bnet_id"], {}))
    return stats


def _rank_distribution_cache_file(target_day):
    os.makedirs(RANK_DISTRIBUTION_CACHE_DIR, exist_ok=True)
    return os.path.join(RANK_DISTRIBUTION_CACHE_DIR, f"{target_day.isoformat()}.json")


def _read_rank_distribution_snapshot(target_day):
    cache_file = _rank_distribution_cache_file(target_day)
    if not os.path.exists(cache_file):
        return None
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _score_bucket_key(score):
    try:
        score = int(float(score))
    except (TypeError, ValueError):
        return None
    if score <= 0:
        return None
    score = max(QUICK_DIST_BUCKET_START, min(QUICK_DIST_BUCKET_END, score))
    return ((score - QUICK_DIST_BUCKET_START) // QUICK_DIST_BUCKET_STEP) * QUICK_DIST_BUCKET_STEP + QUICK_DIST_BUCKET_START


def _all_rank_bucket_keys():
    return list(range(QUICK_DIST_BUCKET_START, QUICK_DIST_BUCKET_END + QUICK_DIST_BUCKET_STEP, QUICK_DIST_BUCKET_STEP))


def _major_rank_breakpoints():
    return [
        ("青铜", 700),
        ("白银", 1200),
        ("黄金", 1700),
        ("白金", 2200),
        ("翡翠", 2700),
        ("钻石", 3200),
        ("大师", 3700),
        ("宗师", 4200),
        ("英杰", 4700),
    ]


def _quick_dist_rank_label(score):
    bucket = _score_bucket_key(score)
    if bucket is None:
        return "未定级"
    for lower, upper, label in QUICK_DIST_RANK_SPANS:
        if lower <= bucket < upper:
            tier_idx = max(0, min(4, int((bucket - lower) // QUICK_DIST_BUCKET_STEP)))
            return f"{label}{5 - tier_idx}"
    return "英杰1"


def _is_rank_distribution_snapshot_compatible(snapshot):
    if not isinstance(snapshot, dict):
        return False
    if int(snapshot.get("version") or 0) != QUICK_DIST_SNAPSHOT_VERSION:
        return False
    bucket_counts = snapshot.get("bucket_counts")
    if not isinstance(bucket_counts, dict) or not bucket_counts:
        return False
    expected_keys = {str(bucket) for bucket in _all_rank_bucket_keys()}
    actual_keys = {str(key) for key in bucket_counts.keys()}
    return bool(expected_keys & actual_keys)


def _build_rank_distribution_snapshot(target_day):
    bucket_counts = {str(bucket): 0 for bucket in _all_rank_bucket_keys()}
    total_samples = 0
    try:
        rank_rows = _GROUP_TITLE_DB.get_all_rank() or []
    except Exception:
        rank_rows = []
    for row in rank_rows:
        if not isinstance(row, dict):
            continue
        for key in ("tank", "dps", "healer"):
            strength = raw_rank_score_to_strength(row.get(key))
            bucket = _score_bucket_key(strength)
            if bucket is None:
                continue
            bucket_counts[str(bucket)] = bucket_counts.get(str(bucket), 0) + 1
            total_samples += 1
    peak_bucket = None
    peak_count = 0
    for bucket in _all_rank_bucket_keys():
        count = int(bucket_counts.get(str(bucket), 0))
        if count > peak_count:
            peak_count = count
            peak_bucket = bucket
    payload = {
        "version": QUICK_DIST_SNAPSHOT_VERSION,
        "date": target_day.isoformat(),
        "bucket_counts": bucket_counts,
        "total_samples": total_samples,
        "peak_bucket": peak_bucket,
        "peak_count": peak_count,
        "cached_at": int(datetime.datetime.now().timestamp()),
    }
    cache_file = _rank_distribution_cache_file(target_day)
    try:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:
        pass
    return payload


async def _build_rank_distribution_snapshot_from_ranking_dist(target_day):
    bucket_counts = {str(bucket): 0 for bucket in _all_rank_bucket_keys()}
    total_samples = 0
    try:
        ranking_result = await ranking_dist2(0)
    except Exception:
        ranking_result = None

    if not isinstance(ranking_result, tuple) or len(ranking_result) < 2:
        return None

    _, rank_scores = ranking_result
    raw_scores = [int(float(score)) for score in (rank_scores or []) if score]
    logging.getLogger("overstats").debug(
        "Quick distribution raw %s",
        {
            "count": len(raw_scores),
            "min": min(raw_scores) if raw_scores else None,
            "max": max(raw_scores) if raw_scores else None,
            "sample": raw_scores[:12],
        },
    )
    for score in rank_scores or []:
        strength = raw_rank_score_to_strength(score)
        bucket = _score_bucket_key(strength)
        if bucket is None:
            continue
        bucket_counts[str(bucket)] = bucket_counts.get(str(bucket), 0) + 1
        total_samples += 1

    if total_samples <= 0:
        return None

    peak_bucket = None
    peak_count = 0
    for bucket in _all_rank_bucket_keys():
        count = int(bucket_counts.get(str(bucket), 0))
        if count > peak_count:
            peak_count = count
            peak_bucket = bucket

    payload = {
        "version": QUICK_DIST_SNAPSHOT_VERSION,
        "date": target_day.isoformat(),
        "bucket_counts": bucket_counts,
        "total_samples": total_samples,
        "peak_bucket": peak_bucket,
        "peak_count": peak_count,
        "cached_at": int(datetime.datetime.now().timestamp()),
    }
    cache_file = _rank_distribution_cache_file(target_day)
    try:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:
        pass
    return payload


def _get_rank_distribution_snapshot(target_day=None):
    if target_day is None:
        target_day = datetime.datetime.now().date()
    snapshot = _read_rank_distribution_snapshot(target_day)
    if snapshot and int(snapshot.get("total_samples") or 0) > 0 and _is_rank_distribution_snapshot_compatible(snapshot):
        return snapshot
    built_snapshot = _build_rank_distribution_snapshot(target_day)
    # Never reuse an incompatible snapshot when rebuilding has no samples.
    if int(built_snapshot.get("total_samples") or 0) > 0:
        return built_snapshot
    return snapshot if snapshot and _is_rank_distribution_snapshot_compatible(snapshot) else built_snapshot


def _sample_period_quick_matches(matches, max_samples=12):
    quick_matches = [
        dict(match)
        for match in (matches or [])
        if isinstance(match, dict)
        and match.get("matchId")
        and not _is_comp(match)
        and not _is_fight(match)
    ]
    quick_matches.sort(key=lambda item: item.get("beginTs") or 0)
    if len(quick_matches) <= max_samples:
        return quick_matches
    sample_count = min(max_samples, len(quick_matches))
    picked = []
    used = set()
    for idx in range(sample_count):
        mapped_idx = round(idx * (len(quick_matches) - 1) / max(sample_count - 1, 1))
        if mapped_idx in used:
            continue
        used.add(mapped_idx)
        picked.append(quick_matches[mapped_idx])
    return picked


async def _build_quick_strength_distribution_data(customer_token, matches):
    sampled_matches = _sample_period_quick_matches(matches, max_samples=12)
    latest_ts = max(
        (_num(match.get("beginTs")) for match in (sampled_matches or matches or [])),
        default=0,
    )
    target_day = (
        datetime.datetime.fromtimestamp(latest_ts / 1000).date()
        if latest_ts
        else datetime.datetime.now().date()
    )
    snapshot = _get_rank_distribution_snapshot(target_day)
    if int(snapshot.get("total_samples") or 0) <= 0:
        fallback_snapshot = await _build_rank_distribution_snapshot_from_ranking_dist(target_day)
        if fallback_snapshot:
            snapshot = fallback_snapshot
    bucket_counts = snapshot.get("bucket_counts") or {}
    peak_count = max([int(bucket_counts.get(str(bucket), 0)) for bucket in _all_rank_bucket_keys()] or [0])
    non_zero_debug = [
        (int(bucket), int(bucket_counts.get(str(bucket), 0)))
        for bucket in _all_rank_bucket_keys()
        if int(bucket_counts.get(str(bucket), 0)) > 0
    ]
    logging.getLogger("overstats").debug(
        "Quick distribution %s",
        {
            "snapshot_date": snapshot.get("date"),
            "total_samples": int(snapshot.get("total_samples") or 0),
            "peak_count": peak_count,
            "non_zero_bucket_count": len(non_zero_debug),
            "top_buckets": non_zero_debug[:8],
            "source_match_count": len(sampled_matches),
        },
    )
    if not sampled_matches:
        return {
            "snapshot_date": snapshot.get("date"),
            "bucket_counts": bucket_counts,
            "peak_bucket": snapshot.get("peak_bucket"),
            "peak_count": peak_count,
            "total_samples": int(snapshot.get("total_samples") or 0),
            "sampled_matches": [],
            "sampled_count": 0,
            "source_match_count": 0,
        }

    results = await asyncio.gather(
        *(match_rating_recent(match.get("matchId"), customer_token, OW_CONFIG) for match in sampled_matches),
        return_exceptions=True,
    )

    sample_points = []
    for match, result in zip(sampled_matches, results):
        if isinstance(result, Exception) or not isinstance(result, tuple) or len(result) < 4:
            continue
        avg_score = _num(result[3])
        if avg_score <= 0:
            continue
        bucket = _score_bucket_key(avg_score)
        if bucket is None:
            continue
        sample_points.append(
            {
                "match_id": match.get("matchId"),
                "bucket": bucket,
                "avg_score": avg_score,
                "rank_label": _quick_dist_rank_label(avg_score),
                "count": int(bucket_counts.get(str(bucket), 0)),
                "begin_ts": _num(match.get("beginTs")),
                "map_guid": match.get("mapGuid"),
                "result": _int(match.get("matchRet")),
            }
        )

    return {
        "snapshot_date": snapshot.get("date"),
        "bucket_counts": bucket_counts,
        "peak_bucket": snapshot.get("peak_bucket"),
        "peak_count": peak_count,
        "total_samples": int(snapshot.get("total_samples") or 0),
        "sampled_matches": sample_points,
        "sampled_count": len(sample_points),
        "source_match_count": len(sampled_matches),
    }


def _load_font(size, bold=False):
    cache_key = (int(size), bool(bold))
    cached = _SUMMARY_FONT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    adjusted_size = int(size)
    if adjusted_size <= 11:
        adjusted_size += 1
    elif adjusted_size <= 14:
        adjusted_size += 2
    elif adjusted_size <= 18:
        adjusted_size += 1
    size = adjusted_size
    font = load_font(
        size,
        name="simhei.ttf",
        fallback="en.ttf",
        prefer_cjk=True,
        bold=bold,
    )
    if bold and os.path.basename(getattr(font, "path", "")).lower() == "simhei.ttf":
        font.emulate_bold = True
    _SUMMARY_FONT_CACHE[cache_key] = font
    return font


@lru_cache(maxsize=16)
def _load_battletag_font(size):
    font = load_font(size, name="simhei.ttf", fallback="en.ttf", prefer_cjk=True, bold=True)
    font.latin_display_font = load_font(size, name="bignoodletoooblique.ttf", fallback="BigNoodleToo.ttf")
    return font


def _text_size(draw, text, font):
    box = draw.textbbox((0, 0), str(text), font=font)
    return box[2] - box[0], box[3] - box[1]


def _text_box(draw, text, font):
    return draw.textbbox((0, 0), str(text or ""), font=font)


def _normalize_group_title_color(raw_color):
    color_text = str(raw_color or "").strip()
    match = GROUP_TITLE_COLOR_RE.fullmatch(color_text)
    if not match:
        return None
    return f"#{match.group(1).upper()}"


def _pick_contrast_text_color(bg_hex):
    normalized = _normalize_group_title_color(bg_hex) or "#4B5563"
    red = int(normalized[1:3], 16)
    green = int(normalized[3:5], 16)
    blue = int(normalized[5:7], 16)
    luminance = 0.299 * red + 0.587 * green + 0.114 * blue
    return (24, 28, 38) if luminance >= 186 else (255, 255, 255)


def _get_group_titles_safe(bnet_id):
    cache_key = str(bnet_id or "").strip()
    if not cache_key or cache_key.lower() == "none":
        return []
    try:
        return _GROUP_TITLE_DB.get_group_titles(cache_key) or []
    except Exception:
        return []


def _truncate_to_width(draw, text, font, max_width, suffix="..."):
    content = str(text or "")
    if max_width <= 0:
        return ""
    if _text_size(draw, content, font)[0] <= max_width:
        return content
    suffix_width = _text_size(draw, suffix, font)[0]
    if suffix_width >= max_width:
        return content[:1]
    truncated = ""
    for char in content:
        candidate = truncated + char
        if _text_size(draw, candidate, font)[0] + suffix_width > max_width:
            break
        truncated = candidate
    return (truncated or content[:1]) + suffix


def _fit_group_title_font(draw, text, max_text_width, max_font_size, min_font_size):
    for size in range(max_font_size, min_font_size - 1, -1):
        font = _load_font(size, bold=True)
        if _text_size(draw, text, font)[0] <= max_text_width:
            return font
    return _load_font(min_font_size, bold=True)


def _fit_text_font(draw, text, max_text_width, max_font_size, min_font_size, bold=False):
    for size in range(max_font_size, min_font_size - 1, -1):
        font = _load_font(size, bold=bold)
        if _text_size(draw, text, font)[0] <= max_text_width:
            return font
    return _load_font(min_font_size, bold=bold)


def _draw_group_title_badges(
    draw,
    title_list,
    start_x,
    center_y,
    max_x,
    badge_height=24,
    badge_gap=8,
    max_badge_width=118,
    min_badge_width=44,
    padding_x=10,
    max_font_size=14,
    min_font_size=10,
    allow_wrap=False,
    wrap_start_x=None,
    row_gap=6,
):
    curr_x = int(start_x)
    row_start_x = int(wrap_start_x if wrap_start_x is not None else start_x)
    row_top = int(center_y - badge_height / 2)
    drawn = 0
    max_bottom = row_top + badge_height
    for title_item in (title_list or [])[:MAX_GROUP_TITLES_PER_PLAYER]:
        badge_text = str((title_item or {}).get("title") or "").strip()
        if not badge_text:
            continue

        if allow_wrap and curr_x > row_start_x and curr_x + min_badge_width > int(max_x):
            curr_x = row_start_x
            row_top += badge_height + row_gap

        available_width = min(max_badge_width, int(max_x) - curr_x)
        if available_width < min_badge_width:
            if allow_wrap and curr_x != row_start_x:
                curr_x = row_start_x
                row_top += badge_height + row_gap
                available_width = min(max_badge_width, int(max_x) - curr_x)
            if available_width < min_badge_width:
                break

        badge_color = _normalize_group_title_color((title_item or {}).get("color")) or "#4B5563"
        font = _fit_group_title_font(
            draw,
            badge_text,
            max(8, available_width - padding_x * 2),
            max_font_size,
            min_font_size,
        )
        display_text = _truncate_to_width(draw, badge_text, font, max(8, available_width - padding_x * 2))
        text_width = _text_size(draw, display_text, font)[0]
        badge_width = min(available_width, max(min_badge_width, int(text_width + padding_x * 2)))
        top = row_top
        box = (curr_x, top, curr_x + badge_width, top + badge_height)

        draw.rounded_rectangle(box, radius=min(8, badge_height // 2), fill=badge_color)
        text_box = _text_box(draw, display_text, font)
        text_height = text_box[3] - text_box[1]
        text_x = curr_x + (badge_width - text_width) / 2
        text_y = top + (badge_height - text_height) / 2 - text_box[1]
        draw.text((text_x, text_y), display_text, font=font, fill=_pick_contrast_text_color(badge_color))

        curr_x += badge_width + badge_gap
        drawn += 1
        max_bottom = max(max_bottom, top + badge_height)
    return curr_x, drawn, max_bottom


def _christmas_card_header(draw, x, y, right, title):
    # Keep the 62px header and leave room for timeline and season legends.
    draw.rounded_rectangle((x+1, y+1, right-1, y+53), radius=RADIUS_CARD-1, fill=C.CHRISTMAS_BAND)
    draw.rectangle((x+1, y+23, right-1, y+53), fill=C.CHRISTMAS_BAND)
    draw.line((x+1, y+54, right-1, y+54), fill=C.CHRISTMAS_GOLD, width=2)
    cx, cy = x + 29, y + 31
    for side in (-1, 1):
        leaf = [(0, 2), (1, -7), (6, -6), (9, -12), (16, -12),
                (13, -5), (15, -2), (9, 0), (8, 4)]
        draw.polygon([(cx+side*dx, cy+dy) for dx, dy in leaf], fill=(28, 142, 87))
        draw.line((cx, cy+2, cx+side*12, cy-8), fill=(146, 211, 128), width=1)
    for dx, dy in ((-5, 3), (5, 3), (0, 9)):
        bx, by = cx+dx, cy+dy
        draw.ellipse((bx-5, by-5, bx+5, by+5), fill=(220, 36, 60), outline=(255, 178, 139))
        draw.ellipse((bx-2, by-3, bx, by-1), fill=(255, 240, 211))
    draw.text((x+53, y+15), title, font=_load_font(24, bold=True), fill=C.CHRISTMAS_TITLE)


def _card(draw, box, title):
    x1, y1, x2, y2 = box
    draw.rounded_rectangle(box, radius=RADIUS_CARD, fill=C.SURFACE, outline=C.STROKE, width=1)
    if hasattr(C, "CHRISTMAS_BAND"):
        _christmas_card_header(draw, x1, y1, x2, title)
        return
    draw.polygon([(x1 + 25, y1 + 21), (x1 + 31, y1 + 21), (x1 + 27, y1 + 41), (x1 + 21, y1 + 41)], fill=C.ACCENT)
    draw.text((x1 + 40, y1 + 17), title, font=_load_font(24, bold=True), fill=C.INK)


def _draw_metric(draw, x, y, label, value, color=None):
    draw.text((x, y), str(value), font=_load_font(40, bold=True), fill=color or C.ACCENT)
    draw_stat_icon(draw, x, y+60, 17, label)
    draw.text((x+23, y + 50), label, font=_load_font(17), fill=C.MUTED)


def _draw_small_metric(draw, x, y, label, value, color=None):
    draw.text((x, y), str(value), font=_load_font(25, bold=True), fill=color or C.INK)
    draw_stat_icon(draw, x, y+39, 15, label)
    draw.text((x+20, y + 30), label, font=_load_font(15), fill=C.MUTED)


def _draw_winrate_ring(draw, cx, cy, radius, ratio, color, label, *, caption="胜率"):
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    draw.arc(box, 0, 360, fill=with_alpha(color, 46), width=9)
    if ratio >= 1:
        draw.arc(box, 0, 360, fill=color, width=9)
    elif ratio > 0:
        draw.arc(box, -90, -90 + 360 * ratio, fill=color, width=9)
    value_font = _fit_text_font(draw, label, radius * 2 - 30, 26, 16, bold=True)
    draw.text((cx, cy - 2), label, font=value_font, fill=C.INK, anchor="mm")
    draw.text((cx, cy + 24), caption, font=_load_font(13), fill=C.MUTED, anchor="mm")


def _summary_draw(canvas, mode="RGBA"):
    return SmoothDraw(
        canvas,
        mode,
        numeric_font_path=RESOURCE_DIR / "GrotaRoundedExtraBold.otf",
        latin_font_path=RESOURCE_DIR / "en2.ttf",
    )


def _endorser_ids(player):
    endorsers = player.get("endorserBnetIds")
    if not isinstance(endorsers, list):
        return set()
    return {str(value).strip() for value in endorsers if value is not None and str(value).strip()}


def _overall_metrics(stats, matches, detail_pairs, target, *, per_match=None):
    definitions = [
        ("击杀", "kill"), ("助攻", "assist"), ("死亡", "death"), ("伤害", "heroDamage"),
        ("治疗", "cure"), ("阻挡", "resistDamage"), ("受到治疗", "healingTaken"), ("受到伤害", "damageTaken"),
        ("夺点时间", "targetCompetingTime"), ("被赞", "received"), ("点赞", "given"), ("游玩时间", "gameTimeSec"),
    ]
    details = {str(m.get("matchId") or m.get("beginTs")):d for m,d in detail_pairs}
    samples=[]
    seen=set()
    for match in matches:
        key=str(match.get("matchId") or match.get("beginTs"))
        if key in seen: continue
        seen.add(key)
        root=_detail_root(details.get(key))
        _,me,_=_find_me(root,target)
        merged=dict(match)
        if me:
            merged.update({k:v for k,v in me.items() if v is not None})
            my_id = str(me.get("bnetId") or target.get("bnet_id") or "").strip()
            # Dashen omits the list for players who received zero endorsements.
            if isinstance(me.get("endorserBnetIds"), list) or _baseline_number(merged.get("received")) is None:
                merged["received"] = len(_endorser_ids(me) - {my_id})
            teammates, opponents = root.get("teammateList"), root.get("enemyList")
            if my_id and teammates and opponents:
                recipients = {
                    str(player["bnetId"]).strip() for player in [*teammates, *opponents]
                    if player.get("bnetId") and str(player["bnetId"]).strip() != my_id
                    and my_id in _endorser_ids(player)
                }
                if recipients or _baseline_number(merged.get("given")) is None:
                    merged["given"] = len(recipients)
        if root.get("gameTimeSec") is not None:
            merged["gameTimeSec"]=root["gameTimeSec"]
        samples.append(merged)
        if per_match is not None and match.get("matchId"):
            # The preview uses the same merged values and missing-data rules as the card.
            per_match[key] = {label: _baseline_number(merged.get(field)) for label, field in definitions}
    rows=[]
    for label,key in definitions:
        values=[n for sample in samples if (n:=_baseline_number(sample.get(key))) is not None]
        total=sum(values) if values else None
        average=total/len(values) if values else None
        rows.append({"label":label,"total":total,"average":average,"count":len(values),"time":key in {"targetCompetingTime","gameTimeSec"}})
    return rows


def _period_role_time(detail_pairs, target):
    totals={"Tank":0.0,"Damage":0.0,"Support":0.0}
    seen=set()
    for match,detail in detail_pairs:
        key=str(match.get("matchId") or match.get("beginTs") or "")
        if key in seen: continue
        seen.add(key)
        me=_resolve_me_player_detail(detail,target) or {}
        heroes=me.get("heroList") or []
        game_time=_num(_detail_root(detail).get("gameTimeSec"))
        portions=[]
        for hero in heroes:
            hero_id=hero.get("heroGuid") or hero.get("heroId")
            role=_role_label(_canonical_hero_guid(hero_id))
            stat_map=hero.get("statMap") or {}
            seconds=_baseline_number(hero.get("userTimeSec"))
            if seconds is None or seconds<=0:
                seconds=_baseline_number(_get_stat_value(stat_map,GAME_TIME_GUID,None))
            if (seconds is None or seconds<=0) and len(heroes)==1:
                seconds=game_time
            if seconds and seconds>0:
                portions.append((role,seconds))
        duration=sum(seconds for _,seconds in portions)
        scale=min(1.0,game_time/duration) if game_time>0 and duration>0 else 1.0
        for role,seconds in portions:
            if role in totals:
                totals[role]+=seconds*scale
    return totals


def _draw_role_time_share(canvas,draw,totals,x=820,y=181,w=500):
    roles=[("Tank","重装",C.ROLE_COLORS["Tank"],"tank.png"),
           ("Damage","输出",C.ROLE_COLORS["Damage"],"dps.png"),
           ("Support","支援",C.ROLE_COLORS["Support"],"healer.png")]
    total=sum(totals.values())
    draw.text((x,y),"职责游玩时间",font=_load_font(15),fill=C.MUTED)
    bar_h=14
    bar_y=y+32
    if total<=0:
        draw.rounded_rectangle((x,bar_y,x+w,bar_y+bar_h),radius=bar_h/2,fill=with_alpha(C.INK,24))
        draw.text((x+w,y+1),"暂无英雄时长",font=_load_font(13),fill=C.FAINT,anchor="ra")
        return
    # Legend stays legible even when one role has only a very narrow segment.
    cursor=x+w
    for role,label,color,asset in reversed(roles):
        share=f"{label} {totals[role]/total:.0%}"
        font=_load_font(14)
        cursor-=_text_size(draw,share,font)[0]
        draw.text((cursor,y+2),share,font=font,fill=color)
        cursor-=24
        _paste_summary_asset(canvas,asset,(int(cursor),y,20,20))
        cursor-=16
    bar=Image.new("RGBA",(int(w),bar_h),(*C.INK[:3],24))
    bar_draw=ImageDraw.Draw(bar)
    active=[(totals[role],color) for role,_,color,_ in roles if totals[role]>0]
    edges=[(0.0,0.0,0.0)]
    cumulative=0.0
    for (left_value,_),(right_value,_) in zip(active,active[1:]):
        cumulative+=left_value
        boundary=cumulative*w/total
        slant=min(4.0,min(left_value,right_value)*w/total*.25)
        half_gap=min(2.0,min(left_value,right_value)*w/total*.15)
        edges.append((boundary,slant,half_gap))
    edges.append((float(w),0.0,0.0))
    for idx,(_,color) in enumerate(active):
        left,ls,lg=edges[idx]
        right,rs,rg=edges[idx+1]
        bar_draw.polygon([(left+ls+lg,0),(right+rs-rg,0),
                          (right-rs-rg,bar_h-1),(left-ls+lg,bar_h-1)],fill=(*color,255))
    canvas.paste(bar,(int(x),bar_y),_rounded_mask(bar.size,bar_h//2))


def _draw_overall_metrics(draw, rows, x, y, cell_w=150, row_h=86):
    for idx,row in enumerate(rows):
        xx,yy=x+(idx%4)*cell_w,y+(idx//4)*row_h
        if row["total"] is None:
            total,average="—","—"
        elif row["time"]:
            total=_fmt_time(row["total"])
            seconds=int(round(row["average"]))
            average=f"{seconds//60}m {seconds%60:02d}s"
        else:
            total=_fmt_int(row["total"])
            precision = 2 if row["label"] in ("被赞", "点赞") else 1
            average=f'{row["average"]:,.{precision}f}'
        draw_stat_icon(draw, xx, yy+8, 16, row["label"])
        draw.text((xx+21,yy),row["label"],font=_load_font(14),fill=C.MUTED)
        font=_fit_text_font(draw,total,cell_w-14,26,17,bold=True)
        draw.text((xx,yy+22),total,font=font,fill=C.INK)
        small=f"场均 {average}"
        small_font=_fit_text_font(draw,small,cell_w-14,12,9)
        draw.text((xx,yy+55),small,font=small_font,fill=C.FAINT)
        if idx%4==0 and idx:
            draw.line((x,yy-10,x+cell_w*4-14,yy-10),fill=C.HAIRLINE,width=1)


def _draw_activity_chart(draw, data, x, y, w, h, *, caption=None):
    palette=C.ACTIVITY_PALETTE
    weekly=data["weekly"]
    draw.text((x,y),"24小时游戏时间",font=_load_font(17,bold=True),fill=C.INK)
    caption=caption or ("7日累计 · 分层" if weekly else "本次对局")
    draw.text((x+w,y+3),caption,font=_load_font(12),fill=C.MUTED,anchor="ra")
    if weekly:
        for idx,(day,_) in enumerate(data["series"]):
            xx=x+idx*(w/7)
            draw.line((xx,y+42,xx+11,y+42),fill=palette[idx],width=3)
            draw.text((xx+16,y+32),f"{day:%m/%d}",font=_load_font(11),fill=palette[idx])
    chart_top=y+(78 if weekly else 57)
    chart_bottom=y+h-36
    chart_left,chart_right=x+36,x+w-12
    series=data["series"]
    layers, totals = stacked_activity(series)
    maximum=max(totals, default=0) if weekly else max((max(values) for _,values in series),default=0)
    upper=max(30,ceil(maximum/15)*15)
    for tick in (0,upper/2,upper):
        yy=chart_bottom-(chart_bottom-chart_top)*tick/upper
        draw.line((chart_left,yy,chart_right,yy),fill=C.GRID_MAJOR,width=1)
        draw.text((x,yy-8),f"{tick:g}",font=_load_font(10),fill=C.AXIS_TEXT)
    draw.text((x,chart_top-22),"累计分钟 / 小时" if weekly else "分钟 / 小时",font=_load_font(10),fill=C.AXIS_TEXT)
    for hour in range(0,25,4):
        xx=chart_left+(chart_right-chart_left)*hour/24
        draw.line((xx,chart_top,xx,chart_bottom),fill=C.GRID_MINOR,width=1)
        label=f"{hour:02d}"
        tw=_text_size(draw,label,_load_font(11))[0]
        draw.text((xx-tw/2,chart_bottom+9),label,font=_load_font(11),fill=C.AXIS_LABEL)
    if not data["valid"]:
        draw.text((chart_left+80,chart_top+30),"暂无有效对局时长",font=_load_font(16),fill=C.AXIS_EMPTY)
        return
    def curve(values):
        points=[(chart_left,chart_bottom-(chart_bottom-chart_top)*values[0]/upper)]
        points.extend((chart_left+(chart_right-chart_left)*(hour+.5)/24,chart_bottom-(chart_bottom-chart_top)*value/upper) for hour,value in enumerate(values))
        points.append((chart_right,chart_bottom-(chart_bottom-chart_top)*values[-1]/upper))
        smooth=[]
        for p1,p2 in zip(points,points[1:]):
            for step in range(8):
                t=step/8; eased=t*t*(3-2*t)
                smooth.append((p1[0]+(p2[0]-p1[0])*t,p1[1]+(p2[1]-p1[1])*eased))
        smooth.append(points[-1])
        return smooth

    if weekly:
        boundaries=[]
        for index,(_,lower,upper_values) in enumerate(layers):
            if not any(high>low for low,high in zip(lower,upper_values)):
                continue
            lower_curve,upper_curve=curve(lower),curve(upper_values)
            color=palette[index % len(palette)]
            fill=tuple(int(channel*.55+background*.45) for channel,background in zip(color,C.CHART_BASE))
            draw.polygon([*lower_curve,*reversed(upper_curve)],fill=fill)
            boundaries.append((upper_curve,color))
        for boundary,color in boundaries:
            draw.line(boundary,fill=color,width=2,joint="curve")
        if any(totals):
            draw.line(curve(totals),fill=C.CHART_TOTAL,width=2,joint="curve")
    else:
        values=series[0][1]
        smooth=curve(values)
        draw.polygon([(chart_left,chart_bottom),*smooth,(chart_right,chart_bottom)],fill=C.CHART_AREA)
        if any(values):
            draw.line(smooth,fill=palette[0],width=3,joint="curve")
            for hour,value in enumerate(values):
                if value>0:
                    xx=chart_left+(chart_right-chart_left)*(hour+.5)/24
                    yy=chart_bottom-(chart_bottom-chart_top)*value/upper
                    draw.ellipse((xx-2,yy-2,xx+2,yy+2),fill=palette[0])
    if data["valid"]<data["total"]:
        draw.text((x+w,y+h-10),f'时长完整 {data["valid"]}/{data["total"]} 场',font=_load_font(10),fill=C.FAINT,anchor="ra")


def _draw_bar(draw, x, y, w, h, ratio, fill, bg=None):
    ratio = max(0.0, min(float(ratio or 0), 1.0))
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h / 2, fill=bg or with_alpha(C.INK, 24))
    if ratio > 0:
        draw.rounded_rectangle((x, y, x + max(h, int(w * ratio)), y + h), radius=h / 2, fill=fill)


def _smooth_polyline(points, steps=14):
    if len(points) <= 2:
        return points
    smoothed = []
    for idx in range(len(points) - 1):
        p0 = points[idx - 1] if idx > 0 else points[idx]
        p1 = points[idx]
        p2 = points[idx + 1]
        p3 = points[idx + 2] if idx + 2 < len(points) else points[idx + 1]
        for step in range(steps):
            t = step / float(steps)
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            smoothed.append((x, y))
    smoothed.append(points[-1])
    return smoothed


def _draw_quick_strength_distribution(draw, box, dist_data):
    x1, y1, x2, y2 = box
    inner_x1 = x1 + 28
    inner_x2 = x2 - 28
    axis_y = y2 - 44
    label_y = y2 - 24

    if not dist_data:
        draw.text((inner_x1, y1 + 48), "暂无可用的快速强度分布数据", font=_load_font(18), fill=(145, 155, 170))
        return

    sampled_matches = sorted(
        dist_data.get("sampled_matches") or [],
        key=lambda item: item.get("begin_ts") or 0,
    )
    grouped_samples = OrderedDict()
    for sample in sampled_matches:
        bucket = _score_bucket_key(sample.get("bucket") or sample.get("avg_score"))
        if bucket is None:
            continue
        group = grouped_samples.setdefault(
            bucket,
            {
                "bucket": bucket,
                "rank_label": str(sample.get("rank_label") or _quick_dist_rank_label(bucket)),
                "sample_count": 0,
                "wins": 0,
                "losses": 0,
            },
        )
        group["sample_count"] += 1
        result = _int(sample.get("result"))
        if result == 1:
            group["wins"] += 1
        elif result == -1:
            group["losses"] += 1

    if not grouped_samples:
        draw.text((inner_x1, y1 + 48), "暂无可用的快速对局强度样本", font=_load_font(18), fill=(145, 155, 170))
        return

    bucket_keys = _all_rank_bucket_keys()
    visible_buckets = sorted(grouped_samples.keys())
    first_idx = max(0, bucket_keys.index(min(visible_buckets)) - 1)
    last_idx = min(len(bucket_keys) - 1, bucket_keys.index(max(visible_buckets)) + 1)
    visible_bucket_keys = bucket_keys[first_idx : last_idx + 1]
    bucket_x_map = {}
    if len(visible_bucket_keys) == 1:
        bucket_x_map[visible_bucket_keys[0]] = (inner_x1 + inner_x2) / 2
    else:
        step_x = (inner_x2 - inner_x1) / max(len(visible_bucket_keys) - 1, 1)
        for idx, bucket in enumerate(visible_bucket_keys):
            bucket_x_map[bucket] = inner_x1 + idx * step_x

    sample_total = sum(int(group.get("sample_count") or 0) for group in grouped_samples.values())
    summary_text = f"抽样 {sample_total} 场 / 覆盖 {len(grouped_samples)} 个强度段位"
    summary_w = _text_size(draw, summary_text, _load_font(12))[0]
    draw.text((inner_x2 - summary_w, y1 + 4), summary_text, font=_load_font(12), fill=(158, 170, 188))

    draw.line((inner_x1, axis_y, inner_x2, axis_y), fill=(72, 94, 122, 140), width=2)

    for lower, upper, label in QUICK_DIST_RANK_SPANS:
        rank_buckets = [bucket for bucket in visible_bucket_keys if lower <= bucket < upper]
        if not rank_buckets:
            continue
        center_bucket = rank_buckets[len(rank_buckets) // 2]
        text = _truncate_to_width(draw, label, _load_font(12), 48)
        text_w = _text_size(draw, text, _load_font(12))[0]
        draw.text((bucket_x_map[center_bucket] - text_w / 2, label_y), text, font=_load_font(12), fill=(158, 170, 188))

    chip_rows = [y1 + 26, y1 + 58]
    for idx, group in enumerate(sorted(grouped_samples.values(), key=lambda item: item.get("bucket") or 0)):
        bucket = int(group["bucket"])
        center_x = bucket_x_map.get(bucket)
        if center_x is None:
            continue

        row_y = chip_rows[idx % len(chip_rows)]
        sample_count = max(1, int(group.get("sample_count") or 0))
        wins = int(group.get("wins") or 0)
        losses = int(group.get("losses") or 0)
        if wins and not losses:
            fill = (100, 206, 255, 232)
            outline = (160, 228, 255, 250)
        elif losses and not wins:
            fill = (63, 106, 148, 228)
            outline = (118, 162, 204, 245)
        else:
            fill = (86, 152, 201, 230)
            outline = (150, 207, 236, 248)

        label_text = str(group.get("rank_label") or _quick_dist_rank_label(bucket))
        if sample_count > 1:
            label_text = f"{label_text} x{sample_count}"
        label_text = _truncate_to_width(draw, label_text, _load_font(14, bold=True), 96)
        text_w, _ = _text_size(draw, label_text, _load_font(14, bold=True))
        chip_w = max(54, min(104, int(text_w + 24)))
        chip_h = 24
        chip_x1 = int(center_x - chip_w / 2)
        chip_x1 = max(inner_x1, min(chip_x1, inner_x2 - chip_w))
        chip_y1 = int(row_y)
        chip_x2 = chip_x1 + chip_w
        chip_y2 = chip_y1 + chip_h

        draw.line((int(center_x), chip_y2 + 4, int(center_x), axis_y - 8), fill=(86, 126, 164, 130), width=2)
        draw.ellipse((int(center_x - 4), axis_y - 4, int(center_x + 4), axis_y + 4), fill=outline)
        draw.rounded_rectangle((chip_x1, chip_y1, chip_x2, chip_y2), radius=12, fill=fill, outline=outline, width=1)

        text_box = _text_box(draw, label_text, _load_font(14, bold=True))
        text_h = text_box[3] - text_box[1]
        text_x = chip_x1 + (chip_w - text_w) / 2
        text_y = chip_y1 + (chip_h - text_h) / 2 - text_box[1]
        draw.text((text_x, text_y), label_text, font=_load_font(14, bold=True), fill=(245, 249, 255))



def _winrate_color(wins, total):
    return C.WIN if wins / max(total, 1) >= 0.5 else C.LOSS


def _carry_color(ratio):
    if round(ratio, 1) > 100:
        return C.ACCENT
    if round(ratio, 1) < 100:
        return C.MUTED
    return C.INK


def _friend_recommendation(strangers):
    def compatibility(item):
        name, data = item
        games = data["games"]
        # Two neutral games temper one-off results. Mutual endorsements get a bonus.
        results = (data["wins"] - data.get("losses", 0)) / (games + 2)
        endorsements = data.get("pair_endorsements", 0) + data.get("mutual_games", 0)
        return (results + endorsements / (games + 1), games, _carry_ratio(data) or 0, name)

    candidates = (
        (name, data) for name, data in strangers.items()
        if data.get("games") and data.get("bnet_id") not in (None, "", "0")
        and not data.get("ambiguous_id") and name and name != "Unknown"
    )
    return max(candidates, key=compatibility, default=None)


def _period_contact_rows(stats):
    # The carry totals already span all aliases and party changes. Merge the
    # corresponding table counts once, leaving per-name award statistics intact.
    contacts = {}
    for kind, bucket in (("好友", "friends"), ("路人", "stranger_details")):
        for name, data in stats[bucket].items():
            uid = data.get("bnet_id")
            key = uid if uid and uid != "0" and not data.get("ambiguous_id") else (kind, name)
            if key not in contacts:
                contacts[key] = (kind, name, dict(data))
                continue
            merged = contacts[key][2]
            for field in ("games", "wins", "losses", "rated_games", "bot_games", "pair_endorsements", "mutual_games"):
                merged[field] = merged.get(field, 0) + data.get(field, 0)
            merged["hero_usage"] = Counter(merged.get("hero_usage", {})) + Counter(data.get("hero_usage", {}))
            if "preview_matches" in data:
                merged["preview_matches"] = [*merged.get("preview_matches", ()), *data["preview_matches"]]
            if not merged.get("risk_status"):
                merged["risk_status"] = data.get("risk_status")

    rows = [row for row in contacts.values() if row[0] == "好友"]
    strangers = {name: data for kind, name, data in contacts.values() if kind == "路人"}
    recommendation = _friend_recommendation(strangers) if not rows else None
    for name, data in strangers.items():
        if recommendation and name == recommendation[0]:
            continue
        if data.get("games", 0) > 1:
            rows.append(("路人", name, data))
    rows.sort(key=lambda item: (item[2].get("games", 0), item[2].get("wins", 0) / max(1, item[2].get("games", 0))), reverse=True)
    if recommendation:
        rows.insert(0, ("好友推荐", *recommendation))
    return rows


def _teammate_fun_awards(stats):
    return select_teammate_awards(stats)


def _teammate_spotlight_height(stats):
    if stats.get("top3_strongest") or stats.get("top3_worst"):
        strong_count = len(stats.get("top3_strongest") or [])
        worst_entries = stats.get("top3_worst") or []
        worst_count = 1 if (worst_entries and all(_num(entry.get("kda")) > 1.0 for entry in worst_entries)) else len(worst_entries)
        return 44 + max(1, strong_count, worst_count) * 48 + 6
    return 0


def _party_summary_height(stats):
    return 66 if stats.get("party") else 0


def _teammate_awards_height(stats):
    award_count = len(_teammate_fun_awards(stats))
    if not award_count:
        return 0
    award_rows = (award_count + 1) // 2
    return 36 + award_rows * 72


def _hero_ring_color(role_label):
    return C.ROLE_COLORS.get(role_label, (180, 190, 205))


def _draw_top_rows(draw, rows, x, y, w, row_h, label_func, value_func, ratio_func, fill):
    if not rows:
        draw.text((x, y), "No data", font=_load_font(18), fill=(145, 155, 170))
        return
    for idx, row in enumerate(rows):
        yy = y + idx * row_h
        draw.text((x, yy), label_func(row), font=_load_font(18), fill=(232, 238, 247))
        value = value_func(row)
        vw = _text_size(draw, value, _load_font(17))[0]
        draw.text((x + w - vw, yy + 1), value, font=_load_font(17), fill=(190, 204, 222))
        _draw_bar(draw, x, yy + 27, w, 10, ratio_func(row), fill)


def _make_background(size):
    w, h = size
    bg = build_random_map_background(
        size,
        blur_radius=24,
        overlay=(5, 8, 14, 158),
        brightness=0.78,
        color=0.88,
    )
    if bg is not None:
        return bg
    bg = Image.new("RGBA", size, (9, 13, 19, 255))
    bg_path = os.path.join(MODULE_DIR, "bg.png")
    if os.path.exists(bg_path):
        try:
            raw = Image.open(bg_path).convert("RGBA")
            bg = _make_blurred_summary_background(raw, size, blur_radius=24)
        except Exception:
            pass
    return bg


def _make_blurred_summary_background(source_image, size, blur_radius=50, overlay=(5, 8, 14, 158)):
    bg = _cover_fit(source_image.convert("RGBA"), size)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    bg = Image.alpha_composite(bg, Image.new("RGBA", size, overlay))
    return bg


async def _make_period_background(size, matches):
    background = build_random_map_background(
        size,
        blur_radius=50,
        overlay=C.PAGE_OVERLAY,
        brightness=C.PAGE_BRIGHTNESS,
        color=C.PAGE_COLOR,
    )
    if background is not None:
        # Long pages must not lose contrast where the source artwork turns bright.
        return Image.alpha_composite(background, vertical_scrim(size, 0, C.PAGE_FADE))
    return _make_background(size)


@lru_cache(maxsize=len(MERCY_STICKERS) + len(MERCY_FRONT_STICKERS))
def _mercy_sticker(name):
    try:
        with Image.open(RESOURCE_DIR / "summary_mercy" / f"{name}.png") as source:
            sticker = source.convert("RGBA")
    except OSError:
        return None
    bounds = sticker.getbbox()
    return sticker.crop(bounds) if bounds else None


def _stamp_mercy_sticker(canvas, name, center, size, angle, opacity, *, fit=None):
    source = _mercy_sticker(name)
    if source is None:
        return
    sticker = source.copy()
    sticker.thumbnail((size, size), Image.Resampling.LANCZOS)
    sticker = sticker.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    if fit:
        sticker.thumbnail(fit, Image.Resampling.LANCZOS)
    sticker.putalpha(sticker.getchannel("A").point(lambda level: level * opacity // 255))
    x, y = center
    canvas.alpha_composite(sticker, (x - sticker.width // 2, y - sticker.height // 2))


def _make_christmas_background(size):
    from random import Random

    canvas = horizontal_gradient(size, *C.CHRISTMAS_BG)
    draw = ImageDraw.Draw(canvas, "RGBA")
    width, height = size
    rng = Random(1225)
    for _ in range(width * height // 1500):
        x, y = rng.randrange(width), rng.randrange(height)
        r = rng.choice((1, 1, 2, 3))
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(255, 255, 247, rng.randrange(65, 210)))

    # Keep the string of lights within the 32px top margin.
    colors = ("#ef4054", "#ffd36a", "#42c493", "#fff7db")
    for x in range(0, width, 200):
        draw.arc((x, -14, x+200, 14), 0, 180, fill="#19463c", width=2)
        for i, offset in enumerate((25, 75, 125, 175)):
            cx, cy = x + offset, 9 if i in (0, 3) else 13
            draw.rectangle((cx-2, cy, cx+2, cy+4), fill="#19463c")
            draw.ellipse((cx-5, cy+4, cx+5, cy+16), fill=colors[i], outline="#fff3c4")
            draw.ellipse((cx-2, cy+6, cx, cy+8), fill="white")
    return canvas.convert("RGBA")


def _draw_christmas_tree(canvas, center):
    # Draw at double resolution in the same banner slot as the Mercy artwork.
    tree = Image.new("RGBA", (304, 328))
    draw = ImageDraw.Draw(tree)
    draw.rounded_rectangle((134, 268, 170, 318), radius=6, fill="#965334")
    for y, half, green in ((136, 144, "#10614d"), (90, 115, "#138064"), (42, 80, "#239577")):
        points = [(152, y), (152+half, y+144), (152, y+158), (152-half, y+144)]
        draw.polygon(points, fill=green, outline="#fff5d9", width=5)
        draw.arc((152-half, y+24, 152+half, y+125), 48, 132, fill="#ffd574", width=5)
        for dx, color in ((-half//2, "#ee354b"), (0, "#fff3c3"), (half//2, "#ef4054")):
            cy = y + (125 if dx == 0 else 116)
            draw.ellipse((144+dx, cy-8, 160+dx, cy+8), fill=color, outline="white", width=2)
    draw.polygon([(152, 2), (162, 25), (188, 28), (168, 46), (174, 72),
                  (152, 58), (130, 72), (136, 46), (116, 28), (142, 25)],
                 fill="#ffca43", outline="#fff8d6", width=4)
    tree = tree.resize((152, 164), Image.Resampling.LANCZOS)
    canvas.alpha_composite(tree, (center[0]-76, center[1]-82))


def _make_mercy_background(size):
    width, height = size
    background = horizontal_gradient(size, *C.MERCY_BG).convert("RGBA")
    for row, y in enumerate(range(24, height + 75, 185)):
        for column in range(7):
            x = round(width * column / 6) + ((row * 17 + column * 11) % 37 - 18)
            offset_y = (row * 23 + column * 29) % 65 - 32
            sticker = MERCY_STICKERS[(row * 5 + column * 2) % len(MERCY_STICKERS)]
            side = 104 + (row * 7 + column * 13) % 58
            opacity = 180 if column in (0, 3, 6) else 129
            _stamp_mercy_sticker(background, sticker, (x, y + offset_y), side, (row * 7 + column * 9) % 31 - 15, opacity)
    return background


def _draw_mercy_front(canvas, slots):
    rng = random.Random()
    stickers = list(MERCY_FRONT_STICKERS)
    rng.shuffle(stickers)
    for index, (left, top, right, bottom) in enumerate(slots):
        fit = (right - left, bottom - top)
        if min(fit) < 20:
            continue
        center = ((left + right) // 2, (top + bottom) // 2)
        side = round(min(max(fit), 102) * rng.uniform(.86, 1))
        _stamp_mercy_sticker(canvas, stickers[index % len(stickers)], center, side,
                             rng.randint(-12, 12), 245, fit=fit)


async def _load_summary_image(url):
    url = str(url or "").strip()
    if not url:
        return None
    cached = _get_cached_summary_image_copy(url)
    if cached is not None:
        return cached
    icon_name = url.split("/")[-1].split("?")[0]
    local_candidates = []
    if icon_name:
        local_candidates.extend(
            [
                os.path.join(MODULE_DIR, "res", icon_name),
                os.path.join(MODULE_DIR, "cache", icon_name),
            ]
        )
    try:
        image = None
        for local_path in local_candidates:
            if not os.path.exists(local_path):
                continue
            try:
                with Image.open(local_path) as raw_img:
                    image = raw_img.convert("RGBA")
                break
            except Exception:
                image = None
        if image is None:
            raw = await _limited_call(lambda: get_icon(url))
            image = Image.open(BytesIO(raw)).convert("RGBA")
            if local_candidates:
                try:
                    image.save(local_candidates[0])
                except Exception:
                    pass
    except Exception:
        return None
    _put_summary_image_cache(url, image)
    return image


def _cover_fit(image, size):
    target_w, target_h = size
    src_w, src_h = image.size
    if src_w <= 0 or src_h <= 0:
        return Image.new("RGBA", size, (24, 31, 42, 255))
    scale = max(target_w / src_w, target_h / src_h)
    resized = image.resize((max(1, int(src_w * scale)), max(1, int(src_h * scale))), Image.LANCZOS)
    left = max(0, (resized.width - target_w) // 2)
    top = max(0, (resized.height - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def _rounded_mask(size, radius=8):
    return smooth_mask(size[0], size[1], radius)


def _period_range_text(matches):
    stamps = sorted(_num(item.get("beginTs")) for item in matches if item.get("beginTs"))
    if not stamps:
        return "无时间记录"
    start = datetime.datetime.fromtimestamp(stamps[0] / 1000)
    end = datetime.datetime.fromtimestamp(stamps[-1] / 1000)
    if start.date() == end.date():
        return f"{start:%m-%d} {start:%H:%M}-{end:%H:%M}"
    return f"{start:%m-%d %H:%M} - {end:%m-%d %H:%M}"


def _result_color(ret):
    ret = _int(ret)
    if ret == 1:
        return "胜利", C.WIN
    if ret == 0:
        return "平局", C.DRAW
    return "战败", C.LOSS


def _hero_icon_url(hero_guid):
    hero = HERO_LOOKUP.get(str(hero_guid), {}) or HERO_BY_GUID.get(str(hero_guid), {})
    return hero.get("smallIconUrl") or ""


HERO_PORTRAIT_FIELDS = ("smallIconUrl", "icon", "ddHeroIcon")


def _local_hero_portrait(hero_guid):
    hero = HERO_BY_GUID.get(hero_guid, {})
    for key in HERO_PORTRAIT_FIELDS:
        url = hero.get(key)
        if not url:
            continue
        cached = _get_cached_summary_image_copy(url)
        if cached is not None:
            return cached
        digest = hashlib.sha256(url.encode()).hexdigest()
        for path in (get_cached_asset_path(url, "heroes"), RESOURCE_DIR / "cache_img" / (digest + ".png")):
            if path is None:
                continue
            try:
                with Image.open(path) as image:
                    portrait = image.convert("RGBA")
            except OSError:
                continue
            _put_summary_image_cache(url, portrait)
            return portrait
    return None


def _local_contact_portrait(usage):
    return _local_hero_portrait(max(usage, key=usage.get)) if usage else None


async def _load_season_hero_portrait(hero_guid):
    portrait = _local_hero_portrait(hero_guid)
    if portrait is not None:
        return portrait
    hero = HERO_BY_GUID[hero_guid]
    for key in HERO_PORTRAIT_FIELDS:
        if hero.get(key):
            portrait = await _load_summary_image(hero[key])
            if portrait is not None:
                return portrait
    return None


def _canonical_hero_guid(hero_ref):
    hero = HERO_LOOKUP.get(str(hero_ref), {}) or HERO_BY_GUID.get(str(hero_ref), {})
    return str(hero.get("heroGuid") or hero_ref or "")


def _hero_aliases(hero_ref):
    canonical_guid = _canonical_hero_guid(hero_ref)
    aliases = list(HERO_ALIASES_BY_GUID.get(canonical_guid, []))
    raw_key = str(hero_ref or "")
    if raw_key and raw_key not in aliases:
        aliases.insert(0, raw_key)
    if canonical_guid and canonical_guid not in aliases:
        aliases.insert(0, canonical_guid)
    return [alias for alias in aliases if alias]


def _map_icon_url(map_guid):
    return MAP_BY_GUID.get(str(map_guid), {}).get("icon") or ""


def _role_cn(hero_guid):
    return {
        "Tank": "重装",
        "Damage": "输出",
        "Support": "支援",
    }.get(_role_label(hero_guid), "未知")


def _preview_region(box, title, fields, *, matches=(), map_guid=None, match_id=None, per_match=None):
    regions = preview_regions.get()
    if regions is not None:
        x, y, right, bottom = box
        region = {"box": [x, y, right-x, bottom-y], "title": title, "fields": fields}
        # Never expose upstream match objects, account tokens or player IDs.
        rows = {str(m["matchId"]): m for m in matches if m and m.get("matchId")}
        if match_id:
            fields["对局编号"] = str(match_id)
        elif len(rows) == 1 and not map_guid and per_match is None:
            fields["对局编号"] = next(iter(rows))
        elif rows:
            region["matches"] = [
                {"id": mid, "time": _int(m.get("beginTs")), "map": _map_name(m.get("mapGuid")),
                 "hero": _hero_name(m.get("heroGuid")), "mode": mode_label(m),
                 "result": _result_color(_int(m.get("matchRet")))[0]}
                for mid, m in sorted(rows.items(), key=lambda pair: _num(pair[1].get("beginTs")), reverse=True)
            ]
        if per_match is not None:
            for row in region.get("matches", []):
                row["stats"] = per_match.get(row["id"], {})
        if map_guid:
            region["mapId"] = str(map_guid)
        regions.append(region)
        return region


def _preview_days(matches):
    days = defaultdict(list)
    if preview_regions.get() is not None:
        for match in matches or []:
            ts = _num(match.get("beginTs"))
            if ts > 0:
                days[datetime.datetime.fromtimestamp(ts / 1000).date()].append(match)
    return days


def _preview_record(box, title, matches, *, map_guid=None, per_match=None):
    if preview_regions.get() is None or not matches:
        return
    wins = sum(_int(m.get("matchRet")) == 1 for m in matches)
    draws = sum(_int(m.get("matchRet")) == 0 for m in matches)
    modes = Counter(mode_label(m) for m in matches)
    return _preview_region(box, title, {
        "战绩": f"{wins}胜 {len(matches)-wins-draws}负 {draws}平",
        "胜率": _fmt_pct(wins, len(matches)),
        **{label: f"{count} 场" for label, count in modes.items()},
    }, matches=matches, map_guid=map_guid, per_match=per_match)


def _counter_wins_by_guid(matches, guid_key):
    data = defaultdict(lambda: {"total": 0, "wins": 0})
    for match in matches:
        guid = match.get(guid_key)
        if not guid:
            continue
        key = str(guid)
        data[key]["total"] += 1
        if _int(match.get("matchRet")) == 1:
            data[key]["wins"] += 1
    return data


def _period_title_line(stats):
    total = max(stats["total"], 1)
    wr = stats["wins"] / total

    if wr >= 0.7:
        state = "手感很热"
    elif wr >= 0.5:
        state = "节奏在线"
    elif wr >= 0.35:
        state = "有点拉扯"
    else:
        state = "被赛博雨淋了一会儿"
    return f"今日状态：{state}。"


def _streak_segments(matches):
    segments = []
    current = None
    count = 0
    for match in sorted(matches or [], key=lambda item: item.get("beginTs") or 0):
        ret = _int(match.get("matchRet"))
        state = 1 if ret == 1 else (-1 if ret == -1 else 0)
        if state == 0:
            if count:
                segments.append((current, count))
                current, count = None, 0
            continue
        if current is None or state != current:
            if count:
                segments.append((current, count))
            current, count = state, 1
        else:
            count += 1
    if count:
        segments.append((current, count))
    return segments


def _build_period_story(matches, stats):
    sorted_matches = sorted(matches or [], key=lambda item: item.get("beginTs") or 0)
    total = len(sorted_matches)
    if total <= 2:
        return "今日剧本：浅尝几局，很快收工。"

    first_half = sorted_matches[: max(1, total // 2)]
    second_half = sorted_matches[max(1, total // 2):]
    first_wr = sum(1 for match in first_half if _int(match.get("matchRet")) == 1) / max(1, len(first_half))
    second_wr = sum(1 for match in second_half if _int(match.get("matchRet")) == 1) / max(1, len(second_half))
    segments = _streak_segments(sorted_matches)
    longest_win = max([count for state, count in segments if state == 1] or [0])
    longest_loss = max([count for state, count in segments if state == -1] or [0])

    if second_wr - first_wr >= 0.3 and stats["wins"] >= stats["losses"]:
        return "今日剧本：前段慢热，中段回暖，收尾顺风。"
    if first_wr - second_wr >= 0.3 and stats["losses"] > stats["wins"]:
        return "今日剧本：开局有声有色，后半段逐渐坐牢。"
    if longest_win >= 4 and longest_win > longest_loss:
        return f"今日剧本：中途打出一波 {longest_win} 连胜，节奏直接拉满。"
    if longest_loss >= 4 and longest_loss >= longest_win:
        return f"今日剧本：中段吃了 {longest_loss} 连败，今天主打硬扛。"
    if abs(second_wr - first_wr) < 0.15:
        return "今日剧本：整天都在拉扯，输赢交替起伏。"
    if stats["wins"] > stats["losses"]:
        return "今日剧本：波动不小，但总体还是赚分的一天。"
    if stats["wins"] < stats["losses"]:
        return "今日剧本：偶有高光，可惜整体还是逆风。"
    return "今日剧本：从头到尾五五开，谁也不肯让。"


def _build_streak_summary(matches):
    segments = _streak_segments(matches)
    longest_win = max([count for state, count in segments if state == 1] or [0])
    longest_loss = max([count for state, count in segments if state == -1] or [0])
    return f"连胜连败：最长连胜 {longest_win} 场，最长连败 {longest_loss} 场"


def _build_data_king(detail_pairs, resolved_target):
    best_by_rule = {}
    metric_rules = [
        ("伤害王", "heroDamage", 12000, "单场最高伤害"),
        ("治疗王", "cure", 10000, "单场最高治疗"),
        ("阻挡王", "resistDamage", 9000, "单场最高阻挡"),
        ("收割王", "finalHit", 15, "单场最后一击"),
        ("单挑王", "soloKills", 5, "单场单杀"),
        ("推车王", "targetCompetingTime", 90, "单场夺点时间"),
    ]

    for match, detail in detail_pairs:
        root = _detail_root(detail)
        if not root:
            continue
        _, me, _ = _find_me(root, resolved_target)
        if not me:
            continue
        for title, key, divisor, label in metric_rules:
            raw_value = _num(me.get(key))
            if key == "finalHit":
                raw_value = _num(me.get("finalHit") or me.get("finalBlows"))
            if raw_value <= 0:
                continue
            score = raw_value / max(divisor, 1)
            candidate = {
                "score": score,
                "match_id": match.get("matchId"),
                "title": title,
                "label": label,
                "value": raw_value,
                "map_guid": match.get("mapGuid") or root.get("mapGuid"),
                "hero_guid": me.get("heroGuid") or match.get("heroGuid"),
            }
            current_best = best_by_rule.get(title)
            if current_best is None or candidate["score"] > current_best["score"]:
                best_by_rule[title] = candidate

    result = []
    for title, _, _, label in metric_rules:
        best = best_by_rule.get(title)
        if not best:
            continue
        if label == "单场夺点时间":
            best["value_text"] = _fmt_time(best["value"])
        else:
            best["value_text"] = _fmt_int(best["value"])
        result.append(best)
    return result


def _extract_hero_stat_time(stat_map, hero=None):
    if isinstance(hero, dict):
        hero_user_time = _num(hero.get("userTimeSec"))
        if hero_user_time > 0:
            return hero_user_time
    if not isinstance(stat_map, dict):
        return 0
    for key in ("603482350067646497", 603482350067646497):
        if key in stat_map:
            return _num(stat_map.get(key))
    return 0


def _get_stat_value(stat_map, guid, default=0):
    if guid in stat_map:
        return stat_map.get(guid, default)
    try:
        return stat_map.get(int(guid), default)
    except (TypeError, ValueError):
        return default


def _get_cached_statmap_summary(lookup_key, stat_guids, rank_buckets, ratio_stat_guids, prefer_rank):
    result = _shared_get_cached_statmap_summary(
        _GROUP_TITLE_DB,
        lookup_key,
        stat_guids,
        rank_buckets,
        ratio_stat_guids,
        prefer_rank,
        cache_max=SUMMARY_STATMAP_REFERENCE_CACHE_MAX,
    )
    cache_key = (
        str(lookup_key),
        tuple(sorted(str(item) for item in (stat_guids or []))),
        tuple(sorted(str(item) for item in (rank_buckets or []))) if rank_buckets is not None else None,
        tuple(sorted(str(item) for item in (ratio_stat_guids or []))),
        bool(prefer_rank),
    )
    _SUMMARY_STATMAP_REFERENCE_CACHE[cache_key] = result
    while len(_SUMMARY_STATMAP_REFERENCE_CACHE) > SUMMARY_STATMAP_REFERENCE_CACHE_MAX:
        _SUMMARY_STATMAP_REFERENCE_CACHE.popitem(last=False)
    return result


def _build_period_stat_highlights(detail_pairs, resolved_target):
    band_priority = {"above_median": 1, "top20": 2, "top10": 3, "top5": 4, "top2": 5}
    hero_instances = []
    hero_stat_guids = defaultdict(set)
    hero_lookup_keys = defaultdict(set)

    for match, detail in detail_pairs:
        me = _resolve_me_player_detail(detail, resolved_target)
        if not me:
            continue
        rank_bucket = _normalize_hero_rank_score(get_rank_score(me.get("rankInfo") or me.get("rank_info") or {}))
        match_map_guid = match.get("mapGuid") or _detail_root(detail).get("mapGuid")
        for hero in me.get("heroList", []) or []:
            hero_id = str(hero.get("heroGuid") or hero.get("heroId") or "")
            stat_map = hero.get("statMap", {}) or {}
            if not hero_id or not stat_map:
                continue
            canonical_guid = _canonical_hero_guid(hero_id)
            lookup_keys = _hero_aliases(hero_id)
            user_time_sec = _num(hero.get("userTimeSec")) or _get_stat_value(stat_map, GAME_TIME_GUID, 0)
            if user_time_sec < 100:
                continue
            hero_instances.append((canonical_guid, lookup_keys, rank_bucket, stat_map, user_time_sec, match_map_guid, match.get("matchId")))
            hero_lookup_keys[canonical_guid].update(lookup_keys)
            for guid in stat_map.keys():
                guid = str(guid)
                stat_name = str(ATTR_TEXT_BY_GUID.get(guid) or guid)
                if guid in HERO_AVG_SKIP_VALUE_GUIDS or guid in PERIOD_HIGHLIGHT_EXCLUDED_GUIDS:
                    continue
                if stat_name in PERIOD_HIGHLIGHT_EXCLUDED_TEXTS:
                    continue
                hero_stat_guids[canonical_guid].add(guid)

    avg_reference_cache = {}
    rank_buckets_by_hero = defaultdict(set)
    for canonical_guid, _, rank_bucket, _, _, _, _ in hero_instances:
        if rank_bucket is not None:
            rank_buckets_by_hero[canonical_guid].add(rank_bucket)

    for canonical_guid, stat_guids in hero_stat_guids.items():
        stat_guids = sorted(stat_guids)
        if not stat_guids:
            continue
        ratio_stat_guids = _get_hero_avg_percent_guids(stat_guids)
        lookup_keys = list(hero_lookup_keys.get(canonical_guid) or [canonical_guid])
        for lookup_key in lookup_keys:
            refs_all = _get_cached_statmap_summary(
                lookup_key,
                stat_guids,
                None,
                ratio_stat_guids,
                False,
            ) or {}
            for (stat_guid, rank_key), stat in refs_all.items():
                avg_reference_cache[(str(lookup_key), str(stat_guid), rank_key)] = stat
            ranked_buckets = sorted(rank_buckets_by_hero.get(canonical_guid, set()))
            if not ranked_buckets:
                continue
            refs_ranked = _get_cached_statmap_summary(
                lookup_key,
                stat_guids,
                ranked_buckets,
                ratio_stat_guids,
                True,
            ) or {}
            for (stat_guid, rank_key), stat in refs_ranked.items():
                avg_reference_cache[(str(lookup_key), str(stat_guid), rank_key)] = stat

    candidates = []
    for canonical_guid, lookup_keys, rank_bucket, stat_map, user_time_sec, match_map_guid, match_id in hero_instances:
        for guid, raw_value in stat_map.items():
            guid = str(guid)
            stat_name = str(ATTR_TEXT_BY_GUID.get(guid) or guid)
            if guid in HERO_AVG_SKIP_VALUE_GUIDS or guid in PERIOD_HIGHLIGHT_EXCLUDED_GUIDS:
                continue
            if stat_name in PERIOD_HIGHLIGHT_EXCLUDED_TEXTS:
                continue

            ref = None
            for lookup_key in lookup_keys:
                ref = avg_reference_cache.get((str(lookup_key), guid, rank_bucket))
                if ref:
                    break
            if not ref:
                for lookup_key in lookup_keys:
                    ref = avg_reference_cache.get((str(lookup_key), guid, None))
                    if ref:
                        break
            if not ref or not ref.get("count"):
                continue

            current_value = normalize_dashen_hero_stat_value(raw_value, user_time_sec, stat_name, guid)
            if current_value is None:
                continue

            band = _classify_hero_average_band(current_value, ref)
            if band not in band_priority:
                continue

            avg_value = ref.get("avg") or 0
            if avg_value and current_value <= avg_value:
                continue
            avg_ratio = (current_value / avg_value) if avg_value else 0
            total_guid = match_total_guid(guid)
            if total_guid != guid:
                raw_value = _get_stat_value(stat_map, total_guid, None)
                stat_name = stat_name.removeprefix("每10分钟")
            candidates.append({
                "hero_guid": canonical_guid,
                "hero_name": _hero_name(canonical_guid),
                "value_guid": total_guid,
                "value_text": stat_name,
                "value_display": _format_hero_avg_value(current_value, stat_name),
                "raw_value_display": _format_hero_avg_value(raw_value, stat_name),
                "map_guid": match_map_guid,
                "match_id": match_id,
                "band": band,
                "color": C.BAND_COLORS.get(band, C.INK),
                "avg_ratio": avg_ratio,
                "current": current_value,
            })

    deduped = {}
    for item in candidates:
        key = (item["hero_guid"], item["value_guid"])
        best = deduped.get(key)
        score = (band_priority.get(item["band"], 0), item["avg_ratio"], item["current"])
        if best is None or score > (
            band_priority.get(best["band"], 0),
            best["avg_ratio"],
            best["current"],
        ):
            deduped[key] = item

    return sorted(
        deduped.values(),
        key=lambda item: (band_priority.get(item["band"], 0), item["avg_ratio"], item["current"]),
        reverse=True,
    )[:9]


def _summary_winrate_color(total, wins):
    return C.WIN if wins / max(total, 1) >= 0.5 else C.LOSS


def _build_period_profile_tag(stats, matches, highlights):
    detail_total_games = max(1, stats.get("detail_count") or len(matches or []) or stats.get("total") or 1)
    total_games = max(1, stats.get("total") or len(matches or []) or 1)
    hours = [
        datetime.datetime.fromtimestamp(_num(match.get("beginTs")) / 1000).hour
        for match in matches or []
        if isinstance(match, dict) and match.get("beginTs")
    ]
    avg_hour = sum(hours) / len(hours) if hours else 15
    is_group = bool(stats.get("friends"))
    wr_val = stats.get("wins", 0) / total_games
    top_h_guid = stats["heroes"].most_common(1)[0][0] if stats.get("heroes") else None
    top_h_name = _hero_name(top_h_guid) if top_h_guid else "未知"

    prefixes = []

    if 0 <= avg_hour < 5:
        prefixes.extend(["深夜", "修仙", "不见太阳", "绝不睡觉", "月下"])
    elif 5 <= avg_hour < 9:
        prefixes.extend(["早起", "晨练", "养生", "自律"])
    elif 9 <= avg_hour < 12:
        prefixes.extend(["上午", "元气", "摸鱼", "早班"])
    elif 12 <= avg_hour < 14:
        prefixes.extend(["午休", "干饭", "忙里偷闲"])
    elif 14 <= avg_hour < 18:
        prefixes.extend(["白日", "阳光", "下午茶", "慵懒"])
    else:
        prefixes.extend(["黄金档", "下班后", "高强度", "夜间", "热血"])

    if is_group:
        prefixes.extend(["组排", "开黑", "抱大腿", "带妹", "社交牛逼症", "欢声笑语"])
    else:
        prefixes.extend(["孤狼", "单排", "自闭", "寂寞", "独来独往", "不想说话", "高冷"])

    if wr_val < 0.3:
        prefixes.extend(["深受ELO伤害", "被系统制裁", "心态崩了", "含泪", "一直在输", "做慈善", "破防"])
    elif wr_val < 0.45:
        prefixes.extend(["手感冰凉", "运气不佳", "带不动"])
    elif wr_val > 0.7:
        prefixes.extend(["手感火热", "不可阻挡", "重拳出击", "狂虐对手", "带飞全场", "天神下凡"])
    elif wr_val > 0.55:
        prefixes.extend(["顺风顺水", "稳扎稳打", "上分", "状态在线"])

    if stats["total_time"] > 6 * 3600:
        prefixes.extend(["肝疼", "住在守望", "不知疲倦", "除了OW没事做", "守望先锋启动"])
    elif stats["total_time"] > 3 * 3600:
        prefixes.extend(["高强度", "沉迷", "热爱"])
    elif stats["total_time"] < 1800:
        prefixes.extend(["随便玩玩", "光速下播", "试水", "摸一把就走"])

    avg_kda = (stats["total_kill"] + stats["total_assist"]) / max(1, stats["total_death"])
    best_kda = (highlights.get("best") or {}).get("kda")
    worst_kda = (highlights.get("worst") or {}).get("kda")
    kda_gap = (best_kda - worst_kda) if best_kda is not None and worst_kda is not None else 0

    if avg_kda > 5.5:
        prefixes.extend(["KDA怪物", "保命专家", "不死", "存活大师", "惜命"])
    if avg_kda < 1.2:
        prefixes.extend(["敢死队", "复活赛常客", "送能量", "勇往直前", "头铁"])
    if kda_gap > 6:
        prefixes.extend(["发挥不稳定", "神鬼二象性", "看天吃饭", "看状态", "上下限极大"])
    elif kda_gap < 0.8 and detail_total_games > 4:
        prefixes.extend(["发挥稳定", "坚若磐石", "稳如老狗", "莫得感情", "机器人"])

    endorse_get = sum(stats["endorse_received"].values())
    avg_endorse = endorse_get / detail_total_games
    if endorse_get >= 6 or avg_endorse >= 0.8:
        prefixes.extend(["受人爱戴", "社交达人", "人缘好", "好队友", "大家都爱", "文明"])

    if stats.get("total_solo_kills", 0) > detail_total_games * 2:
        prefixes.extend(["独行侠", "刺客信条", "单挑王"])
    fleta_idx = stats.get("total_final_hit", 0) / max(1, stats.get("total_kill", 0))
    if fleta_idx > 0.6:
        prefixes.extend(["人头狗", "收割机", "K头怪", "补刀大神"])

    if not prefixes:
        prefixes.append("普普通通")

    suffixes = []
    h_hitscan = ["士兵：76", "卡西迪", "艾什", "黑百合", "索杰恩", "巴蒂斯特", "安娜", "伊拉锐", "毛加", "D.Va", "破坏球", "猎空", "黑影", "堡垒", "死神", "路霸", "渣客女王"]
    h_proj = ["法老之鹰", "源氏", "狂鼠", "半藏", "美", "托比昂", "禅雅塔", "拉玛刹", "奥丽莎", "回声", "西格玛", "卢西奥", "雾子", "生命之梭", "朱诺", "弗蕾娅", "无漾", "骇灾", "探奇", "斩仇"]
    h_beam = ["查莉娅", "莱因哈特", "温斯顿", "莫伊拉", "秩序之光", "回声", "美", "布丽吉塔"]
    h_mobile = ["猎空", "源氏", "黑影", "卢西奥", "破坏球", "末日铁拳", "温斯顿", "D.Va", "回声", "法老之鹰", "朱诺", "探奇", "斩仇"]

    if top_h_name in h_hitscan and top_h_name not in ["D.Va", "毛加"]:
        suffixes.extend(["描边大师", "神射手", "点名机器", "瞄准人", "长枪位", "外挂(误)"])
    if top_h_name in h_proj and top_h_name not in ["奥丽莎", "西格玛"]:
        suffixes.extend(["随缘射手", "几何学家", "摸奖专家", "弹道玩家", "抽奖人"])
    if top_h_name in h_beam:
        suffixes.extend(["跟枪怪", "滋崩人", "光波使用者", "不瞄准玩家"])
    if top_h_name in h_mobile:
        suffixes.extend(["多动症患者", "后排噩梦", "跑酷选手", "狗位"])

    hero_titles = {
        "天使": ["守护天使", "挂件", "全职保姆", "急救包"],
        "织飞": ["救护车"],
        "无漾": ["小天才"],
        "末日铁拳": ["上勾拳", "卤蛋", "小黑子", "蓝拳"],
        "源氏": ["幼儿源", "拔刀", "只有我看得到", "小金人"],
        "骇灾": ["三体人", "数值怪", "紫薯精"],
        "探奇": ["地鼠", "钻头", "考古学家"],
        "朱诺": ["火星人", "外星来客"],
        "斩仇": ["狼女", "大剑", "狂战士"],
        "莱因哈特": ["大锤", "举盾侠", "冲锋战神"],
        "路霸": ["充电宝", "钩子"],
        "温斯顿": ["电疗师", "猩猩"],
        "D.Va": ["核爆"],
        "黑百合": ["望远镜"],
        "半藏": ["随缘箭"],
        "狂鼠": ["轮胎"],
        "托比昂": ["炮台架设者", "小矮人"],
        "堡垒": ["推土机"],
        "卢西奥": ["滑墙", "DJ"],
        "禅雅塔": ["武僧", "易伤怪"],
    }
    for hero_name, titles in hero_titles.items():
        if hero_name in top_h_name:
            suffixes.extend(titles)

    h_tank = ["D.Va", "末日铁拳", "渣客女王", "毛加", "奥丽莎", "拉玛刹", "莱因哈特", "路霸", "西格玛", "温斯顿", "破坏球", "查莉娅", "骇灾", "弗蕾娅"]
    h_dps = ["艾什", "堡垒", "卡西迪", "回声", "源氏", "半藏", "狂鼠", "美", "法老之鹰", "死神", "索杰恩", "士兵：76", "黑影", "秩序之光", "托比昂", "猎空", "探奇", "黑百合", "斩仇"]
    h_support = ["安娜", "巴蒂斯特", "布丽吉塔", "伊拉锐", "朱诺", "雾子", "生命之梭", "卢西奥", "天使", "莫伊拉", "禅雅塔", "无漾"]

    if top_h_name in h_tank:
        suffixes.extend(["重装驾驶员", "肉盾", "挨揍位", "泥头车司机", "主T"])
    if top_h_name in h_dps:
        suffixes.extend(["输出位", "C位", "杀手", "破坏者"])
    if top_h_name in h_support:
        suffixes.extend(["奶妈", "辅助", "医务兵", "后勤保障", "奶爸"])

    if wr_val < 0.25:
        suffixes.extend(["小天使", "倒霉蛋", "慈善家", "分母", "红地毯铺设者", "受害者", "背锅位"])
    elif wr_val > 0.75:
        suffixes.extend(["通天代", "炸鱼佬", "上分机器", "大魔王", "不是人"])
    else:
        suffixes.extend(["特工", "玩家", "英雄", "老司机", "混子", "路人", "打工人"])

    avg_dmg = stats["total_damage"] / detail_total_games
    avg_heal = stats["total_healing"] / detail_total_games
    avg_block = stats["total_blocked"] / detail_total_games

    if avg_dmg > 13000:
        suffixes.extend(["输出机器", "伤害制造者", "火力全开", "重炮手", "核能C位"])
    elif avg_dmg < 4000 and top_h_name in h_dps:
        suffixes.extend(["描边师傅", "人体描边", "滋水枪", "无效输出"])

    if avg_heal > 11000:
        suffixes.extend(["神医", "移动血包", "活菩萨", "众星之子", "大奶"])
    if avg_block > 9000:
        suffixes.extend(["叹息之墙", "坚盾", "守护者", "城墙"])
    if endorse_get >= 5:
        suffixes.extend(["明星", "人气王", "团队之光", "吉祥物"])
    if total_games > 15:
        suffixes.extend(["卷王", "劳模"])
    if len(stats["maps"]) > 8:
        suffixes.extend(["探险家", "环球旅行者"])

    if not suffixes:
        suffixes.append("特工")

    return f"{random.choice(prefixes)}的{random.choice(suffixes)}"


def _daily_win_stats(matches):
    daily_stats = {}
    for match in matches or []:
        if not isinstance(match, dict) or not match.get("beginTs"):
            continue
        day_key = datetime.datetime.fromtimestamp(_num(match.get("beginTs")) / 1000).date()
        if day_key not in daily_stats:
            daily_stats[day_key] = {"wins": 0, "total": 0}
        daily_stats[day_key]["total"] += 1
        if _int(match.get("matchRet")) == 1:
            daily_stats[day_key]["wins"] += 1
    return daily_stats


def _weather_win_color(day_stats):
    if not day_stats or not day_stats.get("total"):
        return with_alpha(C.INK, 12), C.FAINT, "-"
    ratio = day_stats["wins"] / max(day_stats["total"], 1)
    if ratio > 0.65:
        return with_alpha(C.WEATHER_COLORS["晴"], 235), (255, 255, 255), "晴"
    if ratio >= 0.50:
        return with_alpha(C.WEATHER_COLORS["云"], 230), (14, 24, 36), "云"
    if ratio >= 0.35:
        return with_alpha(C.WEATHER_COLORS["阴"], 230), (255, 255, 255), "阴"
    return with_alpha(C.WEATHER_COLORS["雨"], 235), (255, 255, 255), "雨"


def _summary_rainbow_colors():
    return C.RAINBOW


def _draw_rainbow_text(draw, x, y, text, font):
    cursor_x = x
    colors = _summary_rainbow_colors()
    # One face throughout: per-character drawing cannot use the mixed-run layout.
    font = draw.numeric_font(font.size) or font
    for idx, char in enumerate(str(text or "")):
        draw.text((cursor_x, y), char, font=font, fill=colors[idx % len(colors)])
        cursor_x += draw.textlength(char, font=font)
    return cursor_x


def _rainbow_ring(size):
    """Conic rainbow sized to ``size``, so a border changes hue all the way around."""
    width, height = size
    colors = _summary_rainbow_colors()
    small_w, small_h = max(4, width // 3), max(4, height // 3)
    pixels = []
    for py in range(small_h):
        for px in range(small_w):
            turn = (atan2(py - small_h / 2, px - small_w / 2) / (2 * pi)) % 1 * len(colors)
            index = int(turn) % len(colors)
            amount = turn - int(turn)
            start, end = colors[index], colors[(index + 1) % len(colors)]
            pixels.append(tuple(round(a + (b - a) * amount) for a, b in zip(start, end)))
    ring = Image.new("RGB", (small_w, small_h))
    ring.putdata(pixels)
    return ring.resize((width, height), Image.Resampling.BICUBIC)


def _draw_rainbow_glow(draw, box, radius=10, spread=7):
    x1, y1, x2, y2 = [int(v) for v in box]
    width, height = x2 - x1 + 1, y2 - y1 + 1
    size = (width + spread * 2, height + spread * 2)
    mask = Image.new("L", size, 0)
    mask.paste(smooth_mask(width, height, radius, 4), (spread, spread))
    mask = mask.filter(ImageFilter.GaussianBlur(radius=3)).point([value * 3 // 4 for value in range(256)])
    draw.canvas.paste(_rainbow_ring(size), (x1 - spread, y1 - spread), mask)


def _draw_rainbow_border(draw, box, radius=10, width=2):
    x1, y1, x2, y2 = [int(v) for v in box]
    size = (x2 - x1 + 1, y2 - y1 + 1)
    draw.canvas.paste(_rainbow_ring(size), (x1, y1), smooth_mask(size[0], size[1], radius, width))


def _draw_weather_glyph(draw, label, x, y, size, color):
    """Small pictogram; ``x, y`` is the top-left of a ``size`` square."""
    cx, cy = x + size / 2, y + size / 2
    if label == "晴":
        core = size * .26
        draw.ellipse((cx - core, cy - core, cx + core, cy + core), fill=color)
        for step in range(8):
            angle = step * pi / 4
            start, end = core + size * .08, size * .48
            draw.line((cx + cos(angle) * start, cy + sin(angle) * start, cx + cos(angle) * end, cy + sin(angle) * end), fill=color, width=max(1.4, size * .09))
        return
    cloud_y = cy - (size * .08 if label == "雨" else 0)
    for dx, dy, radius in ((-.2, .06, .2), (.03, -.06, .26), (.26, .08, .17)):
        px, py, pr = cx + dx * size, cloud_y + dy * size, radius * size
        draw.ellipse((px - pr, py - pr, px + pr, py + pr), fill=color)
    draw.rounded_rectangle((cx - size * .38, cloud_y + size * .04, cx + size * .42, cloud_y + size * .26), radius=size * .1, fill=color)
    if label == "雨":
        for dx in (-.2, .02, .24):
            draw.line((cx + dx * size, cloud_y + size * .34, cx + (dx - .07) * size, cloud_y + size * .5), fill=color, width=max(1.4, size * .09))


def _weather_calendar_range(daily_stats):
    end_day = max(daily_stats)
    start_day = min(daily_stats)
    start_day -= datetime.timedelta(days=start_day.weekday())
    total_weeks = max(6, ((end_day - start_day).days + 7) // 7)
    return start_day, end_day, total_weeks


def _draw_period_weather_calendar(draw, matches, x, y, w, h):
    daily_stats = _daily_win_stats(matches)
    if not daily_stats:
        draw.text((x, y), "暂无足够日期数据。", font=_load_font(18), fill=C.FAINT)
        return 120

    start_day, end_day, total_weeks = _weather_calendar_range(daily_stats)

    draw.text((x, y), "赛季胜率晴雨表", font=_load_font(17, bold=True), fill=C.INK)
    draw.text((x + 150, y + 2), f"{start_day:%m-%d} 至 {end_day:%m-%d}", font=_load_font(14), fill=C.MUTED)

    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    legend_w = 150
    gap = 6
    cell_w = (w - legend_w - 24 - gap * 6) // 7
    grid_x, grid_y = x, y + 56
    cell_h = max(30, (h - 56 + gap) // total_weeks - gap)
    for idx, label in enumerate(weekdays):
        draw.text((grid_x + idx * (cell_w + gap) + cell_w / 2, y + 32), label, font=_load_font(12), fill=C.FAINT, anchor="ma")

    by_day = _preview_days(matches)
    for day_idx in range(total_weeks * 7):
        day = start_day + datetime.timedelta(days=day_idx)
        col = day_idx % 7
        row = day_idx // 7
        cx = grid_x + col * (cell_w + gap)
        cy = grid_y + row * (cell_h + gap)
        day_stats = daily_stats.get(day)
        if day_stats and preview_regions.get() is not None:
            total, wins = day_stats["total"], day_stats["wins"]
            _preview_region((cx, cy, cx + cell_w, cy + cell_h), day.isoformat(),
                            {"场次": total, "胜场": wins, "胜率": _fmt_pct(wins, total)}, matches=by_day[day])
        fill, text_fill, weather_label = _weather_win_color(day_stats)
        draw.rounded_rectangle((cx, cy, cx + cell_w, cy + cell_h), radius=8, fill=fill)
        if day == end_day:
            draw.rounded_rectangle((cx - 2, cy - 2, cx + cell_w + 2, cy + cell_h + 2), radius=10, outline=C.INK, width=2)
        draw.text((cx + 7, cy + 5), f"{day.day}", font=_load_font(12), fill=text_fill)
        if day_stats and day_stats.get("total"):
            draw.text((cx + cell_w - 7, cy + cell_h - 6), str(day_stats["total"]), font=_load_font(15, bold=True), fill=text_fill, anchor="rs")
            glyph = min(16, cell_h - 22)
            if glyph >= 10:
                _draw_weather_glyph(draw, weather_label, cx + 7, cy + cell_h - glyph - 5, glyph, text_fill)

    legend_x = x + w - legend_w
    legend_y = y + 56
    legend_items = [
        ("晴", "晴 >65%"),
        ("云", "多云 50-65%"),
        ("阴", "阴 35-50%"),
        ("雨", "雨 <35%"),
    ]
    for idx, (key, label) in enumerate(legend_items):
        yy = legend_y + idx * 30
        draw.rounded_rectangle((legend_x, yy, legend_x + 22, yy + 22), radius=6, fill=C.WEATHER_COLORS[key])
        _draw_weather_glyph(draw, key, legend_x + 4, yy + 4, 14, (14, 24, 36) if key == "云" else (255, 255, 255))
        draw.text((legend_x + 32, yy + 2), label, font=_load_font(13), fill=C.TEXT)

    ranked_days = sorted(
        ((day, data["wins"], data["total"]) for day, data in daily_stats.items() if data.get("total")),
        key=lambda item: (item[1] / item[2], item[2]),
        reverse=True,
    )
    if ranked_days:
        best_day, best_wins, best_total = ranked_days[0]
        low_day, low_wins, low_total = sorted(
            ranked_days,
            key=lambda item: (item[1] / item[2], -item[2]),
        )[0]
        draw.line((legend_x, legend_y + 134, x + w, legend_y + 134), fill=C.HAIRLINE, width=1)
        draw.text((legend_x, legend_y + 150), "最佳天气", font=_load_font(14, bold=True), fill=C.ACCENT)
        draw.text((legend_x, legend_y + 174), f"{best_day:%m-%d}  {best_wins}/{best_total}  {_fmt_pct(best_wins, best_total)}", font=_load_font(13), fill=C.TEXT)
        draw.text((legend_x, legend_y + 208), "低迷天气", font=_load_font(14, bold=True), fill=C.INFO)
        draw.text((legend_x, legend_y + 232), f"{low_day:%m-%d}  {low_wins}/{low_total}  {_fmt_pct(low_wins, low_total)}", font=_load_font(13), fill=C.TEXT)
    return 56 + total_weeks * (cell_h + gap)


def _build_period_highlights(detail_pairs, resolved_target):
    highlights = {"best": None, "worst": None, "shortest": None, "longest": None, "best_fleta": None}

    def better_kda(entry, current):
        return current is None or entry["kda"] > current["kda"]

    def worse_kda(entry, current):
        return current is None or entry["kda"] < current["kda"]

    def better_fleta(entry, current):
        return current is None or entry["fleta"] > current["fleta"]

    for match, detail in detail_pairs:
        root = _detail_root(detail)
        if not root:
            continue
        _, me, _ = _find_me(root, resolved_target)
        if not me:
            continue
        hero_guid = me.get("heroGuid") or match.get("heroGuid")
        if not hero_guid and me.get("heroList"):
            hero_item = me.get("heroList")[0] or {}
            hero_guid = hero_item.get("heroGuid") or hero_item.get("heroId")
        game_time = _int(root.get("gameTimeSec"))
        kills = _int(me.get("kill"))
        assists = _int(me.get("assist"))
        deaths = max(1, _int(me.get("death")))
        my_final_hit = _int(me.get("finalHit") or me.get("finalBlows"))
        teammate_list = root.get("teammateList") or []
        team_final_hit = sum(_int(player.get("finalHit") or player.get("finalBlows")) for player in teammate_list)
        fleta = (my_final_hit / (team_final_hit * 0.5) * 100) if team_final_hit > 0 else 0
        entry = {
            "match": match,
            "map_guid": match.get("mapGuid") or root.get("mapGuid"),
            "hero_guid": hero_guid,
            "kda": (kills + assists) / deaths,
            "fleta": fleta,
            "game_time": game_time,
            "result": _int(match.get("matchRet")),
        }
        if better_kda(entry, highlights["best"]):
            highlights["best"] = entry
        if worse_kda(entry, highlights["worst"]):
            highlights["worst"] = entry
        if better_fleta(entry, highlights["best_fleta"]):
            highlights["best_fleta"] = entry
        if game_time and (highlights["shortest"] is None or game_time < highlights["shortest"]["game_time"]):
            highlights["shortest"] = entry
        if game_time and (highlights["longest"] is None or game_time > highlights["longest"]["game_time"]):
            highlights["longest"] = entry
    return highlights


def _award_record(match, detail, target, period_start):
    root = _detail_root(detail)
    # Score the original row, before merging the focused player's hero history.
    _, me, _ = _find_me(root, target, roster_row=True)
    if not me or _is_fight(match):
        return None
    performance = _summary_performance(match, root)
    score = performance.by_player.get(id(me))
    if score is None:
        return None
    seconds = _num(root.get("gameTimeSec"))
    hero = _canonical_hero_guid(me.get("heroGuid") or me.get("heroId") or match.get("heroGuid"))
    hero_list = detail.get("heroList") or root.get("heroList") or me.get("heroList") or []
    hero_items = sorted(hero_list, key=lambda h: _num(h.get("userTimeSec")), reverse=True)
    heroes = list(dict.fromkeys(_canonical_hero_guid(h.get("heroGuid") or h.get("heroId")) for h in hero_items))
    heroes = [h for h in heroes if h]
    if hero_items and _num(hero_items[0].get("userTimeSec")) > 0 and heroes:
        # Equal durations must not silently switch the displayed role.
        longest = _num(hero_items[0].get("userTimeSec"))
        tied = {_canonical_hero_guid(h.get("heroGuid") or h.get("heroId"))
                for h in hero_items if _num(h.get("userTimeSec")) == longest}
        if hero not in tied:
            hero = heroes[0]
    if hero and hero not in heroes:
        heroes.insert(0, hero)
    used_heroes = {_canonical_hero_guid(h.get("heroGuid") or h.get("heroId")) for h in hero_list}
    used_heroes.discard("")
    if not hero and len(used_heroes) == 1:
        hero = next(iter(used_heroes))
    role = _role_label(hero)
    values = _award_rates(me, seconds)
    return {"match": match, "hero_guid": hero, "map_guid": match.get("mapGuid") or root.get("mapGuid"),
            "kda": {key: me.get(key) for key in KDA_FIELDS},
            "match_score": score, "grade": performance.grade_for(me),
            "effort": id(me) in performance.effort, "provisional": performance.provisional,
            "adjustments": performance.adjustments[id(me)],
            "perk_choices": hero_choices(dict(me, heroList=hero_list), _canonical_hero_guid).get(hero, []),
            "role": role, "heroes": heroes, "hero_details": hero_list, "rank_info": me.get("rankInfo") or me.get("rank_info") or match.get("rankInfo") or {}, "rates": values, "seconds": seconds,
            "result": _int(match.get("matchRet")), "timestamp": _num(match.get("beginTs")),
            "period_start": period_start, "mode": _mode_label(match),
            "single_hero": len(used_heroes) == 1 and hero in used_heroes}


_AWARD_SEASON_CACHE = OrderedDict()


async def _fetch_award_season_counts(customer_token, requests):
    live_season = get_live_dashen_season()

    async def fetch(mode, season_id):
        key = (str(customer_token), mode, season_id)
        cached = _AWARD_SEASON_CACHE.get(key)
        if cached and cached[0] > time.time():
            return (mode,season_id), cached[1]
        try:
            request_season = None if season_id == live_season else season_id
            payload = await asyncio.wait_for(_limited_call(
                lambda: request_client().query_count_info(customer_token, mode, season=request_season)
            ), timeout=12)
            parsed = parse_count_info(payload)
            # Normalize the same hero aliases used by detail and list endpoints.
            parsed = {queue:{_canonical_hero_guid(h):data for h,data in heroes.items()} for queue,heroes in parsed.items()}
            used = {_canonical_hero_guid(hero) for hero in count_info_used_heroes(payload)}
            data = (parsed, used)
            if parsed or used:
                _AWARD_SEASON_CACHE[key] = (time.time() + 300, data)
                while len(_AWARD_SEASON_CACHE)>128:
                    _AWARD_SEASON_CACHE.popitem(last=False)
            return (mode, season_id), data
        except Exception:
            return (mode, season_id), ({}, set())
    return dict(await asyncio.gather(*(fetch(mode,season_id) for mode,season_id in sorted(requests))))


def _season_feature_evidence(record, parsed):
    evidence=[]
    for hero in record.get("hero_details",[]):
        guid=_canonical_hero_guid(hero.get("heroGuid") or hero.get("heroId"))
        baseline=hero_baseline(parsed, record["match"], guid)
        if not baseline:
            continue
        stat_map=hero.get("statMap") or {}
        seconds=_num(hero.get("userTimeSec")) or _num(_get_stat_value(stat_map,GAME_TIME_GUID,0))
        if seconds<180:
            continue
        metadata={}
        for alias in _hero_aliases(guid):
            metadata.update(HERO_ATTRS_BY_HERO.get(alias,{}) or {})
        for key,raw in stat_map.items():
            key=str(key); attr=metadata.get(key,{})
            name=str(attr.get("valueText") or "")
            if attr.get("valueType") != "特色数据" or not name or any(word in name for word in ("死亡","阵亡","受到伤害","未命中")):
                continue
            current=_baseline_number(raw)
            if current is None:
                continue
            ratio=_is_hero_avg_percent_stat(name)
            unit="ratio" if ratio else "per10"
            ref=baseline["units"]["per10"]["stats"].get(key)
            if ref is None:
                if is_per_second_stat(key):
                    continue  # A per-game baseline cannot be compared with a rate.
                if not record.get("single_hero") and not ratio:
                    continue
                ref=baseline["units"]["per_game"]["stats"].get(key)
                unit="ratio" if ratio else "per_game"
            if ref is None or ref<=0:
                continue
            if ratio:
                current=current/100 if current>1 else current
                ref=ref/100 if ref>1 else ref
                if not 0<=current<=1 or not 0<ref<=1:
                    continue
            elif is_per_second_stat(key):
                current *= 600
            elif unit=="per10":
                current=current*600/seconds
            change=(current-ref)/ref
            evidence.append({"label":name,"hero_guid":guid,"value_guid":key,"value":current,"baseline":ref,"unit":unit,
                             "score":max(10,min(90,50+40*change)),"change":change,"sample_count":baseline["sample_count"]})
    # Show distinctive improvements first; don't promote tiny changes in tiny baselines.
    return sorted([e for e in evidence if e["change"]>0],key=lambda e:e["score"],reverse=True)[:3]


async def _build_match_awards(customer_token, matches, detail_pairs, target, all_matches):
    start = min((_num(m.get("beginTs")) for m in matches), default=0)
    records = [r for m, d in detail_pairs if (r := _award_record(m, d, target, start))]
    current_season = int(season)
    season_matches = all_matches if all_matches is not None else matches
    count_requests = {
        ("sport" if _is_comp(match) else "leisure", current_season)
        for match in season_matches
        if not _is_fight(match) and _int(match.get("_dashenSeason")) in (0, current_season)
    }
    count_requests.update(
        ("sport" if _is_comp(match) else "leisure", _int(match.get("_dashenSeason")) or current_season)
        for match in (record["match"] for record in records)
    )
    # Bound upstream work; only previous sessions, deduplicated, from the last 30 days.
    history_matches, seen = [], set()
    eligible = {(r["hero_guid"], r["mode"]) for r in records if r["single_hero"]}
    for m in sorted(all_matches or [], key=lambda x: _num(x.get("beginTs")), reverse=True):
        ts, mid = _num(m.get("beginTs")), str(m.get("matchId") or "")
        if not mid or mid in seen or not start - 30 * 86400000 <= ts < start or _is_fight(m):
            continue
        if (_canonical_hero_guid(m.get("heroGuid")), _mode_label(m)) not in eligible:
            continue
        seen.add(mid)
        history_matches.append(m)
        if len(history_matches) >= 30:
            break
    pairs, counts = await asyncio.gather(
        _fetch_details(customer_token, history_matches, history=True),
        _fetch_award_season_counts(customer_token, count_requests),
        return_exceptions=True,
    )
    if isinstance(pairs, Exception):
        pairs = []
    if isinstance(counts, Exception):
        counts = {}
    history = [r for m, d in pairs if (r := _award_record(m, d, target, start))]
    for record in records:
        mode = "sport" if _is_comp(record["match"]) else "leisure"
        season_id = _int(record["match"].get("_dashenSeason")) or current_season
        parsed, _ = counts.get((mode, season_id), ({}, set()))
        record["season_baseline"] = hero_baseline(parsed,record["match"],record["hero_guid"])
        record["feature_evidence"] = _season_feature_evidence(record,parsed)
    awards = select_awards(records, history)
    awards["season_heroes"] = {
        hero for (_, season_id), (_, used) in counts.items() if season_id == current_season for hero in used
    }
    return awards


def _paste_summary_asset(canvas, filename, box, trim=False, on_chip=False):
    """Use the same shipped icons as match and rank-history renders."""
    path = RESOURCE_DIR / filename
    key = f"local:{path}"
    image = _get_cached_summary_image_copy(key)
    if image is None:
        try:
            with Image.open(path) as raw:
                image = raw.convert("RGBA")
            _put_summary_image_cache(key, image)
        except (OSError, ValueError):
            return False
    x, y, w, h = box
    if trim and image.getbbox():
        image = image.crop(image.getbbox())
    if C.ROLE_ICON and not on_chip and filename in ROLE_ICON_FILES:
        ink = Image.new("RGBA", image.size, (*C.ROLE_ICON, 255))
        ink.putalpha(image.getchannel("A"))
        image = ink
    image.thumbnail((w, h), Image.Resampling.LANCZOS)
    if C.STICKER and filename.startswith("rank_flat/"):
        image = _sticker_outline(image, C.STICKER)
    canvas.alpha_composite(image, (int(x+(w-image.width)/2), int(y+(h-image.height)/2)))
    return True


def _draw_mode_badge(draw, x, y, match, compact=False, canvas=None):
    competitive = _is_comp(match)
    color = C.MODE_COMP if competitive else C.MODE_QUICK
    label = ("竞技" if competitive else "快速") + ("乱斗" if _is_fight(match) else "")
    unknown = not str(match.get("gameMode") or match.get("_seasonSummaryMode") or "")
    if unknown:
        label, color = "未知", C.CHIP_MUTED
    w = 24 if compact else 32 + _text_size(draw, label, _load_font(13))[0]
    draw.rounded_rectangle((x, y, x + w, y + 24), radius=RADIUS_CHIP, fill=C.CHIP)
    asset = "fight.png" if _is_fight(match) else "comp.png" if competitive else None
    pasted = canvas is not None and asset and _paste_summary_asset(canvas, asset, (x+2,y+2,20,20))
    if not pasted:
        if unknown:
            draw.text((x+7,y+2), "?", font=_load_font(14), fill=color)
        elif competitive:
            draw.polygon([(x+12,y+4),(x+18,y+12),(x+12,y+20),(x+6,y+12)], outline=color)
        else:
            draw.polygon([(x+13,y+3),(x+7,y+13),(x+11,y+13),(x+9,y+21),(x+18,y+10),(x+13,y+10)], fill=color)
    if not compact:
        draw.text((x+25,y+3), label, font=_load_font(13), fill=color)
    return w


def _draw_summary_role(canvas, draw, role, x, y, size=20, label=False, on_chip=False):
    file = {"Tank":"tank.png", "Damage":"dps.png", "Support":"healer.png"}.get(role)
    if file:
        _paste_summary_asset(canvas, file, (x,y,size,size), on_chip=on_chip)
    if label or not file:
        text = {"Tank":"重装", "Damage":"输出", "Support":"支援"}.get(role, "未知职责")
        draw.text((x+size+5,y+2),text,font=_load_font(13),fill=C.TEXT)


def draw_map_mode_icon(canvas, value, x, y, size=22):
    return _draw_map_mode_icon(canvas, value, x, y, size, color=C.MAP_ICON)


def _paste_hero_icon(canvas, draw, icon, x, y, size):
    canvas.paste(portrait_backdrop(icon), (x, y), _rounded_mask((size, size), size // 2))
    if C.PORTRAIT_EDGE:
        draw.ellipse((x - 1, y - 1, x + size, y + size), outline=C.PORTRAIT_EDGE, width=1)


async def _paste_summary_hero(canvas, draw, hero, box):
    x,y,w,h = box
    image = await _load_summary_image(_hero_icon_url(hero))
    if image:
        image = _cover_fit(image,(w,h))
        canvas.paste(portrait_backdrop(image),(x,y),_rounded_mask((w,h),8))
        if C.PORTRAIT_EDGE:
            draw.rounded_rectangle((x-1,y-1,x+w,y+h),radius=9,outline=C.PORTRAIT_EDGE,width=1)
    else:
        draw.rounded_rectangle((x,y,x+w,y+h),radius=8,fill=C.SURFACE_RAISED)
        draw.text((x+w/2,y+h/2),_hero_name(hero)[:2] if hero else "?",font=_load_font(max(10,min(w//3,20))),fill=C.TEXT,anchor="mm")


def _award_source_text(entry):
    source = entry.get("evaluation_source", entry.get("source", "lobby"))
    count = entry.get("sample_count",0)
    return {
        "match": "对位基准 100 分，加上三项贡献的分差",
        "session": f"本次同英雄同模式 {count} 场参照",
        "season": f"个人赛季同英雄同模式 · {count} 场",
        "history": f"此前同英雄同模式 {count} 场参照",
        "session_progress": f"本次此前同英雄同模式 {count} 场参照",
    }.get(source,"数据不足")


async def _prefetch_perk_icons(entries):
    async def load(url):
        if _has_cached_summary_image(url):
            return
        for category in ("perk", "hero_perks", "misc"):
            path = get_cached_asset_path(url, category)
            if path:
                try:
                    with Image.open(path) as asset:
                        _put_summary_image_cache(url, asset.convert("RGBA"))
                    return
                except (OSError, ValueError):
                    continue
        await _load_summary_image(url)
    urls = {entry.get("icon") for entry in entries if entry.get("icon")}
    try:
        await asyncio.wait_for(asyncio.gather(*(load(url) for url in urls)), timeout=3)
    except asyncio.TimeoutError:
        pass


async def _draw_perk_choices(canvas, draw, entries, x, y, width, counts=False):
    icons = {}
    for item in entries[:4]:
        url = item.get("icon")
        if not url or url in icons:
            continue
        icon = _get_cached_summary_image_copy(url)
        if icon is None:
            for category in ("perk", "hero_perks", "misc"):
                path = get_cached_asset_path(url, category)
                if path:
                    try:
                        with Image.open(path) as asset:
                            icon = asset.convert("RGBA")
                        break
                    except (OSError, ValueError):
                        continue
        icons[url] = icon
    draw_choices(draw, entries, x, y, width, _load_font, C, _truncate_to_width,
                 counts=counts, canvas=canvas, icons=icons)


def _draw_award_evidence_bar(draw, x, y, width, label, evidence, color):
    value, average = evidence["value"], evidence["baseline"]
    unit = evidence.get("unit", "per10")
    if unit == "ratio":
        detail = f"{value:.1%}  ·  平均 {average:.1%}"
        change = f"{(value - average) * 100:+.1f} 个百分点"
    else:
        unit_label = "场" if unit == "per_game" else "10分钟"
        detail = f"{value:,.1f} / {unit_label}  ·  平均 {average:,.1f}"
        change = f"{value / average - 1:+.0%}" if average else ""
    if change:
        detail += f"  ·  {change}"

    height = 27
    scale = max(value, average) * 1.15 or 1
    _draw_bar(draw, x, y, width, height, value / scale, tinted(color, .27), tinted(C.INK, .07))
    marker = x + max(3, min(width - 3, round(width * average / scale)))
    tick = with_alpha(C.INK, 188)
    draw.line((marker, y + 1, marker, y + 6), fill=tick, width=2)
    draw.line((marker, y + height - 5, marker, y + height - 1), fill=tick, width=2)
    detail_font = _fit_text_font(draw, detail, width - 138, 14, 11)
    label_width = max(0, width - _text_size(draw, detail, detail_font)[0] - 36)
    label_font = _load_font(14, bold=True)
    center = y + height / 2
    draw_stat_icon(draw, x+9, center, 17, evidence.get("label", label),
                   hero=evidence.get("hero_guid"), guid=evidence.get("value_guid"))
    draw.text((x + 32, center), _truncate_to_width(draw, label, label_font, max(0, label_width-20)),
              font=label_font, fill=C.INK, anchor="lm")
    draw.text((x + width - 12, center), detail, font=detail_font, fill=C.TEXT, anchor="rm")


def _draw_score_adjustments(draw, x, y, width, adjustments):
    # All three bars use the same point scale, with zero at the center.
    labels = ("持续贡献", "团战贡献", "防护与目标")
    scale = max(limit for limit, _ in DIMENSIONS)
    start, end = x + 116, x + width - 98
    center = (start + end) // 2
    for index, (label, delta) in enumerate(zip(labels, adjustments)):
        mid = y + 13 + index * 33
        draw.text((x, mid), label, font=_load_font(14, bold=True), fill=C.TEXT, anchor="lm")
        draw.rounded_rectangle((start, mid - 4, end, mid + 4), radius=4, fill=tinted(C.INK, .10))
        color = C.WIN if delta >= 0 else C.LOSS
        offset = round((end - center) * delta / scale)
        if offset:
            a, b = sorted((center, center + offset))
            draw.rounded_rectangle((a, mid - 4, b, mid + 4), radius=min(4, abs(offset) // 2), fill=color)
        draw.line((center, mid - 7, center, mid + 7), fill=C.MUTED, width=1)
        draw.text((x + width, mid), f"{delta:+.1f} 分", font=_load_font(15, bold=True), fill=color, anchor="rm")


async def _draw_award_card(canvas, draw, box, title, entry, breakthrough=False):
    x,y,right,bottom = box
    color = C.TEAL if breakthrough else C.DRAW
    if breakthrough and entry:
        if entry.get("source") == "season":
            title = "最大突破 · 相较赛季"
        elif entry.get("source") == "session_progress":
            title = "本次进步 · 无历史基准"
        elif entry.get("source") == "spotlight":
            title = "当场亮点 · 突破备选"
    _card(draw, box, title)
    if entry is None:
        draw.text((x+40,y+72),"暂无足够数据进行评选",font=_load_font(22,bold=True),fill=color)
        draw.text((x+40,y+110),"需满 3 分钟，且双方阵容和统计完整",font=_load_font(16),fill=C.MUTED)
        return
    hero = entry["hero_guid"]
    if preview_regions.get() is not None:
        _preview_region(box, title, {"英雄": _hero_name(hero), "地图": _map_name(entry["map_guid"]),
                                    "时长": _fmt_time(entry.get("seconds")),
                                    "对位分": score_text(entry.get("match_score")), "评级": entry.get("grade", "—"),
                                    "尽力局": "是" if entry.get("effort") else "否",
                                    "模式": mode_label(entry.get("match") or {})}, matches=[entry.get("match")])
    banner = (x+16,y+58,right-16,y+226)
    if not await _paste_remote_cover(canvas,banner,_map_icon_url(entry["map_guid"]),radius=RADIUS_TILE,tint=None,scrim=C.AWARD_SCRIM):
        draw.rounded_rectangle((banner[0],banner[1],banner[2]-1,banner[3]-1),radius=RADIUS_TILE,fill=C.SURFACE_RAISED)
    await _paste_summary_hero(canvas,draw,hero,(x+32,y+74,96,96))
    draw.rounded_rectangle((x+31,y+73,x+129,y+171),radius=9,outline=color,width=2)
    label = _truncate_to_width(draw,_hero_name(hero),_load_font(26,bold=True),300)
    draw.text((x+146,y+74),label,font=_load_font(26,bold=True),fill=C.INK)
    _draw_summary_role(canvas,draw,entry["role"],x+147,y+114,20,label=True)
    draw_subrole_badge(canvas, hero, x+216, y+112, 24)
    if _is_comp(entry["match"]):
        _draw_summary_rank(canvas,draw,entry.get("rank_info") or entry["match"].get("rankInfo"),x+250,y+114,22)
    mode_w = 32 + _text_size(draw, ("竞技" if _is_comp(entry["match"]) else "快速") + ("乱斗" if _is_fight(entry["match"]) else ""), _load_font(13))[0]
    _draw_mode_badge(draw,right-32-mode_w,y+72,entry["match"],canvas=canvas)
    dt = datetime.datetime.fromtimestamp(entry["timestamp"]/1000)
    result,result_color = _result_color(entry["result"])
    map_name = _truncate_to_width(draw,_map_name(entry["map_guid"]),_load_font(16),300)
    draw_map_mode_icon(canvas, entry["map_guid"], x+146, y+145, 20)
    draw.text((x+171,y+146),map_name,font=_load_font(16),fill=C.TEXT)
    draw.text((x+32,y+190),f'{dt:%m-%d %H:%M} · {_fmt_time(entry["seconds"])} · {result}',font=_load_font(15),fill=result_color)
    grade_font = draw.numeric_font(64) or _load_font(56,bold=True)
    # A breakthrough ranks improvement, but the visible grade still describes this game.
    label, grade_color = _performance_style(entry)
    draw.text((right-74,y+142),label,font=grade_font,fill=grade_color,anchor="mm")
    draw.text((right-74,y+194),f"对位 {score_text(entry.get('match_score'))}",font=_load_font(13),fill=C.TEXT,anchor="ma")
    if entry.get("effort"):
        draw.text((right-49, y+115), "*", font=draw.numeric_font(31) or _load_font(28, bold=True),
                  fill=C.DRAW, anchor="mt")
    heroes = [h for h in entry.get("heroes",[hero]) if h != hero]
    draw.text((x+32,y+246),"本局还使用" if heroes else "本局主英雄",font=_load_font(13),fill=C.MUTED)
    for i,h in enumerate((heroes or [hero])[:3]):
        await _paste_summary_hero(canvas,draw,h,(x+122+i*36,y+238,32,32))
    if len(heroes)>3:
        draw.text((x+234,y+246),f"+{len(heroes)-3}",font=_load_font(13),fill=color)
    show_score = entry.get("source") in {"match", "spotlight"}
    feature_rows = [] if show_score else entry.get("feature_evidence", [])[:2]
    await _draw_perk_choices(canvas, draw, PERK_CATALOG.resolve(hero, entry.get("perk_choices") or []),
                            x+284, y+242, right-x-316)
    if show_score:
        deltas = display_adjustments(entry["match_score"], entry["adjustments"])
        _draw_score_adjustments(draw, x + 32, y + 281, right - x - 64, deltas)
    else:
        evidence = [*feature_rows, *entry["evidence"][:3 - len(feature_rows)]]
        for index, row in enumerate(evidence):
            label = row.get("label") or AWARD_METRICS[row["key"]][0]
            _draw_award_evidence_bar(draw, x + 32, y + 281 + index * 33, right - x - 64, label, row, color)
    draw.line((x+32,bottom-54,right-32,bottom-54),fill=C.HAIRLINE,width=1)
    draw.text((x+32,bottom-42),_award_source_text(entry),font=_load_font(13),fill=C.MUTED)
    if feature_rows:
        draw.text((right-32,bottom-42),"特色提升对比个人赛季同英雄数据",font=_load_font(12),fill=C.FAINT,anchor="ra")


def _draw_summary_rank(canvas, draw, rank_info, x, y, size=18, font_size=None, align_right=False, *, stadium=False):
    rank_info = rank_info or {}
    name = get_rank_name(rank_info)
    tier = get_rank_sub_tier(rank_info)
    unranked = is_unranked_placeholder(rank_info)
    if stadium:
        level, label = stadium_rank(f"{name}{tier}")
        if not level and not unranked:
            return
        icon = f"rank_flat/f{level}_pure.png" if level else None
    else:
        raw_strength=raw_rank_score_to_strength(get_rank_score(rank_info))
        label=f"{rank_name_cn(name)}{tier}" if name else strength_score_to_rank(raw_strength,chinese=True) if raw_strength is not None else "段位未知"
        level=rank_info_to_icon_level(rank_info)
        icon = f"rank_flat/{level}_pure.png" if level else None
    label = rank_name_cn("Unranked") if unranked else display_rank_label(label)
    font=_load_font(font_size or (12 if size<=18 else 14))
    if align_right:
        # ``x`` is the right edge; the icon sits against the measured label.
        x-=_text_size(draw,label,font)[0]+size+C.RANK_SHIFT
    if icon:
        _paste_summary_asset(canvas,icon,(x,y,size,size),trim=True)
    draw.text((x+size+3,y+(size-_text_size(draw,label,font)[1])/2-1 if align_right else y+2),label,font=font,fill=C.RANK_TEXT)


def _performance_style(entry):
    if not entry:
        return "—", (90,109,133)
    grade = entry.get("grade", _award_grade(entry.get("match_score", entry.get("score"))))
    return grade, C.GRADE_COLORS.get(grade, C.FAINT)


def _human_ratio(entries):
    valid = {_award_key(entry): entry["score"] for entry in entries
             if not entry.get("provisional") and entry.get("score") is not None}
    return sum(_award_grade(score) in ("S", "A", "B") for score in valid.values()), len(valid)


def _draw_human_glyph(draw, x, y, size, color):
    head = size * .3
    cx = x + size / 2
    draw.ellipse((cx - head, y + 1, cx + head, y + 1 + head * 2), fill=color)
    draw.rounded_rectangle((x + size * .12, y + size * .64, x + size * .88, y + size), radius=size * .17, fill=color)


def _draw_bot_glyph(draw, x, y, size, color):
    cx = x + size / 2
    draw.line((cx, y + 1, cx, y + size * .24), fill=color, width=2)
    draw.ellipse((cx - 3, y - 1, cx + 3, y + 5), fill=color)
    draw.rounded_rectangle((x + size * .08, y + size * .24, x + size * .92, y + size), radius=size * .16, fill=color)
    eye = size * .09
    for ex in (x + size * .33, x + size * .67):
        draw.ellipse((ex - eye, y + size * .5 - eye, ex + eye, y + size * .5 + eye), fill=(14, 20, 30))
    draw.rounded_rectangle((x + size * .3, y + size * .74, x + size * .7, y + size * .83), radius=1, fill=(14, 20, 30))


def _omnic_for_share(bot_share):
    return next(hero for limit, hero in OMNIC_BOT_TIERS if bot_share < limit)


async def _draw_omnic_portrait(canvas, draw, bot_share, x, y, size):
    image = await _load_summary_image(_hero_icon_url(_omnic_for_share(bot_share)))
    if not image:
        _draw_bot_glyph(draw, x + 5, y + 5, size - 10, C.BOT)
        return
    draw.ellipse((x - 2, y - 2, x + size + 1, y + size + 1), fill=tinted(C.BOT, .35), outline=C.BOT, width=2)
    canvas.paste(portrait_backdrop(_cover_fit(image, (size, size))), (x, y), _rounded_mask((size, size), size // 2))


async def _draw_human_ratio(canvas, draw, entries, total, x, y, w):
    human, count = _human_ratio(entries)
    draw.text((x,y), "你是人类吗？", font=_load_font(17,bold=True), fill=C.INK)
    coverage = f"有效 {count}/{total} 场"
    draw.text((x+w,y+4),coverage,font=_load_font(12),fill=C.MUTED,anchor="ra")
    top,height=y+28,60
    center=top+height//2
    draw.rounded_rectangle((x,top,x+w,top+height),radius=RADIUS_TILE,fill=C.SURFACE_SUNKEN,outline=C.STROKE,width=1)
    human_color=C.HUMAN if count else C.FAINT
    bot_color=C.BOT if count else C.FAINT
    _draw_human_glyph(draw,x+16,center-17,34,human_color)
    if count:
        await _draw_omnic_portrait(canvas,draw,1-human/count,x+w-58,center-22,44)
    else:
        _draw_bot_glyph(draw,x+w-50,center-17,34,bot_color)
    side=190
    draw.text((x+60,center-19),"人类",font=_load_font(12),fill=C.MUTED)
    draw.text((x+w-68,center-19),"人机",font=_load_font(12),fill=C.MUTED,anchor="ra")
    if count:
        left=f"{human/count:.1%}"
        right=f"{1-human/count:.1%}"
    else:
        left,right="—","—"
    value_font=_load_font(22,bold=True)
    draw.text((x+60,center-3),left,font=value_font,fill=C.HUMAN_TEXT if count else C.FAINT)
    draw.text((x+w-68,center-3),right,font=value_font,fill=C.BOT_TEXT if count else C.FAINT,anchor="ra")
    bar_x,bar_w=x+side,w-side*2
    bar_h=24
    bar_y=center-bar_h//2
    if not count:
        draw.rounded_rectangle((bar_x,bar_y,bar_x+bar_w,bar_y+bar_h),radius=7,fill=with_alpha(C.INK,24))
        return
    # Both sides brighten toward the seam, so contrast peaks at the transition.
    seam=round(bar_w*human/count)
    bar=Image.new("RGB",(bar_w,bar_h))
    if seam>0:
        bar.paste(horizontal_gradient((seam,bar_h),C.HUMAN_DEEP,C.HUMAN),(0,0))
    if seam<bar_w:
        bar.paste(horizontal_gradient((bar_w-seam,bar_h),C.BOT,C.BOT_DEEP),(seam,0))
    step=bar_w/count
    if step>=6:
        pen=ImageDraw.Draw(bar)
        for index in range(1,count):
            notch=round(index*step)
            pen.rectangle((notch-1,0,notch,bar_h),fill=C.NOTCH)
    draw.canvas.paste(bar,(bar_x,bar_y),_rounded_mask(bar.size,7))
    if 0<human<count:
        seam_x=bar_x+seam
        draw.rounded_rectangle((seam_x-7,center-25,seam_x+7,center+25),radius=7,fill=with_alpha(C.SEAM,C.SEAM_GLOW[0]))
        draw.rounded_rectangle((seam_x-4,center-25,seam_x+4,center+25),radius=4,fill=with_alpha(C.SEAM,C.SEAM_GLOW[1]))
        draw.rounded_rectangle((seam_x-2,center-25,seam_x+1,center+25),radius=2,fill=C.SEAM)


def _draw_period_strength(draw, samples, right, center):
    if not samples:
        return
    own = sum(value for value, _ in samples) / len(samples)
    imbalance = sum(abs(value - 50) for value, _ in samples) / len(samples)
    shown = round(own, 1)
    font = _load_font(13, bold=True)
    parts = [
        ("对局强度", C.MUTED, _load_font(13)),
        (f"我方 {shown:.1f}%", C.WIN, font),
        (":", C.FAINT, font),
        (f"{100 - shown:.1f}% 敌方", C.LOSS, font),
        (strength_label(own, imbalance), C.TEXT, font),
    ]
    widths = [_text_size(draw, text, face)[0] for text, _, face in parts]
    gaps = (14, 7, 7, 14, 0)
    left = right - sum(widths) - sum(gaps) - 20
    draw.rounded_rectangle((left, center - 13, right, center + 13), radius=6,
                           fill=C.SURFACE_SUNKEN, outline=C.STROKE)
    x = left + 10
    for (text, color, face), width, gap in zip(parts, widths, gaps):
        draw.text((x, center), text, font=face, fill=color, anchor="lm")
        x += width + gap


def _daily_result_series(matches):
    daily = {}
    seen = set()
    for match in matches:
        key = str(match.get("matchId") or match.get("beginTs") or "")
        ts = _num(match.get("beginTs"))
        if key in seen or ts <= 0:
            continue
        seen.add(key)
        day = datetime.datetime.fromtimestamp(ts/1000).date()
        values = daily.setdefault(day, [0,0,0])
        result = _int(match.get("matchRet"))
        values[0] += result == 1
        values[1] += result not in (0,1)
        values[2] += 1
    net_wins = 0
    rows = []
    if not daily:
        return rows
    day = min(daily)
    while day <= max(daily):
        win, loss, played = daily.get(day, [0,0,0])
        net_wins += win - loss
        rows.append((day,win,loss,net_wins))
        day += datetime.timedelta(days=1)
    return rows


def _draw_daily_results(draw, matches, x, y, w, h):
    rows = _daily_result_series(matches)
    draw.text((x,y),"每日胜负",font=_load_font(17,bold=True),fill=C.INK)
    legend_font=_load_font(12)
    cursor=x+w
    for label,color,line in (("累计净胜场",C.DRAW,True),("负",C.LOSS,False),("胜",C.WIN,False)):
        cursor-=_text_size(draw,label,legend_font)[0]
        draw.text((cursor,y+4),label,font=legend_font,fill=color)
        if line:
            cursor-=22
            draw.line((cursor,y+11,cursor+16,y+11),fill=color,width=2)
        else:
            cursor-=16
            draw.rounded_rectangle((cursor,y+6,cursor+10,y+16),radius=2,fill=color)
        cursor-=14
    if not rows:
        draw.text((x,y+50),"暂无数据",font=_load_font(14),fill=C.FAINT)
        return
    left,right=x+30,x+w-30
    step=(right-left)/len(rows)
    scale_font=_load_font(10)

    # Net total and daily counts have different ranges, so each gets its own panel.
    net_top=y+36
    net_h=int((h-36-24)*.46)
    net_bottom=net_top+net_h
    bars_top=net_bottom+16
    bars_bottom=y+h-22
    if preview_regions.get() is not None:
        by_day = _preview_days(matches)
        for i, (day, _, _, _) in enumerate(rows):
            _preview_record((left+i*step, net_top, left+(i+1)*step, bars_bottom), day.isoformat(), by_day[day])
    nets=[row[3] for row in rows]
    high,low=max(0,max(nets)),min(0,min(nets))
    span=max(1,high-low)
    net_zero=net_top+net_h*high/span
    points=[(left+(i+.5)*step,net_top+net_h*(high-net)/span) for i,net in enumerate(nets)]
    if len(points)>1:
        first_x,last_x=points[0][0],points[-1][0]
        draw.polygon([(first_x,net_zero),*[(px,min(py,net_zero)) for px,py in points],(last_x,net_zero)],fill=with_alpha(C.WIN,64))
        draw.polygon([(first_x,net_zero),*[(px,max(py,net_zero)) for px,py in points],(last_x,net_zero)],fill=with_alpha(C.LOSS,64))
    draw.line((left,net_zero,right,net_zero),fill=(*C.INK,46),width=1)
    draw.text((left-6,net_zero),"0",font=scale_font,fill=C.MUTED,anchor="rm")
    if high>0:
        draw.text((left-6,net_top),f"+{high}",font=scale_font,fill=C.WIN,anchor="rm")
    if low<0:
        draw.text((left-6,net_bottom),str(low),font=scale_font,fill=C.LOSS,anchor="rm")
    if len(points)>1:
        draw.line(points,fill=C.DRAW,width=2)
    end_x,end_y=points[-1]
    draw.ellipse((end_x-4,end_y-4,end_x+4,end_y+4),fill=C.DRAW)
    draw.text((end_x+8,end_y),f"{nets[-1]:+d}",font=_load_font(13,bold=True),fill=C.DRAW,anchor="lm")

    peak=max(1,max(max(row[1],row[2]) for row in rows))
    center=(bars_top+bars_bottom)/2
    half=(bars_bottom-bars_top)/2
    for i,(day,win,loss,net_wins) in enumerate(rows):
        cx=left+(i+.5)*step
        bw=max(1,step*.68)
        if win:
            height = max(2,half*win/peak)
            draw.rounded_rectangle((cx-bw/2,center-height,cx+bw/2,center-1),
                                   radius=min(3,bw/2,height/2),fill=C.WIN)
        if loss:
            height = max(2,half*loss/peak)
            draw.rounded_rectangle((cx-bw/2,center+1,cx+bw/2,center+height),
                                   radius=min(3,bw/2,height/2),fill=C.LOSS)
    draw.line((left,center,right,center),fill=(*C.INK,46),width=1)
    draw.text((left-6,bars_top),str(peak),font=scale_font,fill=C.WIN,anchor="rm")
    draw.text((left-6,bars_bottom),str(peak),font=scale_font,fill=C.LOSS,anchor="rm")

    ticks=sorted({round(part*(len(rows)-1)/4) for part in range(5)})
    for i in ticks:
        tick_x=left+(i+.5)*step
        draw.line((tick_x,net_top,tick_x,bars_bottom),fill=C.HAIRLINE,width=1)
        draw.text((tick_x,bars_bottom+8),f"{rows[i][0]:%m/%d}",font=scale_font,fill=C.FAINT,anchor="ma")


def _timeline_runs(matches):
    """Group consecutive results, breaking on the same outcomes as the streak summary."""
    runs=[]
    for index,match in enumerate(matches):
        ret=_int(match.get("matchRet"))
        state=1 if ret==1 else -1 if ret==-1 else 0
        if runs and state and runs[-1]["state"]==state:
            runs[-1]["count"]+=1
        else:
            runs.append({"state":state,"start":index,"count":1})
    return runs


def _draw_streak_ribbons(draw,matches,x,y):
    pitch_x=TIMELINE_TILE_W+TIMELINE_GAP
    pitch_y=TIMELINE_TILE_H+TIMELINE_GAP+TIMELINE_RIBBON_H
    radius=9
    for run in _timeline_runs(matches):
        color={1:C.WIN,-1:C.LOSS}.get(run["state"],C.DRAW)
        index,remaining=run["start"],run["count"]
        streak=remaining>=2
        while remaining:
            row,col=divmod(index,TIMELINE_COLUMNS)
            span=min(remaining,TIMELINE_COLUMNS-col)
            left=x+col*pitch_x
            right=left+span*TIMELINE_TILE_W+(span-1)*TIMELINE_GAP-1
            top=y+row*pitch_y+TIMELINE_TILE_H+6
            if streak:
                draw.rounded_rectangle((left,top,right,top+18),radius=radius,fill=color)
                # Square ends mark a streak that carries over a row break.
                if index>run["start"]:
                    draw.rectangle((left,top,left+radius,top+18),fill=color)
                if remaining>span:
                    draw.rectangle((right-radius,top,right,top+18),fill=color)
                if index==run["start"]:
                    label=f'{run["count"]}{"连胜" if run["state"]==1 else "连败"}'
                    draw.text((left+12,top+9),label,font=_load_font(13,bold=True),fill=C.STREAK_TEXT,anchor="lm")
            else:
                draw.rounded_rectangle((left+4,top+7,right-4,top+11),radius=2,fill=with_alpha(color,120))
            index+=span
            remaining-=span


async def _draw_match_timeline(canvas,draw,box,matches,streak_text,awards=None,strength_samples=()):
    x,y,right,bottom=box
    _card(draw,box,"对局时间线")
    draw.text((x+448,y+22), "* 尽力局", font=_load_font(13, bold=True), fill=C.DRAW)
    _draw_mode_badge(draw,right-176,y+19,{"gameMode":"QuickPlay"},canvas=canvas)
    _draw_mode_badge(draw,right-92,y+19,{"gameMode":"Sport"},canvas=canvas)
    for i,(label,color) in enumerate(C.GRADE_COLORS.items()):
        xx=x+210+i*44
        draw.rounded_rectangle((xx,y+24,xx+14,y+38),radius=4,outline=color,width=2)
        draw.text((xx+20,y+22),label,font=_load_font(13),fill=C.MUTED)
    awards=awards or {}
    evaluated={_award_key(r):r for r in awards.get("evaluated",[])}
    standouts=standout_match_keys(evaluated.values())
    records={_award_key(r):r for r in awards.get("records",[])}
    for i,match in enumerate(matches):
        row,col=divmod(i,TIMELINE_COLUMNS)
        left,top=x+24+col*(TIMELINE_TILE_W+TIMELINE_GAP),y+64+row*(TIMELINE_TILE_H+TIMELINE_GAP+TIMELINE_RIBBON_H)
        tile_right,tile_bottom=left+TIMELINE_TILE_W-1,top+TIMELINE_TILE_H-1
        key=str(match.get("matchId") or match.get("beginTs") or "")
        entry=evaluated.get(key)
        record=records.get(key) or entry or {}
        label,border=_performance_style(entry)
        result,color=_result_color(match.get("matchRet"))
        tile_box=(left,top,tile_right,tile_bottom)
        if key in standouts:
            _draw_rainbow_glow(draw, tile_box, radius=RADIUS_TILE)
        draw.rounded_rectangle((left,top,tile_right,tile_bottom),radius=RADIUS_TILE,fill=tinted(color,C.TILE_TINT))
        await _paste_remote_cover(canvas,(left+3,top+3,tile_right-2,top+76),_map_icon_url(match.get("mapGuid")),radius=8,tint=C.TILE_COVER_TINT)
        hero=record.get("hero_guid") or match.get("heroGuid")
        await _paste_summary_hero(canvas,draw,hero,(left+9,top+36,36,36))
        dt=datetime.datetime.fromtimestamp(_num(match.get("beginTs"))/1000)
        draw.rounded_rectangle((left+8,top+8,left+60,top+31),radius=RADIUS_CHIP,fill=C.CHIP)
        draw.text((left+34,top+19),f'{dt:%H:%M}',font=_load_font(15,bold=True),fill=C.CHIP_TEXT,anchor="mm")
        _draw_mode_badge(draw,tile_right-32,top+8,match,compact=True,canvas=canvas)
        draw.rounded_rectangle((tile_right-61,top+45,tile_right-8,top+71),radius=RADIUS_CHIP,fill=C.CHIP)
        _draw_summary_role(canvas,draw,record.get("role") or _role_label(hero),tile_right-30,top+49,18,on_chip=True)
        draw_subrole_badge(canvas, hero, tile_right-57, top+48, 20)
        name=_truncate_to_width(draw,_map_name(match.get("mapGuid")),_load_font(13),TIMELINE_TILE_W-40)
        draw_map_mode_icon(canvas, match.get("mapGuid"), left+8, top+82, 18)
        draw.text((left+30,top+83),name,font=_load_font(13),fill=C.TEXT)
        draw.text((left+10,top+105),result,font=_load_font(15,bold=True),fill=color)
        counts = record.get("kda", {})
        values = [counts.get(key) if counts.get(key) is not None else match.get(key)
                  for key in KDA_FIELDS]
        if preview_regions.get() is not None:
            fields = {"开始时间": _int(match.get("beginTs")) // 1000,
                      "模式": mode_label(match), "英雄": _hero_name(hero)}
            if entry:
                fields.update({"评级": label,
                               "尽力局": "是" if entry.get("effort") else "否",
                               "数据": "仅供参考" if entry.get("provisional") else "完整"})
            if any(v is not None for v in values):
                fields["击杀 / 助攻 / 死亡"] = " / ".join(str(_int(v)) if v is not None else "–" for v in values)
            if match.get("matchId"):
                fields["对局编号"] = str(match["matchId"])
            _preview_region(tile_box, f"{_map_name(match.get('mapGuid'))} · {result}", fields)
        if any(value is not None for value in values):
            kda = "/".join(str(_int(value)) if value is not None else "–" for value in values)
            kda_x = left + 14 + _text_size(draw, result, _load_font(15,bold=True))[0]
            font = _fit_text_font(draw, kda, tile_right-32-kda_x, 14, 8, bold=False)
            draw.text((kda_x,top+106),kda,font=font,fill=C.TEXT)
        draw.text((tile_right-10,top+102),label,font=draw.numeric_font(24) or _load_font(20,bold=True),fill=border,anchor="ra")
        if entry and entry.get("effort"):
            draw.text((tile_right-8, top+99), "*", font=draw.numeric_font(15) or _load_font(13, bold=True),
                      fill=C.DRAW, anchor="mt")
        elif entry and entry.get("provisional"):
            draw.rounded_rectangle((left+65, top+8, left+102, top+31), radius=RADIUS_CHIP, fill=C.CHIP)
            draw.text((left+84, top+19), "参考", font=_load_font(11), fill=C.CHIP_TEXT, anchor="mm")
        draw.text((left+10,top+133),f'{dt:%m/%d}',font=_load_font(12),fill=C.MUTED)
        if _is_comp(match):
            _draw_summary_rank(
                canvas, draw, record.get("rank_info") or match.get("rankInfo"),
                tile_right-9, top+123, 28, font_size=15, align_right=True, stadium=_is_fight(match),
            )
        if key in standouts:
            _draw_rainbow_border(draw, tile_box, radius=RADIUS_TILE, width=3)
        else:
            draw.rounded_rectangle(tile_box,radius=RADIUS_TILE,outline=with_alpha(border,235 if entry else 90),width=2 if entry else 1)
    _draw_streak_ribbons(draw,matches,x+24,y+64)
    draw.text((x+24,bottom-126),streak_text,font=_load_font(13),fill=C.MUTED)

    _draw_period_strength(draw, strength_samples, right - 24, bottom - 118)
    await _draw_human_ratio(canvas, draw, list(evaluated.values()), len(matches), x+24, bottom-102, right-x-48)


async def _paste_remote_cover(canvas, box, url, radius=8, tint=(8, 12, 20, 125), scrim=None):
    x1, y1, x2, y2 = box
    width = int(x2 - x1)
    height = int(y2 - y1)
    cache_key = (str(url or "").strip(), width, height, int(radius), tuple(tint or ()), tuple(scrim or ()), C.NAME)
    cached_cover = _get_cached_summary_cover_copy(cache_key)
    if cached_cover is not None:
        canvas.paste(cached_cover, (x1, y1), _rounded_mask(cached_cover.size, radius))
        return True

    image = await _load_summary_image(url)
    if not image:
        return False
    image = _cover_fit(image, (width, height))
    if tint:
        image = Image.alpha_composite(image, Image.new("RGBA", image.size, tint))
    if scrim:
        image = Image.alpha_composite(image, horizontal_scrim(image.size, scrim))
    _put_summary_cover_cache(cache_key, image)
    canvas.paste(image, (x1, y1), _rounded_mask(image.size, radius))
    return True


async def _draw_teammate_spotlight(draw, canvas, box, title, entries, color, is_worst=False):
    x1, y1, x2, y2 = box
    draw.rounded_rectangle(box, radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN, outline=with_alpha(color, 90), width=1)
    draw.text((x1 + 14, y1 + 11), title, font=_load_font(15, bold=True), fill=color)

    if is_worst and entries and all(_num(entry.get("kda")) > 1.0 for entry in entries):
        draw.text(((x1 + x2) / 2, (y1 + 34 + y2) / 2), "队友都挺能打", font=_load_font(15, bold=True), fill=C.WIN, anchor="mm")
        return
    if not entries:
        draw.text((x1 + 14, y1 + 52), "暂无记录", font=_load_font(14), fill=C.FAINT)
        return

    for idx, entry in enumerate(entries[:3]):
        row_y = y1 + 42 + idx * 48
        if preview_regions.get() is not None:
            _preview_region((x1, row_y, x2, row_y + 42), entry["name"], {"地图": _map_name(entry.get("mapGuid"))}, match_id=entry.get("match_id"))
        hero_icon = await _load_summary_image(_hero_icon_url(entry.get("heroGuid")))
        if hero_icon:
            hero_icon = _cover_fit(hero_icon, (34, 34))
            _paste_hero_icon(canvas, draw, hero_icon, x1 + 12, row_y + 4, 34)
        else:
            draw.ellipse((x1 + 12, row_y + 4, x1 + 46, row_y + 38), fill=C.SURFACE_RAISED)

        name_font = _load_font(14, bold=True)
        risk_font = _load_font(8, bold=True)
        risk_width, risk_height, _ = measure_risk_status_badge(
            draw,
            entry.get("risk_status"),
            font=risk_font,
            compact=True,
            padding_x=4,
            padding_y=2,
            max_width=90,
        )
        name_max_width = max(92, x2 - x1 - 68 - risk_width - (6 if risk_width else 0))
        name_text = _truncate_to_width(draw, entry.get("name"), name_font, name_max_width)
        draw.text((x1 + 54, row_y + 2), name_text, font=name_font, fill=C.INK)
        if risk_width:
            name_width = _text_size(draw, name_text, name_font)[0]
            draw_risk_status_badge(
                draw,
                x1 + 54 + name_width + 6,
                row_y + 2 + max(0, int((20 - risk_height) / 2)),
                entry.get("risk_status"),
                font=risk_font,
                compact=True,
                padding_x=4,
                padding_y=2,
                max_width=90,
            )

        kda_text = f"KDA {_num(entry.get('kda')):.2f}"
        kda_font = _load_font(13, bold=True)
        kda_w = _text_size(draw, kda_text, kda_font)[0]
        map_text = _truncate_to_width(draw, _map_name(entry.get("mapGuid")), _load_font(12), max(60, x2 - x1 - 92 - kda_w))
        draw.text((x2 - 14, row_y + 23), kda_text, font=kda_font, fill=C.DRAW, anchor="ra")
        draw_map_mode_icon(canvas, entry.get("mapGuid"), x1 + 53, row_y + 23, 16)
        draw.text((x1 + 72, row_y + 23), map_text, font=_load_font(12), fill=C.MUTED)


def _draw_champion_crown(draw, x, y, color):
    draw.polygon(
        [(x, y + 4), (x + 5, y + 8), (x + 10, y), (x + 15, y + 8), (x + 20, y + 4),
         (x + 17, y + 14), (x + 3, y + 14)],
        fill=color,
    )
    draw.rounded_rectangle((x + 3, y + 16, x + 17, y + 18), radius=1, fill=color)


def _champion_tag_columns(squad):
    return 2 if len(squad["lineup"]) in (2, 4) else 3


async def _draw_champion_strip(canvas, draw, squad, x, y, w, h):
    color = C.DRAW
    box = (x, y, x + w - 1, y + h - 1)
    _draw_rainbow_glow(draw, box, radius=RADIUS_TILE)
    draw.rounded_rectangle(box, radius=RADIUS_TILE, fill=tinted(color, .08))
    _draw_rainbow_border(draw, box, radius=RADIUS_TILE, width=3)
    _draw_champion_crown(draw, x + 12, y + 10, color)
    draw.text((x + 40, y + 19), "冠军小队", font=_load_font(17, bold=True), fill=color, anchor="lm")
    draw.text((x + w - 14, y + 19), f'{squad["game_count"]} 场',
              font=_load_font(15, bold=True), fill=color, anchor="rm")

    columns = _champion_tag_columns(squad)
    gap = 8
    tag_w = (w - 24 - gap * (columns - 1)) // columns
    for index, player in enumerate(squad["lineup"]):
        row, column = divmod(index, columns)
        left, top = x + 12 + column * (tag_w + gap), y + 35 + row * 46
        draw.rounded_rectangle((left, top, left + tag_w - 1, top + 38), radius=RADIUS_CHIP,
                               fill=C.SURFACE_RAISED, outline=with_alpha(color, 115), width=1)
        draw.polygon([(left + 2, top + 8), (left + 5, top + 5), (left + 5, top + 33),
                      (left + 2, top + 30)], fill=color)
        avatar = await _load_summary_image(player["avatar"])
        if avatar is not None:
            canvas.paste(_cover_fit(avatar, (28, 28)), (left + 10, top + 5), _rounded_mask((28, 28), 5))
        else:
            await _paste_summary_hero(canvas, draw, player["hero"], (left + 10, top + 5, 28, 28))
        name_width = tag_w - 58
        name_font = _fit_text_font(draw, player["name"], name_width, 16, 12, bold=True)
        name = _truncate_to_width(draw, player["name"], name_font, name_width)
        draw.text((left + 46, top + 19), name, font=name_font, fill=C.INK, anchor="lm")


async def _draw_champion_match(canvas, draw, box, squad):
    x, y, right, bottom = box
    _card(draw, box, "冠军小队")
    if preview_regions.get() is not None:
        _preview_region(box, "冠军小队", {"地图": _map_name(squad["map_guid"])}, matches=[squad["match"]])
    _draw_champion_crown(draw, x + 147, y + 21, C.DRAW)
    banner = (x + 16, y + 58, right - 16, y + 196)
    if not await _paste_remote_cover(canvas, banner, _map_icon_url(squad["map_guid"]),
                                     radius=RADIUS_TILE, tint=None, scrim=C.AWARD_SCRIM):
        draw.rounded_rectangle(banner, radius=RADIUS_TILE, fill=C.SURFACE_RAISED)

    for index, player in enumerate(squad["lineup"]):
        left = x + 32 + index * 57
        await _paste_summary_hero(canvas, draw, player["hero"], (left, y + 75, 48, 48))
        draw.rounded_rectangle((left - 1, y + 74, left + 48, y + 123), radius=9,
                               outline=with_alpha(C.DRAW, 190), width=1)
    _draw_mode_badge(draw, right - 112, y + 73, squad["match"], canvas=canvas)
    draw_map_mode_icon(canvas, squad["map_guid"], x + 32, y + 144, 21)
    map_font = _load_font(20, bold=True)
    map_name = _truncate_to_width(draw, _map_name(squad["map_guid"]), map_font, right - x - 266)
    draw.text((x + 60, y + 154), map_name, font=map_font, fill=C.INK, anchor="lm")
    date_text = f'{datetime.datetime.fromtimestamp(squad["timestamp"] / 1000):%m-%d %H:%M} · ' if squad["timestamp"] else ""
    result, result_color = _result_color(1)
    draw.text((right - 32, y + 155), f'{date_text}{_fmt_time(squad["seconds"])} · {result}',
              font=_load_font(15, bold=True), fill=result_color, anchor="rm")

    grid_y, gap = y + 212, 10
    tile_w = (right - x - 48 - gap) // 2
    rows = ceil(len(squad["team"]) / 2)
    tile_h = min(94, (bottom - grid_y - 20 - gap * (rows - 1)) // rows)
    for index, player in enumerate(squad["team"]):
        row, column = divmod(index, 2)
        left, top = x + 24 + column * (tile_w + gap), grid_y + row * (tile_h + gap)
        color = C.DRAW if player["member"] else C.MUTED
        draw.rounded_rectangle((left, top, left + tile_w, top + tile_h), radius=RADIUS_TILE,
                               fill=C.SURFACE_SUNKEN, outline=with_alpha(color, 115), width=1)
        center = top + tile_h // 2
        await _paste_summary_hero(canvas, draw, player["hero"], (left + 10, center - 20, 40, 40))
        name_width = tile_w - 130
        font = _fit_text_font(draw, player["name"], name_width, 16, 12, bold=True)
        name = _truncate_to_width(draw, player["name"], font, name_width)
        draw.text((left + 60, center - 9), name, font=font, fill=C.INK, anchor="lm")
        kills, assists, deaths = player["kda"]
        counts = " / ".join("—" if value is None else f"{value:g}" for value in player["kda"])
        ratio = f"{(kills + assists) / max(1, deaths):.2f}" if None not in player["kda"] else "—"
        draw.text((left + 60, center + 12), counts, font=_load_font(13), fill=C.MUTED, anchor="lm")
        draw.text((left + tile_w - 12, center - 8), ratio, font=_load_font(22, bold=True), fill=color, anchor="rm")
        draw.text((left + tile_w - 12, center + 12), "KDA", font=_load_font(11), fill=C.MUTED, anchor="rm")


def _draw_party_summary(draw, stats, x, y, w):
    party_names = {1: "单排", 2: "双排", 3: "三排", 4: "四排", 5: "五排"}
    draw.text((x, y), "队伍人数", font=_load_font(14, bold=True), fill=C.ACCENT)
    max_party = max(stats["party"].values() or [1])
    gap = 12
    cell_w = (w - gap * 4) / 5
    for idx, size in enumerate(range(1, 6)):
        total = stats["party"][size]
        wins = stats["party_wins"][size]
        cell_x = x + idx * (cell_w + gap)
        if total and preview_regions.get() is not None:
            _preview_record((cell_x, y + 20, cell_x + cell_w, y + 56), party_names[size],
                            stats.get("preview_parties", {}).get(size))
        draw.text((cell_x, y + 24), f"{party_names[size]} {total}场", font=_load_font(12), fill=C.TEXT if total else C.FAINT)
        _draw_bar(draw, cell_x, y + 46, cell_w, 6, total / max_party if total else 0, C.ACCENT)
        if total:
            draw.text((cell_x + cell_w, y + 24), _fmt_pct(wins, total), font=_load_font(12), fill=_summary_winrate_color(total, wins), anchor="ra")


def _draw_teammate_fun_awards(draw, stats, x, y, w):
    awards = _teammate_fun_awards(stats)
    if not awards:
        return
    draw.text((x, y), "一些奇怪的金牌", font=_load_font(14, bold=True), fill=C.ACCENT)
    selection_text = f"本次精选 {len(awards)} 项"
    draw.text((x + w, y + 2), selection_text, font=_load_font(11), fill=C.MUTED, anchor="ra")

    cell_gap = 8
    cell_w = int((w - cell_gap) / 2)
    cell_h = 64
    start_y = y + 24
    kind_color = {"好友": C.WIN, "路人": C.INFO}

    for idx, award in enumerate(awards):
        col = idx % 2
        row = idx // 2
        x1 = int(x + col * (cell_w + cell_gap))
        y1 = int(start_y + row * 72)
        x2 = x1 + cell_w
        y2 = y1 + cell_h
        draw.rounded_rectangle((x1, y1, x2, y2), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN, outline=C.STROKE, width=1)
        if preview_regions.get() is not None:
            contacts = stats["friends" if award["kind"] == "好友" else "stranger_details"]
            _preview_region((x1, y1, x2, y2), award["title"], {"玩家": award["name"]},
                            matches=contacts.get(award["name"], {}).get("preview_matches", ()))
        kind_w = _text_size(draw, award["kind"], _load_font(10, bold=True))[0]
        badge_x2 = x2 - 10
        badge_x1 = badge_x2 - kind_w - 12
        title = _truncate_to_width(draw, award["title"], _load_font(14, bold=True), badge_x1 - x1 - 18)
        draw.text((x1 + 12, y1 + 7), title, font=_load_font(14, bold=True), fill=C.INK)
        color = kind_color.get(award["kind"], C.INFO)
        draw.rounded_rectangle((badge_x1, y1 + 8, badge_x2, y1 + 24), radius=4, fill=tinted(color, .3))
        draw.text(((badge_x1 + badge_x2) / 2, y1 + 16), award["kind"], font=_load_font(10, bold=True), fill=color, anchor="mm")
        draw.text((x1 + 12, y1 + 27), _truncate_to_width(draw, award["name"], _load_font(13, bold=True), cell_w - 22), font=_load_font(13, bold=True), fill=C.TEXT)
        value = _truncate_to_width(draw, award["value"], _load_font(11), cell_w - 22)
        draw.text((x1 + 12, y1 + 46), value, font=_load_font(11), fill=C.MUTED)


POPULARITY_COLUMNS = 22
POPULARITY_LABEL_LIMIT = 14
POPULARITY_HEIGHT = 186


def _draw_hero_popularity(canvas, draw, x, y, width, rows):
    draw.line((x, y, x + width, y), fill=C.STROKE)
    draw.text((x, y + 20), "英雄热度", font=_load_font(18, bold=True), fill=C.INK, anchor="lm")
    peak = rows[0][1]
    columns = min(POPULARITY_COLUMNS, max(12, len(rows)))
    pitch = min(width / columns, (width - 34) / (columns - 1))
    start = x + (width - pitch * (columns - 1)) / 2
    half_bar = min(13, int((pitch - 5) / 2))
    base = y + 112
    draw.line((x, base, x + width, base), fill=C.STROKE)
    total = sum(count for _, count in rows) if preview_regions.get() is not None else 0
    rank = 1
    for index, (hero, count) in enumerate(rows[:POPULARITY_COLUMNS]):
        cx = round(start + index * pitch)
        color = _hero_ring_color(_role_label(hero))
        top = base - max(3, round(58 * count / peak))
        draw.rounded_rectangle((cx - half_bar, top, cx + half_bar, base - 1), radius=3, fill=color)
        draw.text((cx, top - 10), str(count), font=_load_font(14, bold=True), fill=C.INK, anchor="mm")
        portrait = _local_hero_portrait(hero)
        name = _hero_name(hero)
        if name == "Unknown Hero":
            name = "未知英雄"
        if total:
            if index and count != rows[index - 1][1]:
                rank = index + 1
            left = max(x, round(start + (index - .5) * pitch))
            right = min(x + width, round(start + (index + .5) * pitch))
            bottom = base + (42 if columns > POPULARITY_LABEL_LIMIT else 62)
            _preview_region((left, y + 34, right, bottom), name, {
                "职责": _role_cn(hero),
                "热度排名": f"第 {rank} 名",
                "双方出场人次": f"{count} / {total}",
                "人次占比": _fmt_pct(count, total),
            })
        if portrait is not None:
            _paste_hero_icon(canvas, draw, _cover_fit(portrait, (32, 32)), cx - 16, base + 7, 32)
        else:
            draw.ellipse((cx - 16, base + 7, cx + 16, base + 39), fill=tinted(color, .3))
            draw.text((cx, base + 23), name[0], font=_load_font(15, bold=True), fill=C.INK, anchor="mm")
        if columns > POPULARITY_LABEL_LIMIT:
            continue
        for size in (12, 11, 10, 9):
            font = _load_font(size)
            if _text_size(draw, name, font)[0] <= pitch - 3:
                break
        draw.text((cx, base + 52), _truncate_to_width(draw, name, font, pitch - 3),
                  font=font, fill=C.TEXT, anchor="mm")


@themed
async def _render_period_image(
    stats,
    resolved_target,
    matches,
    detail_pairs,
    title_text,
    all_matches=None,
    quick_dist_data=None,
    match_awards=None,
    render_stage_log=None,
    *,
    theme="auto",
):
    def _render_step(stage, extra=None):
        next_step = {
            "ASSET_PREFETCH_DONE": "正在绘制总结背景",
            "HEADER_DONE": "正在绘制英雄排行",
            "HERO_CARD_DONE": "正在绘制总体数据",
            "SUMMARY_STATS_DONE": "正在绘制地图足迹",
            "MAP_CARD_DONE": "正在绘制组队和对局表现",
            "MATCH_AWARDS_DONE": "正在绘制高光数据",
            "HIGHLIGHT_CARD_DONE": "正在绘制赛季统计和胜率晴雨表",
        }.get(stage)
        if next_step:
            report(next_step, 7)
        if not render_stage_log:
            return
        try:
            render_stage_log(stage, extra)
        except Exception:
            pass

    _render_step(
        "START",
        extra=(
            f"match_count={len(matches or [])}; "
            f"detail_count={len(detail_pairs or [])}; "
            f"all_match_count={len(all_matches or []) if isinstance(all_matches, list) else 0}"
        ),
    )
    party_summary_height = _party_summary_height(stats)
    teammate_spotlight_height = _teammate_spotlight_height(stats)
    teammate_awards_height = _teammate_awards_height(stats)
    full_id = str(resolved_target.get("full_id") or "Unknown Player").upper()
    display_name = full_id
    display_suffix = ""
    if "#" in full_id:
        display_name, suffix = full_id.split("#", 1)
        display_suffix = f"#{suffix}"
    visual_title_text = {
        "今日测试": "今日总结",
        "本周测试": "本周总结",
    }.get(title_text, title_text)
    contact_rows = _period_contact_rows(stats)
    period_keys = {_award_key({"match": match}) for match in matches}
    period_players = [
        (match, key, _resolve_me_player_detail(detail, resolved_target))
        for match, detail in detail_pairs
        if (key := _award_key({"match": match})) in period_keys
    ]
    if theme == "auto" and is_christmas():
        theme = "christmas"
    elif theme == "auto" and _mercy_only_period(visual_title_text, period_keys, period_players):
        theme = "mercy"
    if theme != "auto":
        enable_summary_theme(theme)
    mercy_theme = theme == "mercy"
    champion = _build_champion_squad(matches, detail_pairs, resolved_target) if visual_title_text == "今日总结" else None
    champion_height = 0
    if champion:
        champion_height = 36 + 46 * ceil(len(champion["lineup"]) / _champion_tag_columns(champion))
    period_scope_text = visual_title_text[:2]
    period_text = _period_range_text(matches)
    if visual_title_text == "区间总结":
        period_text = resolved_target.get("preview_range") or period_text
    elif visual_title_text == "当日总结" and matches:
        year = datetime.datetime.fromtimestamp(_num(matches[0].get("beginTs")) / 1000).year
        period_text = f"{year}-{period_text}"
    kda = (stats["total_kill"] + stats["total_assist"]) / max(stats["total_death"], 1)
    hero_win_rows = _counter_wins_by_guid(matches, "heroGuid")
    map_win_rows = stats["maps"]
    highlights = _build_period_highlights(detail_pairs, resolved_target)
    profile_tag = _build_period_profile_tag(stats, matches, highlights)
    state_text = _period_title_line(stats).replace("今日状态：", "", 1).strip()
    if state_text.endswith("。"):
        state_text = state_text[:-1]
    story_text = _build_period_story(matches, stats).replace("今日剧本：", "", 1).strip()
    if story_text.endswith("。"):
        story_text = story_text[:-1]
    streak_text = _build_streak_summary(matches).replace("连胜连败：", "", 1).strip()
    data_king_text = _build_data_king(detail_pairs, resolved_target)
    stat_highlights = _build_period_stat_highlights(detail_pairs, resolved_target)
    header_line = f"{state_text}，{story_text}。".strip("，")

    hero_rows_all = stats["heroes"].most_common()
    hero_top_rows = hero_rows_all[:5]
    popularity = stats.get("hero_popularity", Counter()).most_common()
    popularity_height = POPULARITY_HEIGHT if popularity else 0
    if len(popularity) > POPULARITY_LABEL_LIMIT:
        popularity_height -= 20
    period_perks = period_choices(
        ((key, player) for match, key, player in period_players if not _is_fight(match)), _canonical_hero_guid
    )
    other_heroes = hero_rows_all[5:]
    other_hero_rows = (len(other_heroes) + 2) // 3 if other_heroes else 0
    hero_other_height = 34 + other_hero_rows * 58 if other_heroes else 0

    width = 1400
    page_left, page_right = 40, 1360
    column_w, column_gap, section_gap = 650, 20, 20
    right_x = page_left + column_w + column_gap
    card_pad, card_head = 24, 62
    left_inner, left_end = page_left + card_pad, page_left + column_w - card_pad
    right_inner, right_end = right_x + card_pad, page_right - card_pad
    inner_w = column_w - card_pad * 2

    measure_draw = _summary_draw(Image.new("RGBA", (width, 320), (0, 0, 0, 0)))
    name_font = _load_battletag_font(44)
    title_font = _load_font(20)
    risk_badge_font = _load_font(16, bold=True)
    display_name = _truncate_to_width(measure_draw, display_name, name_font, 420)
    name_x = 200
    name_y = 58
    name_w, name_h = _text_size(measure_draw, display_name, name_font)
    appreciation = load_appreciation_icon(OW_CONFIG, resolved_target.get("appreciation_level"), 54)
    identity_end_x = name_x + name_w
    if appreciation is not None:
        appreciation_x = round(identity_end_x + 12)
        identity_end_x = appreciation_x + appreciation.width
    risk_badge_x = identity_end_x + 16
    risk_badge_max_width = max(96, min(250, 802 - risk_badge_x))
    risk_badge_width, risk_badge_height, _ = measure_risk_status_badge(
        measure_draw,
        resolved_target.get("risk_status"),
        font=risk_badge_font,
        compact=True,
        padding_x=9,
        padding_y=4,
        max_width=risk_badge_max_width,
    )
    risk_badge_y = name_y + max(0, int((name_h - risk_badge_height) / 2))
    if risk_badge_width:
        identity_end_x = risk_badge_x + risk_badge_width
    player_titles = _get_group_titles_safe(resolved_target.get("bnet_id"))
    badges_bottom = max(name_y + name_h, risk_badge_y + risk_badge_height)
    if player_titles:
        badge_center_y = name_y + 22 if identity_end_x <= 450 else name_y + 76
        badge_start_x = identity_end_x + 16 if badge_center_y == name_y + 22 else name_x
        _, _, title_badges_bottom = _draw_group_title_badges(
            measure_draw,
            player_titles,
            badge_start_x,
            badge_center_y,
            785,
            badge_height=34,
            badge_gap=10,
            max_badge_width=140,
            min_badge_width=64,
            padding_x=12,
            max_font_size=18,
            min_font_size=12,
            allow_wrap=True,
            wrap_start_x=name_x,
            row_gap=8,
        )
        badges_bottom = max(badges_bottom, title_badges_bottom)
    subtitle_y = max(110, int(badges_bottom) + 8)
    profile_y = subtitle_y + 32
    period_y = profile_y + 42
    header_line_y = period_y + 30
    header_top = 32
    header_bottom = max(262, header_line_y + 44)
    top_y1 = header_bottom + section_gap

    # The two columns stack independently, so a tall card never leaves its
    # neighbour empty. Remaining slack is absorbed by loosening row spacing.
    map_rows = sorted(stats["maps"].items(), key=lambda item: (item[1]["total"], item[1]["wins"]), reverse=True)
    sorted_matches = sorted(matches, key=lambda item: item.get("beginTs") or 0)
    stops = itinerary(_map_name(match.get("mapGuid")) for match in sorted_matches)
    route_h = inner_w // 2 if any(stops) else 0
    map_columns = 2 if len(map_rows) > 6 else 1
    map_lines = max(1, (len(map_rows) + map_columns - 1) // map_columns)
    highlight_rows_total = 5 + max(1, len(data_king_text))
    hero_lines = max(1, len(hero_top_rows))
    hero_base, map_base, highlight_base = 64, 52, 48

    stats_highlight_rows = (len(stat_highlights) + 2) // 3 if stat_highlights else 0
    stats_highlight_h = 32 + stats_highlight_rows * 108 if stat_highlights else 32
    metric_base, contact_base = 86, 30
    team_body_h = (
        28
        + (len(contact_rows) * contact_base if contact_rows else 40)
        + (champion_height + 12 if champion else 0)
        + (party_summary_height + 16 if party_summary_height else 0)
        + (teammate_spotlight_height + 16 if teammate_spotlight_height else 0)
        + (teammate_awards_height + 16 if teammate_awards_height else 0)
    )
    left_natural = (
        card_head + hero_lines * hero_base + hero_other_height + popularity_height + 18
        + section_gap + card_head + map_lines * map_base + route_h + 14
        + section_gap + card_head + highlight_rows_total * highlight_base + 14
    )
    right_natural = (
        card_head + 3 * metric_base + 8 + stats_highlight_h + 18
        + section_gap + card_head + team_body_h + 20
    )
    slack = abs(left_natural - right_natural)
    hero_extra = map_extra = highlight_extra = metric_extra = contact_extra = 0
    if left_natural < right_natural:
        extra = min(16, slack // (hero_lines + map_lines + highlight_rows_total))
        hero_extra = map_extra = highlight_extra = extra
        slack -= extra * (hero_lines + map_lines + highlight_rows_total)
        highlight_extra += min(12, slack // highlight_rows_total)
    else:
        metric_extra = min(12, slack // 6)
        slack -= metric_extra * 3
        if contact_rows:
            contact_extra = min(8, slack // len(contact_rows))
            slack -= contact_extra * len(contact_rows)

    hero_pitch = hero_base + hero_extra
    map_pitch = map_base + map_extra
    highlight_pitch = highlight_base + highlight_extra
    metric_pitch = metric_base + metric_extra
    contact_pitch = contact_base + contact_extra

    hero_card_h = card_head + hero_lines * hero_pitch + hero_other_height + popularity_height + 18
    map_card_h = card_head + map_lines * map_pitch + route_h + 14
    highlight_card_h = card_head + highlight_rows_total * highlight_pitch + 14
    overall_card_h = card_head + 3 * metric_pitch + 8 + stats_highlight_h + 18
    team_card_h = card_head + team_body_h + len(contact_rows) * contact_extra + 20
    left_total = hero_card_h + map_card_h + highlight_card_h + section_gap * 2
    right_total = overall_card_h + team_card_h + section_gap
    columns_h = max(left_total, right_total)
    highlight_card_h += columns_h - left_total
    team_card_h += columns_h - right_total

    map_y1 = top_y1 + hero_card_h + section_gap
    highlight_y1 = map_y1 + map_card_h + section_gap
    team_y1 = top_y1 + overall_card_h + section_gap

    timeline_y1 = top_y1 + columns_h + section_gap
    timeline_rows = max(1, (len(sorted_matches) + TIMELINE_COLUMNS - 1) // TIMELINE_COLUMNS) if sorted_matches else 1
    timeline_h = 206 + timeline_rows * (TIMELINE_TILE_H + TIMELINE_GAP + TIMELINE_RIBBON_H)
    quick_dist_y1 = timeline_y1 + timeline_h + section_gap
    awards = match_awards or {}
    quick_dist_h = 440 if champion or awards.get("best") or awards.get("breakthrough") else 160
    bottom_y1 = quick_dist_y1 + quick_dist_h + section_gap
    weather_source_matches = all_matches if all_matches is not None else matches
    season_keys = {_award_key({"match": match}) for match in weather_source_matches}
    season_heroes = set(awards.get("season_heroes") or ())
    season_heroes.update(
        hero.get("heroGuid") or hero.get("heroId")
        for _, key, player in period_players
        if key in season_keys and player
        for hero in player.get("heroList") or []
        if isinstance(hero, dict) and _baseline_number(hero.get("userTimeSec")) != 0
    )
    season_data = build_season_data(
        weather_source_matches, matches, gameplay_mode, rank_info_score_to_strength, _canonical_hero_guid,
        hero_catalog=HERO_BY_GUID, used_heroes=season_heroes,
    )
    season_inner_w = page_right - page_left - 2 * card_pad
    season_roster = season_hero_columns(HERO_BY_GUID, _role_label, season_inner_w)
    season_roster_height = season_hero_height(season_roster)
    season_map_marks = {guid: i+1 for i, (guid, _) in enumerate(season_data["maps"])}
    season_hero_marks = {guid: i+1 for i, (guid, _) in enumerate(season_data["heroes"])}
    rank_y1 = bottom_y1
    rank_counts = _period_rank_counts(detail_pairs, period_keys)
    trend_h = rank_panel_height() if season_data["show_trend"] else 0
    histogram_h = 100 if any(rank_counts) else 0
    rank_h = card_head + trend_h + histogram_h + 16 if trend_h or histogram_h else 0
    if rank_h:
        bottom_y1 += rank_h + section_gap
    weather_daily_stats = _daily_win_stats(weather_source_matches)
    if weather_daily_stats:
        _, _, weather_total_weeks = _weather_calendar_range(weather_daily_stats)
    else:
        weather_total_weeks = 6
    daily_chart_h = 250
    activity_height = 280 if period_scope_text == "本周" else 252
    weather_panel_h = max(daily_chart_h + 18 + activity_height, 56 + weather_total_weeks * 42)
    bottom_h = card_head + weather_panel_h + 22
    season_panel_y = bottom_y1 + bottom_h + section_gap
    season_roster_y = season_panel_y + card_head + season_panel_height() + 12
    season_panel_h = card_head + season_panel_height() + 18 + (12 + season_roster_height if season_roster_height else 0)
    footer_y = season_panel_y + season_panel_h + 14

    height = footer_y + 34
    _render_step(
        "LAYOUT_READY",
        extra=(
            f"size={width}x{height}; heroes={len(hero_rows_all)}; maps={len(map_rows)}; "
            f"contacts={len(contact_rows)}; timeline_rows={timeline_rows}; "
            f"data_king={len(data_king_text)}; stat_highlights={len(stat_highlights)}"
        ),
    )
    prefetch_urls = [resolved_target.get("icon_url")]
    prefetch_urls.extend(_map_icon_url(match.get("mapGuid")) for match in (matches or []) if match.get("mapGuid"))
    prefetch_urls.extend(_hero_icon_url(hero_guid) for hero_guid, _ in hero_rows_all)
    prefetch_urls.extend(_hero_icon_url(item.get("hero_guid")) for item in stat_highlights)
    for entry in highlights.values():
        if entry:
            prefetch_urls.append(_hero_icon_url(entry.get("hero_guid")))
            prefetch_urls.append(_map_icon_url(entry.get("map_guid")))
    for entry in data_king_text:
        prefetch_urls.append(_hero_icon_url(entry.get("hero_guid")))
        prefetch_urls.append(_map_icon_url(entry.get("map_guid")))
    for entry in (stats.get("top3_strongest") or []) + (stats.get("top3_worst") or []):
        prefetch_urls.append(_hero_icon_url(entry.get("heroGuid")))
    for record in (match_awards or {}).get("records", []):
        prefetch_urls.extend(_hero_icon_url(hero) for hero in record.get("heroes", []))
    if champion:
        prefetch_urls.append(_map_icon_url(champion["map_guid"]))
        prefetch_urls.extend(player["avatar"] for player in champion["lineup"])
        prefetch_urls.extend(_hero_icon_url(player["hero"]) for player in champion["team"])
    prefetch_urls.extend(_hero_icon_url(hero) for _, hero in OMNIC_BOT_TIERS)
    perk_entries = []
    for hero, _ in hero_top_rows:
        perk_entries.extend(PERK_CATALOG.resolve(hero, period_perks.get(_canonical_hero_guid(hero), {}).get("choices", []))[:4])
    for entry in (awards.get("best"), None if champion else awards.get("breakthrough")):
        if entry:
            perk_entries.extend(PERK_CATALOG.resolve(entry["hero_guid"], entry.get("perk_choices") or [])[:4])
    await _prefetch_perk_icons(perk_entries)
    roster_ids = [hero for _, rows in season_roster for row in rows for hero, _ in row]
    roster_images = await asyncio.gather(*(_load_season_hero_portrait(hero) for hero in roster_ids))
    season_portraits = dict(zip(roster_ids, roster_images))
    await _prefetch_summary_images(prefetch_urls)
    _render_step("ASSET_PREFETCH_DONE", extra=f"url_candidates={len(prefetch_urls)}")

    if theme == "christmas":
        canvas = _make_christmas_background((width, height))
    elif mercy_theme:
        canvas = _make_mercy_background((width, height))
    else:
        canvas = await _make_period_background((width, height), matches)
    draw = _summary_draw(canvas)
    _render_step("BACKGROUND_DONE")

    header_box = (page_left, header_top, page_right, header_bottom)
    banner_map = map_rows[0][0] if map_rows else None
    if banner_map and preview_regions.get() is not None:
        _preview_record(header_box, _map_name(banner_map), [m for m in matches if str(m.get("mapGuid")) == str(banner_map)], map_guid=banner_map)
    if not await _paste_remote_cover(canvas, header_box, _map_icon_url(banner_map), radius=RADIUS_CARD, tint=None, scrim=C.BANNER_SCRIM):
        draw.rounded_rectangle((page_left, header_top, page_right - 1, header_bottom - 1), radius=RADIUS_CARD, fill=C.SURFACE)
    if theme == "christmas":
        _draw_christmas_tree(canvas, (728, header_bottom - 102))
    elif mercy_theme:
        _stamp_mercy_sticker(canvas, "pink-mercy", (728, header_bottom - 102), 158, -8, 165)
        _stamp_mercy_sticker(canvas, "rose-gold-heart", (642, header_bottom - 58), 49, 14, 126)
    draw.rounded_rectangle((page_left, header_top, page_right - 1, header_bottom - 1), radius=RADIUS_CARD, outline=C.STROKE, width=1)

    avatar = await _load_summary_image(resolved_target.get("icon_url"))
    avatar_x, avatar_y, avatar_size = 66, 62, 112
    draw.ellipse((avatar_x - 6, avatar_y - 6, avatar_x + avatar_size + 5, avatar_y + avatar_size + 5), outline=C.ACCENT, width=3)
    if avatar:
        avatar = _cover_fit(avatar, (avatar_size, avatar_size))
        canvas.paste(avatar, (avatar_x, avatar_y), _rounded_mask((avatar_size, avatar_size), avatar_size // 2))
    else:
        draw.ellipse((avatar_x, avatar_y, avatar_x + avatar_size - 1, avatar_y + avatar_size - 1), fill=C.SURFACE_RAISED)

    draw.text((name_x, name_y), display_name, font=name_font, fill=getattr(C, "CHRISTMAS_TITLE", C.INK))
    if appreciation is not None:
        canvas.paste(appreciation, (appreciation_x, round(name_y + (name_h - appreciation.height) / 2)), appreciation)
    if risk_badge_width:
        draw_risk_status_badge(
            draw,
            risk_badge_x,
            risk_badge_y,
            resolved_target.get("risk_status"),
            font=risk_badge_font,
            compact=True,
            padding_x=9,
            padding_y=4,
            max_width=risk_badge_max_width,
        )
    if player_titles:
        _draw_group_title_badges(
            draw,
            player_titles,
            badge_start_x,
            badge_center_y,
            785,
            badge_height=34,
            badge_gap=10,
            max_badge_width=140,
            min_badge_width=64,
            padding_x=12,
            max_font_size=18,
            min_font_size=12,
            allow_wrap=True,
            wrap_start_x=name_x,
            row_gap=8,
        )
    subtitle_x = name_x
    subtitle_text = visual_title_text
    if display_suffix:
        suffix_font = _load_battletag_font(20)
        baseline_y = subtitle_y + title_font.getmetrics()[0]
        draw.text((subtitle_x, baseline_y), display_suffix, font=suffix_font, fill=C.MUTED, anchor="ls")
        subtitle_x += _text_size(draw, display_suffix, suffix_font)[0]
        subtitle_text = f" · {visual_title_text}"
    draw.text((subtitle_x, subtitle_y), subtitle_text, font=title_font, fill=C.MUTED)
    profile_label = f"{period_scope_text}画像"
    profile_font = _load_font(20)
    label_w = _text_size(draw, profile_label, profile_font)[0]
    tag_font = _load_font(20, bold=True)
    tag_w = _text_size(draw, profile_tag, tag_font)[0]
    draw.rounded_rectangle((name_x, profile_y, name_x + label_w + tag_w + 40, profile_y + 34), radius=8, fill=tinted(C.ACCENT, .2))
    draw.text((name_x + 12, profile_y + 7), profile_label, font=profile_font, fill=C.TEXT)
    draw.text((name_x + label_w + 26, profile_y + 7), profile_tag, font=tag_font, fill=C.ACCENT)
    draw.text((name_x, period_y), period_text, font=_load_font(17), fill=C.TEXT)
    header_line = _truncate_to_width(draw, header_line, _load_font(16), 590)
    draw.text((name_x, header_line_y), header_line, font=_load_font(16), fill=C.MUTED)

    kpi_x = 830
    ring_center_y = header_top + 84
    win_ratio = stats["wins"] / max(stats["total"], 1)
    _draw_winrate_ring(draw, kpi_x + 56, ring_center_y, 56, win_ratio, _summary_winrate_color(stats["total"], stats["wins"]), _fmt_pct(stats["wins"], stats["total"]))
    _draw_metric(draw, kpi_x + 160, ring_center_y - 44, "总场次", stats["total"], C.INFO)
    _draw_metric(draw, kpi_x + 320, ring_center_y - 44, "KDA", f"{kda:.2f}", C.WIN)
    role_time = _period_role_time(detail_pairs, resolved_target)
    _draw_role_time_share(canvas, draw, role_time, kpi_x, ring_center_y + 76, page_right - 28 - kpi_x)
    _render_step("HEADER_DONE")

    _card(draw, (page_left, top_y1, page_left + column_w - 1, top_y1 + hero_card_h - 1), f"{visual_title_text[:2]}常用英雄排行")
    if not hero_top_rows:
        draw.text((left_inner, top_y1 + card_head + 8), "暂无英雄数据", font=_load_font(18), fill=C.FAINT)
    hero_matches = defaultdict(list)
    if preview_regions.get() is not None:
        inferred = {key: (player or {}).get("heroGuid") for _, key, player in period_players}
        for m in matches:
            guid = m.get("heroGuid") or inferred.get(_award_key({"match": m}))
            hero_matches[str(guid)].append(m if m.get("heroGuid") else dict(m, heroGuid=guid))
    hero_start_y = top_y1 + card_head
    max_hero = max([count for _, count in hero_top_rows] or [1])
    for idx, (hero_guid, count) in enumerate(hero_top_rows):
        row_y = hero_start_y + idx * hero_pitch
        if preview_regions.get() is not None:
            _preview_record((left_inner, row_y, left_end, row_y + hero_pitch - 4), _hero_name(hero_guid),
                            hero_matches[str(hero_guid)])
        hero_icon = await _load_summary_image(_hero_icon_url(hero_guid))
        ring_color = _hero_ring_color(_role_label(hero_guid))
        season_place = season_hero_marks.get(_canonical_hero_guid(hero_guid))
        if season_place:
            season_glow(canvas, (left_inner - 3, row_y - 3, left_inner + 51, row_y + 51), C, 27, spread=12, strength=210)
        draw.ellipse((left_inner, row_y, left_inner + 48, row_y + 48), fill=tinted(ring_color, .35), outline=ring_color, width=2)
        if hero_icon:
            hero_icon = _cover_fit(hero_icon, (44, 44))
            _paste_hero_icon(canvas, draw, hero_icon, left_inner + 3, row_y + 3, 44)
        text_x = left_inner + 62
        hero_name_font = _load_font(19, bold=True)
        hero_label = _truncate_to_width(draw, _hero_name(hero_guid), hero_name_font, 120)
        draw.text((text_x, row_y + 2), hero_label, font=hero_name_font, fill=C.INK)
        medal_x = text_x + _text_size(draw, hero_label, hero_name_font)[0] + 12
        if season_place:
            season_chip(draw, text_x, row_y + 35, season_place, _load_font, C)
        chip_x = left_end - 250
        medal_data = stats["hero_medals"].get(str(hero_guid), {})
        for medal_text, medal_value, medal_color in (
            ("K", medal_data.get("K", 0), C.LOSS),
            ("H", medal_data.get("H", 0), C.DRAW),
            ("D", medal_data.get("D", 0), C.MEDAL_D),
            ("M", medal_data.get("M", 0), C.MEDAL_M),
        ):
            if medal_value <= 0:
                continue
            label = f"{medal_text}×{medal_value}"
            medal_font = _load_font(13, bold=True)
            label_w = _text_size(draw, label, medal_font)[0]
            if medal_x + label_w + 20 > chip_x - 8:
                break
            draw.rounded_rectangle((medal_x, row_y + 3, medal_x + label_w + 14, row_y + 23), radius=RADIUS_CHIP, fill=tinted(medal_color, .32))
            draw.text((medal_x + 7, row_y + 13), label, font=medal_font, fill=medal_color, anchor="lm")
            medal_x += label_w + 20
        wins = hero_win_rows.get(str(hero_guid), {}).get("wins", 0)
        total = hero_win_rows.get(str(hero_guid), {}).get("total", count)
        _draw_bar(draw, text_x, row_y + 51, left_end - text_x, 6, count / max_hero, ring_color)
        rate_font = _load_font(15, bold=True)
        rate_text = f"胜率 {int(round((wins / max(total, 1)) * 100))}%"
        draw.text((left_end, row_y + 28), rate_text, font=rate_font, fill=_summary_winrate_color(total, wins), anchor="ra")
        rate_w = _text_size(draw, rate_text, rate_font)[0]
        draw.text((left_end - rate_w - 16, row_y + 28), f"{count}场", font=_load_font(15), fill=C.TEXT, anchor="ra")
        perk_data = period_perks.get(_canonical_hero_guid(hero_guid), {})
        choices = PERK_CATALOG.resolve(hero_guid, perk_data.get("choices") or [])
        await _draw_perk_choices(canvas, draw, choices, medal_x, row_y+1,
                                left_end-medal_x, counts=True)

    if other_heroes:
        compact_title_y = hero_start_y + len(hero_top_rows) * hero_pitch + 4
        draw.text((left_inner, compact_title_y), "其他上场英雄", font=_load_font(15, bold=True), fill=C.MUTED)
        compact_y = compact_title_y + 28
        cell_gap = 8
        cell_w = (inner_w - cell_gap * 2) // 3
        for idx, (hero_guid, count) in enumerate(other_heroes):
            col = idx % 3
            row = idx // 3
            cell_x = left_inner + col * (cell_w + cell_gap)
            cell_y = compact_y + row * 58
            if preview_regions.get() is not None:
                _preview_record((cell_x, cell_y, cell_x + cell_w, cell_y + 50),
                                _hero_name(hero_guid), hero_matches[str(hero_guid)])
            draw.rounded_rectangle((cell_x, cell_y, cell_x + cell_w, cell_y + 50), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN)
            season_place = season_hero_marks.get(_canonical_hero_guid(hero_guid))
            if season_place:
                season_glow(canvas, (cell_x + 5, cell_y + 4, cell_x + 47, cell_y + 46), C, 21, spread=8, strength=200)
            hero_icon = await _load_summary_image(_hero_icon_url(hero_guid))
            if hero_icon:
                hero_icon = _cover_fit(hero_icon, (38, 38))
                _paste_hero_icon(canvas, draw, hero_icon, cell_x + 7, cell_y + 6, 38)
            name_limit = cell_w - 62
            if season_place:
                chip_w = draw.textlength(f"赛季#{season_place}", font=_load_font(11, bold=True)) + 14
                season_chip(draw, cell_x + cell_w - 8 - chip_w, cell_y + 16, season_place, _load_font, C, size=11)
                name_limit -= chip_w + 6
            draw.text((cell_x + 54, cell_y + 7), _truncate_to_width(draw, _hero_name(hero_guid), _load_font(13), name_limit), font=_load_font(13), fill=C.TEXT)
            oh_wins = hero_win_rows.get(str(hero_guid), {}).get("wins", 0)
            oh_total = hero_win_rows.get(str(hero_guid), {}).get("total", count)
            draw.text((cell_x + 54, cell_y + 28), f"{count}场", font=_load_font(13), fill=C.MUTED)
            draw.text((cell_x + cell_w - 10, cell_y + 28), _fmt_pct(oh_wins, oh_total), font=_load_font(13), fill=_summary_winrate_color(oh_total, oh_wins), anchor="ra")
    if popularity:
        chart_y = hero_start_y + hero_lines * hero_pitch + hero_other_height + 10
        _draw_hero_popularity(canvas, draw, left_inner, chart_y, inner_w, popularity)
    _render_step("HERO_CARD_DONE", extra=f"top={len(hero_top_rows)}; other={len(other_heroes)}")

    _card(draw, (right_x, top_y1, page_right - 1, top_y1 + overall_card_h - 1), "总体数据")
    per_match = {} if preview_regions.get() is not None else None
    overall_rows = _overall_metrics(stats, matches, detail_pairs, resolved_target, per_match=per_match)
    if per_match:
        region = _preview_record((right_x, top_y1, page_right, top_y1 + card_head + 3 * metric_pitch),
                                 "总体数据", matches, per_match=per_match)
        region["metrics"] = [
            {"label": row["label"], "time": row["time"],
             "box": [right_inner + (idx % 4) * (inner_w // 4), top_y1 + card_head + (idx // 4) * metric_pitch,
                     inner_w // 4, metric_pitch]}
            for idx, row in enumerate(overall_rows)
        ]
    _draw_overall_metrics(draw, overall_rows, right_inner, top_y1 + card_head, inner_w // 4, metric_pitch)
    stats_highlight_y = top_y1 + card_head + 3 * metric_pitch + 8
    if stat_highlights:
        draw.text((right_inner, stats_highlight_y), "亮眼表现", font=_load_font(15, bold=True), fill=C.ACCENT)
        cell_gap_x = 10
        cell_gap_y = 10
        cell_w = (inner_w - cell_gap_x * 2) // 3
        cell_h = 98
        for idx, item in enumerate(stat_highlights):
            col = idx % 3
            row = idx // 3
            cell_x = int(right_inner + col * (cell_w + cell_gap_x))
            cell_y = int(stats_highlight_y + 28 + row * (cell_h + cell_gap_y))
            cell_box = (cell_x, cell_y, cell_x + cell_w, cell_y + cell_h)
            accent = item.get("color", C.INK)
            legendary = item.get("band") == "top2"
            if legendary:
                _draw_rainbow_glow(draw, cell_box, radius=RADIUS_TILE)
            cover_box = (cell_x, cell_y, cell_x + cell_w + 1, cell_y + cell_h + 1)
            if preview_regions.get() is not None:
                _preview_region(cell_box, item["value_text"], {"英雄": item["hero_name"],
                                "地图": _map_name(item["map_guid"]), "单场": item["raw_value_display"]},
                                match_id=item.get("match_id"))
            if not await _paste_remote_cover(canvas, cover_box, _map_icon_url(item.get("map_guid")), radius=RADIUS_TILE, tint=C.STAT_TINT, scrim=C.STAT_SCRIM):
                draw.rounded_rectangle(cell_box, radius=RADIUS_TILE, fill=C.SURFACE_RAISED)
            if legendary:
                _draw_rainbow_border(draw, cell_box, radius=RADIUS_TILE, width=3)
            else:
                draw.rounded_rectangle(cell_box, radius=RADIUS_TILE, outline=with_alpha(accent, 190), width=1)
            hero_icon = await _load_summary_image(_hero_icon_url(item.get("hero_guid")))
            if hero_icon:
                hero_icon = _cover_fit(hero_icon, (32, 32))
                _paste_hero_icon(canvas, draw, hero_icon, cell_x + 10, cell_y + 9, 32)
            else:
                draw.ellipse((cell_x + 10, cell_y + 9, cell_x + 42, cell_y + 41), fill=C.SURFACE_RAISED)
            draw.text((cell_x + 50, cell_y + 8), _truncate_to_width(draw, item.get("hero_name"), _load_font(14, bold=True), cell_w - 60), font=_load_font(14, bold=True), fill=C.INK)
            draw_stat_icon(draw, cell_x+49, cell_y+34, 14, item.get("value_text"),
                           hero=item.get("hero_guid"), guid=item.get("value_guid"))
            draw.text((cell_x + 67, cell_y + 27), _truncate_to_width(draw, item.get("value_text"), _load_font(11), cell_w - 77), font=_load_font(11), fill=C.STAT_LABEL)
            raw_value_text = item.get("raw_value_display", item.get("value_display", "-"))
            value_text = item.get("value_display", "-")
            raw_value_font = _fit_text_font(draw, raw_value_text, 96, 20, 12, bold=True)
            value_x = cell_x + 11
            value_y = cell_y + 47
            if item.get("band") == "top2":
                _draw_rainbow_text(draw, value_x, value_y, raw_value_text, raw_value_font)
            else:
                draw.text((value_x, value_y), raw_value_text, font=raw_value_font, fill=accent)
            rate_line = f"{value_text}/10min"
            rate_font = _fit_text_font(draw, rate_line, cell_w - 118, 11, 8, bold=False)
            draw.text((cell_x + cell_w - 10, value_y + 8), rate_line, font=rate_font, fill=C.STAT_RATE, anchor="ra")
            map_name = _map_name(item.get("map_guid"))
            draw_map_mode_icon(canvas, item.get("map_guid"), cell_x + 10, cell_y + 74, 14)
            draw.text((cell_x + 28, cell_y + 74), _truncate_to_width(draw, map_name, _load_font(10), cell_w - 38), font=_load_font(10), fill=C.STAT_MAP)
    else:
        draw.text((right_inner, stats_highlight_y), "暂无亮眼表现数据", font=_load_font(15), fill=C.MUTED)
    _render_step("SUMMARY_STATS_DONE", extra=f"stat_highlights={len(stat_highlights)}")

    _card(draw, (page_left, map_y1, page_left + column_w - 1, map_y1 + map_card_h - 1), "地图足迹")
    if not map_rows:
        draw.text((left_inner, map_y1 + card_head + 8), "暂无地图数据", font=_load_font(18), fill=C.FAINT)
    map_gap = 10
    map_cell_w = (inner_w - map_gap * (map_columns - 1)) // map_columns
    for idx, (map_guid, data) in enumerate(map_rows):
        row, col = divmod(idx, map_columns)
        cell_x = left_inner + col * (map_cell_w + map_gap)
        row_y = map_y1 + card_head + row * map_pitch
        row_box = (cell_x, row_y, cell_x + map_cell_w, row_y + map_pitch - 8)
        if not await _paste_remote_cover(canvas, row_box, _map_icon_url(map_guid), radius=RADIUS_TILE, tint=None, scrim=C.MAP_SCRIM):
            draw.rounded_rectangle((row_box[0], row_box[1], row_box[2] - 1, row_box[3] - 1), radius=RADIUS_TILE, fill=C.SURFACE_RAISED)
        if preview_regions.get() is not None:
            _preview_record(row_box, _map_name(map_guid),
                            [m for m in matches if str(m.get("mapGuid")) == str(map_guid)], map_guid=map_guid)
        map_place = season_map_marks.get(str(map_guid))
        if map_place:
            season_map_wash(canvas, row_box, C, RADIUS_TILE)
        center_y = row_y + (map_pitch - 8) // 2
        cell_right = cell_x + map_cell_w - 14
        rate_x, count_x = cell_right, cell_right - (64 if map_columns == 1 else 54)
        map_name = _map_name(map_guid)
        map_chip_size = 10 if map_columns > 1 else 12
        map_chip_width = (draw.textlength(f"赛季#{map_place}", font=_load_font(map_chip_size, bold=True)) + 14) if map_place else 0
        name_width = max(24, count_x - 50 - (cell_x + 40) - map_chip_width - (8 if map_place else 0))
        map_font = _fit_text_font(draw, map_name, name_width, 17, 12, bold=True)
        map_name = _truncate_to_width(draw, map_name, map_font, name_width)
        draw_map_mode_icon(canvas, map_guid, cell_x + 12, center_y - 11, 22)
        draw.text((cell_x + 40, center_y), map_name, font=map_font, fill=C.INK, anchor="lm")
        if map_place:
            season_chip(draw, cell_x + 40 + draw.textlength(map_name, font=map_font) + 8, center_y, map_place, _load_font, C, size=map_chip_size)
        draw.text((count_x, center_y), f'{data["total"]}场', font=_load_font(15), fill=C.TEXT, anchor="rm")
        draw.text((rate_x, center_y), _fmt_pct(data["wins"], data["total"]), font=_load_font(15, bold=True), fill=_summary_winrate_color(data["total"], data["wins"]), anchor="rm")
    if route_h:
        route_y = map_y1 + card_head + map_lines * map_pitch
        draw_route(canvas, left_inner, route_y, inner_w, stops, C, _load_font(38, bold=True))
        route = _preview_region((left_inner, route_y, left_inner + inner_w, route_y + route_h),
                                "地图足迹", {"地图数": len(set(stops) - {None})})
        if route is not None:
            route["globe"] = globe_data(stops)
    _render_step("MAP_CARD_DONE", extra=f"map_rows={len(map_rows)}")

    _card(draw, (right_x, team_y1, page_right - 1, team_y1 + team_card_h - 1), "组队")
    games_x, rate_x, carry_x = right_end - 238, right_end - 164, right_end - 10
    header_font = _load_font(13, bold=True)
    draw.text((right_inner + 8, team_y1 + card_head), "同玩ID", font=header_font, fill=C.FAINT)
    draw.text((games_x, team_y1 + card_head), "局数", font=header_font, fill=C.FAINT, anchor="ra")
    draw.text((rate_x, team_y1 + card_head), "胜率", font=header_font, fill=C.FAINT, anchor="ra")
    draw.text((carry_x, team_y1 + card_head), "带飞指数（有效局）", font=header_font, fill=C.FAINT, anchor="ra")
    team_table_y = team_y1 + card_head + 26
    if contact_rows:
        for idx, (kind, name, data) in enumerate(contact_rows):
            row_y = team_table_y + idx * contact_pitch
            row_h = contact_pitch - 3
            center_y = row_y + row_h // 2
            if idx % 2 == 0:
                draw.rounded_rectangle((right_inner, row_y, right_end, row_y + row_h), radius=RADIUS_CHIP, fill=with_alpha(C.INK, 10))
            badge_color = {"好友": C.WIN, "好友推荐": C.ACCENT}.get(kind, C.INFO)
            badge_width = 58 if kind == "好友推荐" else 38
            draw.rounded_rectangle((right_inner + 6, center_y - 9, right_inner + 6 + badge_width, center_y + 9), radius=4, fill=tinted(badge_color, .3))
            draw.text((right_inner + 6 + badge_width // 2, center_y), kind, font=_load_font(11, bold=True), fill=badge_color, anchor="mm")
            name_font = _load_font(16, bold=True)
            risk_font = _load_font(8, bold=True)
            risk_width, risk_height, _ = measure_risk_status_badge(
                draw,
                data.get("risk_status"),
                font=risk_font,
                compact=True,
                padding_x=4,
                padding_y=2,
                max_width=84,
            )
            name_x_pos = right_inner + 14 + badge_width
            portrait = _local_contact_portrait(data.get("hero_usage"))
            if portrait is not None:
                _paste_hero_icon(canvas, draw, _cover_fit(portrait, (24, 24)), name_x_pos, center_y - 12, 24)
                name_x_pos += 30
            friend_name_max_width = max(1, min(240, games_x - 42 - name_x_pos) - risk_width - (6 if risk_width else 0))
            friend_name = _truncate_to_width(draw, name, name_font, friend_name_max_width)
            draw.text((name_x_pos, center_y), friend_name, font=name_font, fill=C.TEXT, anchor="lm")
            friend_name_w = _text_size(draw, friend_name, name_font)[0]
            title_badge_start_x = name_x_pos + friend_name_w + 8
            if risk_width:
                risk_x = name_x_pos + friend_name_w + 6
                draw_risk_status_badge(
                    draw,
                    risk_x,
                    center_y - int(risk_height / 2),
                    data.get("risk_status"),
                    font=risk_font,
                    compact=True,
                    padding_x=4,
                    padding_y=2,
                    max_width=84,
                )
                title_badge_start_x = risk_x + risk_width + 4
            _draw_group_title_badges(
                draw,
                _get_group_titles_safe(data.get("bnet_id")),
                title_badge_start_x,
                center_y,
                games_x - 34,
                badge_height=18,
                badge_gap=4,
                max_badge_width=62,
                min_badge_width=34,
                padding_x=6,
                max_font_size=10,
                min_font_size=8,
            )
            games = data.get("games", 0)
            wins = data.get("wins", 0)
            if preview_regions.get() is not None:
                _preview_region((right_inner, row_y, right_end, row_y + row_h), str(name),
                                {"关系": kind, "同玩": games, "胜场": wins, "胜率": _fmt_pct(wins, games),
                                 "带飞有效场次": data.get("carry_games", 0)},
                                matches=data.get("preview_matches", ()))
            carry_ratio = _carry_ratio(data)
            rated = data.get("rated_games", 0)
            if rated:
                bots = data["bot_games"]
                color = ("#ED5757" if bots == rated else "#F89640" if bots * 100 >= rated * 80
                         else "#E4C54A" if bots * 100 >= rated * 60 else "#48BE91")
                draw.rounded_rectangle((carry_x + 5, center_y - 8, carry_x + 8, center_y + 8), radius=2, fill=color)
            value_font = _load_font(15, bold=True)
            draw.text((games_x, center_y), str(games), font=value_font, fill=C.INK, anchor="rm")
            draw.text((rate_x, center_y), _fmt_pct(wins, games), font=value_font, fill=_summary_winrate_color(games, wins), anchor="rm")
            carry_text = f"{carry_ratio:.1f}% ({data['carry_games']})" if carry_ratio is not None else "—"
            draw.text((carry_x, center_y), carry_text, font=value_font,
                      fill=_carry_color(carry_ratio) if carry_ratio is not None else C.FAINT, anchor="rm")
    else:
        draw.text((right_inner + 8, team_table_y + 4), "这段时间像个孤狼。", font=_load_font(16), fill=C.MUTED)

    current_team_y = team_table_y + (len(contact_rows) * contact_pitch if contact_rows else 40) + 2
    if champion:
        await _draw_champion_strip(canvas, draw, champion, right_inner, current_team_y + 4, inner_w, champion_height)
        current_team_y += champion_height + 12
    if party_summary_height:
        _draw_party_summary(draw, stats, right_inner, current_team_y + 6, inner_w)
        current_team_y += party_summary_height + 16
    if teammate_spotlight_height:
        strong_entries = stats.get("top3_strongest") or []
        worst_entries = stats.get("top3_worst") or []
        spotlight_gap = 12
        spotlight_w = (inner_w - spotlight_gap) // 2
        await _draw_teammate_spotlight(
            draw,
            canvas,
            (right_inner, current_team_y, right_inner + spotlight_w, current_team_y + teammate_spotlight_height),
            "最强队友",
            strong_entries,
            C.WIN,
            is_worst=False,
        )
        await _draw_teammate_spotlight(
            draw,
            canvas,
            (right_inner + spotlight_w + spotlight_gap, current_team_y, right_end, current_team_y + teammate_spotlight_height),
            "最差队友",
            worst_entries,
            C.LOSS,
            is_worst=True,
        )
        current_team_y += teammate_spotlight_height + 16
    if teammate_awards_height:
        _draw_teammate_fun_awards(draw, stats, right_inner, current_team_y, inner_w)
    _render_step(
        "TEAM_CARD_DONE",
        extra=(
            f"contacts={len(contact_rows)}; party={bool(party_summary_height)}; "
            f"spotlight={bool(teammate_spotlight_height)}; awards={bool(teammate_awards_height)}"
        ),
    )

    await _draw_match_timeline(canvas, draw, (page_left, timeline_y1, page_right - 1, timeline_y1 + timeline_h - 1), sorted_matches, streak_text, match_awards, stats.get("strength_samples", ()))
    await _draw_award_card(canvas, draw, (page_left, quick_dist_y1, page_left + column_w - 1, quick_dist_y1 + quick_dist_h - 1), f"{period_scope_text}最佳表现", awards.get("best"))
    right_award_box = (right_x, quick_dist_y1, page_right - 1, quick_dist_y1 + quick_dist_h - 1)
    if champion:
        await _draw_champion_match(canvas, draw, right_award_box, champion)
    else:
        await _draw_award_card(canvas, draw, right_award_box, f"{period_scope_text}最大突破", awards.get("breakthrough"), breakthrough=True)
    _render_step("MATCH_AWARDS_DONE")

    _card(draw, (page_left, highlight_y1, page_left + column_w - 1, highlight_y1 + highlight_card_h - 1), "高光数据")
    highlight_rows = [
        ("最高KDA", highlights.get("best"), "kda"),
        ("最低KDA", highlights.get("worst"), "kda"),
        ("最高fleta指数", highlights.get("best_fleta"), "fleta"),
        ("最快结束", highlights.get("shortest"), "time"),
        ("最久拉扯", highlights.get("longest"), "time"),
    ]
    for entry in data_king_text:
        highlight_rows.append((entry.get("title") or "高光数据王", entry, "data_king"))
    row_h = highlight_pitch - 6
    label_x, map_x, value_x = left_inner + 52, left_inner + 176, left_inner + 348
    for idx, (label, entry, value_type) in enumerate(highlight_rows):
        row_y = highlight_y1 + card_head + idx * highlight_pitch
        center_y = row_y + row_h // 2
        if value_type == "text":
            draw.rounded_rectangle((left_inner, row_y, left_end, row_y + row_h), radius=RADIUS_TILE, fill=C.SURFACE_RAISED)
            draw.text((left_inner + 14, center_y), f"{label}：{entry}", font=_load_font(15), fill=C.TEXT, anchor="lm")
            continue
        if not entry:
            suffix = "暂无有效详情" if value_type == "data_king" else "暂无详情"
            draw.text((left_inner + 14, center_y), f"{label}：{suffix}", font=_load_font(15), fill=C.FAINT, anchor="lm")
            continue
        row_box = (left_inner, row_y, left_end, row_y + row_h)
        if preview_regions.get() is not None:
            fields = {"英雄": _hero_name(entry.get("hero_guid")), "地图": _map_name(entry.get("map_guid"))}
            if value_type == "data_king":
                fields[str(entry.get("label"))] = entry.get("value_text")
            else:
                fields.update({"结果": _result_color(entry["result"])[0], "时长": _fmt_time(entry["game_time"]),
                               "KDA": f'{entry["kda"]:.2f}', "Fleta": f'{entry["fleta"]:.2f}%'})
            _preview_region(row_box, label, fields, matches=[entry.get("match")], match_id=entry.get("match_id"))
        if not await _paste_remote_cover(canvas, row_box, _map_icon_url(entry.get("map_guid")), radius=RADIUS_TILE, tint=None, scrim=C.ROW_SCRIM):
            draw.rounded_rectangle((row_box[0], row_box[1], row_box[2] - 1, row_box[3] - 1), radius=RADIUS_TILE, fill=C.SURFACE_RAISED)
        hero_icon = await _load_summary_image(_hero_icon_url(entry.get("hero_guid")))
        if hero_icon:
            hero_icon = _cover_fit(hero_icon, (32, 32))
            _paste_hero_icon(canvas, draw, hero_icon, left_inner + 10, center_y - 16, 32)
        draw.text((label_x, center_y), label, font=_load_font(15, bold=True), fill=C.INK, anchor="lm")
        draw_map_mode_icon(canvas, entry.get("map_guid"), map_x, center_y - 9, 18)
        draw.text((map_x + 23, center_y), _short_name(_map_name(entry.get("map_guid")), 10), font=_load_font(14), fill=C.TEXT, anchor="lm")
        if value_type == "data_king":
            value_line = f"{entry.get('label')} {entry.get('value_text')}"
            draw_stat_icon(draw, value_x, center_y, 16, entry.get("label"), hero=entry.get("hero_guid"))
            value_line = _truncate_to_width(draw, value_line, _load_font(14), left_end - value_x - 34)
            draw.text((left_end - 12, center_y), value_line, font=_load_font(14), fill=C.DRAW, anchor="rm")
            continue
        result_text, color = _result_color(entry.get("result"))
        if value_type == "kda":
            value = f'KDA {entry["kda"]:.2f}'
        elif value_type == "fleta":
            value = f'Fleta {entry["fleta"]:.2f}%'
        else:
            value = _fmt_time(entry["game_time"])
        value_font = _fit_text_font(draw, value, 150, 15, 11)
        draw.text((value_x, center_y), value, font=value_font, fill=C.DRAW, anchor="lm")
        draw.text((left_end - 12, center_y), result_text, font=_load_font(14, bold=True), fill=color, anchor="rm")
    _render_step("HIGHLIGHT_CARD_DONE", extra=f"rows={len(highlight_rows)}")

    if rank_h:
        _card(draw, (page_left, rank_y1, page_right - 1, rank_y1 + rank_h - 1), "赛季竞技段位")
        left, right = page_left + card_pad, page_right - card_pad
        trend_top = rank_y1 + card_head
        histogram_y = trend_top + trend_h
        if trend_h:
            draw_rank_panel(draw, season_data, (left, trend_top, right, histogram_y),
                            _load_font, C, strength_score_to_rank)
        if histogram_h:
            draw.text((left, histogram_y + 14), f"{period_scope_text}玩家段位分布", font=_load_font(14, bold=True),
                      fill=C.MUTED, anchor="lm")
            draw_rank_histogram(draw, (left, histogram_y + 28, right, histogram_y + histogram_h),
                                rank_counts, _load_font(14, bold=True), compact=True)
    _preview_record((page_left, season_panel_y, page_right, season_panel_y + season_panel_h), "赛季统计", all_matches)
    _card(draw, (page_left, season_panel_y, page_right - 1, season_panel_y + season_panel_h - 1), "赛季统计")
    legend_right = page_right - card_pad
    legend_y = season_panel_y + 31
    legend_font = _load_font(13)
    legend_text = "赛季常用地图 / 英雄"
    draw.text((legend_right, legend_y), legend_text, font=legend_font, fill=C.MUTED, anchor="rm")
    chip_w = draw.textlength("赛季#1", font=_load_font(12, bold=True)) + 14
    season_chip(draw, legend_right - draw.textlength(legend_text, font=legend_font) - 10 - chip_w, legend_y, 1, _load_font, C, size=12)
    draw_season_panel(canvas, draw, season_data, (page_left + card_pad, season_panel_y + card_head,
                      page_right - card_pad, season_panel_y + card_head + season_panel_height()),
                      _load_font, C, _map_name, _truncate_to_width)
    if season_roster_height:
        draw_season_heroes(
            canvas, draw, season_roster, season_portraits, season_data["played_heroes"],
            page_left + card_pad, season_roster_y, season_inner_w, _load_font, C,
        )
    _card(draw, (page_left, bottom_y1, page_right - 1, bottom_y1 + bottom_h - 1), "胜率晴雨表")
    calendar_w = 620
    charts_x = page_left + card_pad + calendar_w + 36
    charts_w = page_right - card_pad - charts_x
    panel_y = bottom_y1 + card_head
    _draw_period_weather_calendar(draw, weather_source_matches, page_left + card_pad, panel_y, calendar_w, weather_panel_h)
    draw.line((charts_x - 18, panel_y, charts_x - 18, panel_y + weather_panel_h), fill=C.HAIRLINE, width=1)
    _draw_daily_results(draw, weather_source_matches, charts_x, panel_y, charts_w, daily_chart_h)
    durations = {str(m.get("matchId") or m.get("beginTs") or ""):_detail_root(d).get("gameTimeSec") for m,d in detail_pairs if _detail_root(d).get("gameTimeSec") is not None}
    activity = hourly_activity(matches, durations, weekly=period_scope_text=="本周")
    _draw_activity_chart(draw, activity, charts_x, panel_y + daily_chart_h + 18, charts_w, activity_height)
    _render_step(
        "WEATHER_DONE",
        extra=f"source_matches={len(weather_source_matches or [])}; weeks={weather_total_weeks}",
    )

    footer = f"生成时间 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}"
    draw.text((page_right, footer_y), footer, font=_load_font(13), fill=C.FAINT, anchor="ra")
    if mercy_theme:
        front_slots = [
            (avatar_x + 8, avatar_y + avatar_size + 12, avatar_x + avatar_size - 4, header_bottom - 10),
            (left_end - 94, top_y1 + 8, left_end - 4, top_y1 + card_head - 6),
            (right_end - 94, team_y1 + 8, right_end - 4, team_y1 + card_head - 6),
        ]
        used_slots = len(sorted_matches) % TIMELINE_COLUMNS
        if used_slots:
            last_row_y = timeline_y1 + 64 + (timeline_rows - 1) * (TIMELINE_TILE_H + TIMELINE_GAP + TIMELINE_RIBBON_H)
            for column in sorted({used_slots, TIMELINE_COLUMNS - 1}):
                slot_x = page_left + 24 + column * (TIMELINE_TILE_W + TIMELINE_GAP)
                front_slots.append((slot_x + 18, last_row_y + 16, slot_x + TIMELINE_TILE_W - 18,
                                    last_row_y + TIMELINE_TILE_H - 16))
        for index, y in enumerate(range(top_y1 + 62, footer_y - 30, 490)):
            left, right = (4, page_left - 5) if index % 2 == 0 else (page_right + 5, width - 4)
            front_slots.append((left, y, right, y + 54))
        _draw_mercy_front(canvas, front_slots)
    result_image = canvas.convert("RGB")
    _render_step("CONVERT_DONE")
    return result_image


def _render_calendar(draw, stats, x, y, w):
    totals = stats["comp_hour_total"]
    wins = stats["comp_hour_wins"]
    max_total = max(totals.values() or [1])
    col_w = w / 6
    best = sorted(
        [(hour, wins[hour], totals[hour]) for hour in range(24) if totals[hour]],
        key=lambda item: (item[1] / item[2], item[2]),
        reverse=True,
    )[:3]
    for idx, (hour, win, total) in enumerate(best):
        yy = y + idx * 48
        ratio = win / total if total else 0
        draw.text((x, yy), f"{hour:02d}:00", font=_load_font(20, bold=True), fill=(255, 225, 120))
        draw.text((x + 82, yy + 3), f"{win}/{total}  {_fmt_pct(win, total)}", font=_load_font(17), fill=(224, 232, 242))
        _draw_bar(draw, x, yy + 27, w, 10, ratio, (255, 191, 77, 230))

    grid_y = y + 160
    for hour in range(24):
        gx = x + (hour % 6) * col_w
        gy = grid_y + (hour // 6) * 30
        total = totals[hour]
        ratio = wins[hour] / total if total else 0
        alpha = 65 + int(155 * (total / max_total)) if total else 42
        color = (75, 142, 226, alpha) if ratio < 0.5 else (255, 178, 72, alpha)
        draw.rounded_rectangle((gx, gy, gx + col_w - 8, gy + 22), radius=4, fill=color)
        draw.text((gx + 6, gy + 3), f"{hour:02d}", font=_load_font(12), fill=(238, 242, 248))


def _render_season_image(stats, resolved_target):
    width = height = 1400
    canvas = _make_background((width, height))
    draw = _summary_draw(canvas)

    display_name = str(resolved_target.get("full_id") or "Unknown Player")
    season_info = OW_CONFIG.get("seasonList", {}).get(str(season), {})
    season_text = f"S{season}"
    if season_info:
        season_text += f" | {season_info.get('startTime', '')}-{season_info.get('endTime', '')}"

    draw.text((54, 42), "赛季总结", font=_load_font(54, bold=True), fill=(255, 255, 255))
    name_font = _load_font(28, bold=True)
    risk_badge_font = _load_font(13, bold=True)
    display_name = _truncate_to_width(draw, display_name, name_font, 560)
    draw.text((58, 112), display_name, font=name_font, fill=(218, 228, 242))
    name_width, name_height = _text_size(draw, display_name, name_font)
    risk_badge_x = 58 + name_width + 12
    risk_badge_width, risk_badge_height, _ = measure_risk_status_badge(
        draw,
        resolved_target.get("risk_status"),
        font=risk_badge_font,
        compact=True,
        padding_x=8,
        padding_y=3,
        max_width=max(90, 850 - risk_badge_x),
    )
    if risk_badge_width:
        draw_risk_status_badge(
            draw,
            risk_badge_x,
            112 + max(0, int((name_height - risk_badge_height) / 2)),
            resolved_target.get("risk_status"),
            font=risk_badge_font,
            compact=True,
            padding_x=8,
            padding_y=3,
            max_width=max(90, 850 - risk_badge_x),
        )
    draw.text((58, 150), season_text, font=_load_font(20), fill=(165, 178, 198))

    _draw_metric(draw, 880, 54, "总场次", stats["total"], (139, 216, 255))
    _draw_metric(draw, 1040, 54, "胜率", _fmt_pct(stats["wins"], stats["total"]), (255, 218, 117))
    _draw_metric(draw, 1210, 54, "游玩时间", _fmt_time(stats["total_time"]), (165, 235, 185))

    _card(draw, (50, 210, 665, 500), "地图游玩")
    map_rows = sorted(
        stats["maps"].items(),
        key=lambda item: (item[1]["total"], item[1]["wins"]),
        reverse=True,
    )[:6]
    for i, row in enumerate(map_rows):
        draw_map_mode_icon(canvas, row[0], 75, 282 + i * 35, 20)
    max_map_total = max([row[1]["total"] for row in map_rows] or [1])
    _draw_top_rows(
        draw,
        map_rows,
        101,
        282,
        524,
        35,
        lambda row: _short_name(_map_name(row[0]), 16),
        lambda row: f'{row[1]["total"]}场  {_fmt_pct(row[1]["wins"], row[1]["total"])}',
        lambda row: row[1]["total"] / max_map_total,
        (103, 191, 255, 230),
    )
    draw.text((75, 468), "地图距离趣味统计：暂时搁置", font=_load_font(14), fill=(135, 146, 165))

    _card(draw, (705, 210, 1350, 500), "总体数据")
    metrics = [
        ("总击杀", _fmt_int(stats["total_kill"])),
        ("助攻", _fmt_int(stats["total_assist"])),
        ("死亡", _fmt_int(stats["total_death"])),
        ("总伤害", _fmt_int(stats["total_damage"])),
        ("总治疗", _fmt_int(stats["total_healing"])),
        ("阻挡", _fmt_int(stats["total_blocked"])),
        ("收到伤害", _fmt_int(stats["total_damage_taken"])),
        ("收到治疗", _fmt_int(stats["total_healing_taken"])),
        ("占点时间", _fmt_time(stats["total_objective_time"])),
        ("最后一击", _fmt_int(stats["total_final_hit"])),
    ]
    for idx, (label, value) in enumerate(metrics):
        x = 735 + (idx % 5) * 120
        y = 280 + (idx // 5) * 62
        _draw_small_metric(draw, x, y, label, value, (246, 248, 255))

    kda = (stats["total_kill"] + stats["total_assist"]) / max(stats["total_death"], 1)
    damage_per_kill = stats["total_damage"] / max(stats["total_kill"], 1)
    damage_taken_per_death = stats["total_damage_taken"] / max(stats["total_death"], 1)
    fun_lines = [
        f"KDA {kda:.2f}",
        f"平均消灭一名玩家需要 {damage_per_kill:.0f} 伤害",
        f"平均死亡一次承受 {damage_taken_per_death:.0f} 伤害",
    ]
    draw.text((735, 424), "趣味数据", font=_load_font(16, bold=True), fill=(255, 218, 117))
    for idx, line in enumerate(fun_lines):
        draw.text((735, 450 + idx * 18), line, font=_load_font(14), fill=(190, 204, 222))

    _card(draw, (50, 530, 665, 825), "好友 / 路人 / 组排")
    friend_rows = sorted(stats["friends"].items(), key=lambda item: item[1]["games"], reverse=True)[:4]
    if friend_rows:
        max_friend = max(row[1]["games"] for row in friend_rows)
        _draw_top_rows(
            draw,
            friend_rows,
            75,
            602,
            300,
            42,
            lambda row: _short_name(row[0], 12),
            lambda row: f'{row[1]["games"]}场 {_fmt_pct(row[1]["wins"], row[1]["games"])}',
            lambda row: row[1]["games"] / max_friend,
            (117, 223, 174, 230),
        )
    else:
        draw.text((75, 602), "本季没识别到好友组队", font=_load_font(18), fill=(160, 170, 185))

    draw.text((415, 600), "常见路人", font=_load_font(18, bold=True), fill=(238, 242, 248))
    for idx, (name, count) in enumerate(stats["strangers"].most_common(3)):
        draw.text((415, 636 + idx * 31), f"{_short_name(name, 10)}  x{count}", font=_load_font(16), fill=(185, 199, 216))

    party_names = {1: "单排", 2: "双排", 3: "三排", 4: "四排", 5: "五排"}
    max_party = max(stats["party"].values() or [1])
    for idx, size in enumerate(range(1, 6)):
        total = stats["party"][size]
        x = 75 + idx * 112
        draw.text((x, 745), party_names[size], font=_load_font(15), fill=(170, 182, 200))
        _draw_bar(draw, x, 770, 82, 12, total / max_party if total else 0, (255, 198, 92, 230))
        draw.text((x, 790), f"{total}场", font=_load_font(13), fill=(190, 200, 215))

    _card(draw, (705, 530, 1350, 825), "威能选择")
    hero_rows = stats["heroes"].most_common(5)
    max_hero = max([row[1] for row in hero_rows] or [1])
    _draw_top_rows(
        draw,
        hero_rows,
        735,
        602,
        260,
        35,
        lambda row: _short_name(_hero_name(row[0]), 10),
        lambda row: f"{row[1]}场",
        lambda row: row[1] / max_hero,
        (255, 209, 102, 230),
    )
    draw.text((1040, 600), "威能ID", font=_load_font(18, bold=True), fill=(238, 242, 248))
    perk_rows = stats["perks"].most_common(5)
    if perk_rows:
        for idx, (guid, count) in enumerate(perk_rows):
            draw.text((1040, 636 + idx * 30), f"{str(guid)[-6:]}  x{count}", font=_load_font(16), fill=(190, 204, 222))
    else:
        draw.text((1040, 636), "暂无详情数据", font=_load_font(16), fill=(150, 162, 180))

    _card(draw, (50, 855, 665, 1210), "竞技比赛数据")
    comp_total = sum(v for k, v in stats["mode_total"].items() if "Comp" in k or "Competitive" in k)
    comp_wins = sum(stats["mode_wins"][k] for k in stats["mode_total"] if "Comp" in k or "Competitive" in k)
    _draw_metric(draw, 75, 930, "竞技场次", comp_total, (139, 216, 255))
    _draw_metric(draw, 270, 930, "竞技胜率", _fmt_pct(comp_wins, comp_total), (255, 218, 117))
    _draw_metric(draw, 465, 930, "有效详情", stats["detail_count"], (165, 235, 185))
    draw.text((75, 1030), "上分胜率时段表", font=_load_font(21, bold=True), fill=(238, 242, 248))
    _render_calendar(draw, stats, 75, 1070, 540)

    _card(draw, (705, 855, 1350, 1210), "游玩时间")
    hour_rows = [(h, stats["hours"][h]) for h in range(24) if stats["hours"][h]]
    max_hour = max([count for _, count in hour_rows] or [1])
    for hour in range(24):
        col = hour % 12
        row = hour // 12
        x = 735 + col * 47
        y = 930 + row * 95
        count = stats["hours"][hour]
        try:
            bar_h = int(58 * (float(count) / max(float(max_hour), 1.0))) if count else 0
        except (TypeError, ValueError, ZeroDivisionError):
            bar_h = 0
        bar_h = max(0, min(58, bar_h))
        fill = (113, 196, 255, 210) if count else (54, 62, 76, 150)
        bar_h = max(2, bar_h)
        top_y = int(y + 60 - bar_h)
        bottom_y = int(y + 60)
        if bottom_y < top_y:
            top_y, bottom_y = bottom_y, top_y
        draw.rounded_rectangle((x, top_y, x + 28, bottom_y), radius=4, fill=fill)
        draw.text((x, y + 68), f"{hour:02d}", font=_load_font(12), fill=(168, 180, 198))
    draw.text((735, 1148), "强度抽样：暂时搁置", font=_load_font(15), fill=(135, 146, 165))

    _card(draw, (50, 1240, 665, 1360), "点赞 / 被赞")
    received = sum(stats["endorse_received"].values())
    given = sum(stats["endorse_given"].values())
    _draw_metric(draw, 75, 1290, "被赞", received, (255, 218, 117))
    _draw_metric(draw, 220, 1290, "点赞", given, (139, 216, 255))
    draw.text((380, 1294), f"队友 {stats['endorse_received_team']} / 对手 {stats['endorse_received_enemy']}", font=_load_font(18), fill=(210, 222, 236))
    top_endorse = stats["endorse_received"].most_common(1)
    if top_endorse:
        draw.text((380, 1326), f"最常点赞你：{_short_name(top_endorse[0][0], 13)} x{top_endorse[0][1]}", font=_load_font(15), fill=(170, 184, 202))

    _card(draw, (705, 1240, 1350, 1360), "AI点评")
    draw.text((735, 1295), "暂时搁置。数据管线和方形版式已就绪。", font=_load_font(19), fill=(218, 228, 242))
    draw.text((735, 1328), f"生成时间 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}", font=_load_font(14), fill=(140, 152, 170))

    return canvas.convert("RGB")


async def render_period_conclusion(
    bot,
    ev,
    resolved_target,
    matches,
    title_text,
    all_matches=None,
    image_message_formatter=None,
):
    perf_trace_id = f"{int(time.time())}-{getattr(ev, 'user_id', 'unknown')}"
    perf_started_at = time.perf_counter()
    perf_last_at = perf_started_at
    render_started_at = None
    render_last_at = None

    def _period_stage_log(stage, extra=None):
        nonlocal perf_last_at
        now_perf = time.perf_counter()
        delta_ms = int((now_perf - perf_last_at) * 1000)
        total_ms = int((now_perf - perf_started_at) * 1000)
        append_perf_log(title_text or "周期总结", perf_trace_id, stage, delta_ms, total_ms, extra)
        perf_last_at = now_perf

    def _period_render_stage_log(stage, extra=None):
        nonlocal render_started_at, render_last_at
        now_perf = time.perf_counter()
        if render_started_at is None or render_last_at is None:
            render_started_at = now_perf
            render_last_at = now_perf
        delta_ms = int((now_perf - render_last_at) * 1000)
        total_ms = int((now_perf - render_started_at) * 1000)
        append_perf_log(title_text or "周期总结", perf_trace_id, f"RENDER_{stage}", delta_ms, total_ms, extra)
        render_last_at = now_perf

    customer_token = resolved_target.get("customer_token")
    if not customer_token:
        await bot.finish(ev, "没有找到该玩家的大神 token，无法生成总结图。")
    resolved_target = await _ensure_resolved_target_risk_status(resolved_target)

    matches = [dict(match) for match in (matches or []) if isinstance(match, dict)]
    matches.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    if not matches:
        await bot.finish(ev, f"{title_text}没有可用于生成的对局。")
    _period_stage_log(
        "REQUEST_READY",
        extra=(
            f"title={title_text}; match_count={len(matches)}; "
            f"all_match_count={len(all_matches or []) if isinstance(all_matches, list) else 0}"
        ),
    )

    detail_pairs = await _fetch_details(customer_token, matches)
    match_awards = await _build_match_awards(customer_token, matches, detail_pairs, resolved_target, all_matches)
    stats = _build_stats(matches, detail_pairs, resolved_target)
    _period_stage_log("STATS_DONE")
    _period_stage_log("RENDER_QUEUE_START")
    image = await _run_summary_render_async(
        "period-image",
        lambda: _render_period_image(
            stats,
            resolved_target,
            matches,
            detail_pairs,
            title_text,
            all_matches=all_matches,
            match_awards=match_awards,
            render_stage_log=_period_render_stage_log,
        ),
    )
    _period_stage_log("RENDER_DONE")
    image_b64 = await _summary_png_b64_async(image, "period-image")
    _period_stage_log(
        "ENCODE_DONE",
        extra=f"payload_kb={_base64_payload_kb(image_b64)}; quality={SUMMARY_IMAGE_JPEG_QUALITY}",
    )
    await _send_summary_image(
        bot,
        ev,
        image_b64,
        image_message_formatter=image_message_formatter,
    )
    _period_stage_log("IMAGE_SENT")


async def render_season_conclusion(bot, ev, resolved_target, image_message_formatter=None):
    global _SEASON_SUMMARY_COMMAND_BUSY

    if _SEASON_SUMMARY_COMMAND_BUSY:
        await bot.finish(ev, "赛季总结正在生成中，请稍后再试。")

    _SEASON_SUMMARY_COMMAND_BUSY = True
    try:
        await _render_season_conclusion_locked(
            bot,
            ev,
            resolved_target,
            image_message_formatter=image_message_formatter,
        )
    finally:
        _SEASON_SUMMARY_COMMAND_BUSY = False


async def _render_season_conclusion_locked(
    bot,
    ev,
    resolved_target,
    image_message_formatter=None,
):
    full_id = resolved_target.get("full_id") or "Unknown Player"
    await bot.send(ev, f"正在生成 {full_id} 的赛季总结图，开始抓取本赛季对局...")

    customer_token = resolved_target.get("customer_token")
    if not customer_token:
        await bot.finish(ev, "没有找到该玩家的大神 token，无法生成赛季总结。")
    resolved_target = await _ensure_resolved_target_risk_status(resolved_target)

    matches = await _fetch_season_match_lists(customer_token)
    if not matches:
        await bot.finish(ev, "本赛季没有查到可用于总结的对局。")

    await bot.send(ev, f"已抓到 {len(matches)} 场本赛季对局，正在补充单场详情...")
    detail_pairs = await _fetch_details(customer_token, matches)
    stats = _build_stats(matches, detail_pairs, resolved_target)
    image = await _run_summary_render_sync(
        "season-image",
        _render_season_image,
        stats,
        resolved_target,
    )
    await _send_summary_image(
        bot,
        ev,
        await _summary_png_b64_async(image, "season-image"),
        image_message_formatter=image_message_formatter,
    )


async def render_season_conclusion_placeholder(
    bot,
    ev,
    resolved_target,
    image_message_formatter=None,
):
    await render_season_conclusion(
        bot,
        ev,
        resolved_target,
        image_message_formatter=image_message_formatter,
    )
