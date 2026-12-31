from __future__ import annotations

from ..appreciation import load_appreciation_icon
from ..stat_icons import draw_stat_icon
from ..map_modes import draw_map_mode_icon
from ..match_performance import GRADE_HINT, score_match, score_text

from ..subroles import draw_subrole_badge, get_subrole

from ..dashen_promo import append_dashen_promo

from collections import defaultdict
from io import BytesIO
import math
import re
from typing import Any, Dict, List, Optional, Sequence

try:
    from overstats.src.constants.ranks import get_rank_score
    from overstats.src.modules.dashen_summary.runtime.db import IDPoolDB
    from overstats.src.client.apiclient import _find_cached_remote_image_path
    from overstats.src.modules.dashen_summary.runtime.stat_reference import (
        HERO_AVG_SKIP_VALUE_GUIDS,
        classify_hero_average_band,
        get_cached_statmap_summary,
        get_hero_avg_percent_guids,
        is_hero_avg_percent_stat,
        is_hero_avg_raw_stat,
        normalize_dashen_hero_stat_value,
        normalize_hero_rank_score,
    )
except ModuleNotFoundError:
    from src.constants.ranks import get_rank_score
    from src.client.apiclient import _find_cached_remote_image_path
    from src.modules.dashen_summary.runtime.db import IDPoolDB
    from src.modules.dashen_summary.runtime.stat_reference import (
        HERO_AVG_SKIP_VALUE_GUIDS,
        classify_hero_average_band,
        get_cached_statmap_summary,
        get_hero_avg_percent_guids,
        is_hero_avg_percent_stat,
        is_hero_avg_raw_stat,
        normalize_dashen_hero_stat_value,
        normalize_hero_rank_score,
    )

try:
    from overstats.src.modules.risk_status import draw_risk_status_badge, measure_risk_status_badge
except ModuleNotFoundError:
    from src.modules.risk_status import draw_risk_status_badge, measure_risk_status_badge

from ..dashen_stat_supplements import is_per_second_stat
from .accolades import CONTEST_TIME_GUID, FINAL_HIT_GUID, OBJECTIVE_TIME_GUID, Accolade, select_accolades
from .scoreboard import (
    active_match, likely_departure as _likely_departure, match_stat as _match_stat,
    personal_ranks, result_code, verified_score,
)
from .render import (
    RenderedImage,
    _cached_path_for_url,
    _extract_player_perks,
    _find_hero,
    _find_map,
    _fit_text,
    _font,
    _font_chinese,
    _font_en_oblique,
    _font_meta,
    _font_num_display,
    _hero_icon_url,
    _load_role_icon_asset,
    _load_ow_config,
    _paste_map_image,
    _paste_perk_icon,
    _perk_guid_candidates,
    _perk_lookup,
    _perk_region,
    _resize_image,
    _resolve_player_hero,
    _role_label,
    _text_size,
    _text_width,
)


MATCH_STATS_DB = IDPoolDB()
GAME_TIME_GUID = "603482350067646497"
KILL_GUID = "603482350067646495"
ASSIST_GUID = "603482350067648392"
DEATH_GUID = "603482350067646506"
TITLE_COLOR_RE = re.compile(r"^#([0-9A-Fa-f]{6})$")
MAX_GROUP_TITLES_PER_PLAYER = 3
HIGHLIGHT_COLORS = {
    "above_median": (96, 216, 135, 255),
    "top20": (90, 169, 255, 255),
    "top10": (177, 135, 255, 255),
    "top5": (255, 176, 74, 255),
    "top2": (255, 220, 120, 255),
}


def _pil_to_rendered(image: Any, *, add_promo: bool = True) -> RenderedImage:
    output = BytesIO()
    if add_promo:
        image = append_dashen_promo(image)
    image.convert("RGB").save(output, format="PNG", optimize=True)
    return RenderedImage(content=output.getvalue())


def _open_rendered(rendered: RenderedImage) -> Any:
    from PIL import Image

    with Image.open(BytesIO(rendered.content)) as image:
        return image.convert("RGBA")


def _measure(draw: Any, text: Any, font: Any) -> int:
    return _text_width(draw, str(text or ""), font)


def _normalize_title_color(raw_color: Any) -> Optional[str]:
    text = str(raw_color or "").strip()
    match = TITLE_COLOR_RE.fullmatch(text)
    if not match:
        return None
    return f"#{match.group(1).upper()}"


def _contrast_text_color(bg_hex: Any) -> tuple[int, int, int]:
    normalized = _normalize_title_color(bg_hex) or "#4B5563"
    red = int(normalized[1:3], 16)
    green = int(normalized[3:5], 16)
    blue = int(normalized[5:7], 16)
    luminance = 0.299 * red + 0.587 * green + 0.114 * blue
    return (24, 28, 38) if luminance >= 186 else (255, 255, 255)


def _group_titles(bnet_id: Any) -> list[dict[str, Any]]:
    cache_key = str(bnet_id or "").strip()
    if not cache_key or cache_key.lower() == "none":
        return []
    try:
        return MATCH_STATS_DB.get_group_titles(cache_key) or []
    except Exception:
        return []


def _truncate(draw: Any, text: Any, font: Any, max_width: int, suffix: str = "...") -> str:
    content = str(text or "")
    if max_width <= 0:
        return ""
    if _text_size(draw, content, font)[0] <= max_width:
        return content
    suffix_w = _text_size(draw, suffix, font)[0]
    if suffix_w >= max_width:
        return content[:1]
    built = ""
    for char in content:
        candidate = built + char
        if _text_size(draw, candidate, font)[0] + suffix_w > max_width:
            break
        built = candidate
    return (built or content[:1]) + suffix


def _fit_font_for_badge(draw: Any, text: str, max_text_width: int, max_size: int, min_size: int) -> Any:
    for size in range(max_size, min_size - 1, -1):
        font = _font(size)
        if _text_size(draw, text, font)[0] <= max_text_width:
            return font
    return _font(min_size)


def _draw_title_badges(
    draw: Any,
    title_list: Sequence[dict[str, Any]],
    start_x: int,
    center_y: int,
    max_x: int,
    *,
    badge_height: int = 24,
    badge_gap: int = 8,
    max_badge_width: int = 118,
    min_badge_width: int = 44,
    padding_x: int = 10,
    max_font_size: int = 14,
    min_font_size: int = 10,
) -> None:
    curr_x = int(start_x)
    top = int(center_y - badge_height / 2)
    for title_item in (title_list or [])[:MAX_GROUP_TITLES_PER_PLAYER]:
        badge_text = str((title_item or {}).get("title") or "").strip()
        if not badge_text:
            continue
        available_width = min(max_badge_width, int(max_x) - curr_x)
        if available_width < min_badge_width:
            break
        fill_hex = _normalize_title_color((title_item or {}).get("color")) or "#4B5563"
        font = _fit_font_for_badge(draw, badge_text, max(8, available_width - padding_x * 2), max_font_size, min_font_size)
        display_text = _truncate(draw, badge_text, font, max(8, available_width - padding_x * 2))
        text_w, text_h = _text_size(draw, display_text, font)
        badge_width = min(available_width, max(min_badge_width, int(text_w + padding_x * 2)))
        draw.rounded_rectangle((curr_x, top, curr_x + badge_width, top + badge_height), radius=min(8, badge_height // 2), fill=fill_hex)
        draw.text((curr_x + (badge_width - text_w) / 2, top + (badge_height - text_h) / 2), display_text, font=font, fill=_contrast_text_color(fill_hex))
        curr_x += badge_width + badge_gap


def decorate_image_with_player_title_header(
    base_image: Any,
    player_name: str,
    bnet_id: Any = None,
    subtitle: str = "",
    risk_status: Any = None,
) -> Any:
    from PIL import Image, ImageDraw

    if base_image is None:
        return None
    source = base_image.convert("RGBA") if getattr(base_image, "mode", "") != "RGBA" else base_image
    header_height = 88
    canvas = Image.new("RGBA", (source.width, source.height + header_height), (18, 22, 30, 255))
    canvas.paste(source, (0, header_height), source)
    draw = ImageDraw.Draw(canvas)
    font_name = _font_chinese(32)
    font_sub = _font_chinese(18)

    raw_name = str(player_name or "").strip()
    display_name = raw_name
    sub_parts: List[str] = []
    if "#" in raw_name:
        tag, num = raw_name.split("#", 1)
        display_name = tag.strip() or raw_name
        if num.strip():
            sub_parts.append(f"#{num.strip()}")
    if subtitle:
        sub_parts.append(str(subtitle).strip())

    draw.text((24, 12), display_name, font=font_name, fill=(255, 255, 255, 255))
    name_width = _measure(draw, display_name, font_name)
    badge_x = 24 + name_width + 12
    badge_width, _ = draw_risk_status_badge(
        draw,
        badge_x,
        19,
        risk_status,
        font=_font_chinese(12),
        compact=True,
        padding_x=7,
        padding_y=3,
        max_width=132,
    )
    title_list = _group_titles(bnet_id)
    if title_list:
        title_x = badge_x + badge_width + 10 if badge_width else 24 + name_width + 18
        _draw_title_badges(draw, title_list, title_x, 30, canvas.width - 24, badge_height=28, badge_gap=10, max_badge_width=138, min_badge_width=58, max_font_size=16, min_font_size=11)
    if sub_parts:
        draw.text((24, 54), " | ".join(sub_parts), font=font_sub, fill=(180, 185, 195, 255))
    draw.line([(0, header_height - 1), (canvas.width, header_height - 1)], fill=(55, 61, 74, 255), width=1)
    return canvas


def decorate_rendered_image_header(
    rendered: RenderedImage,
    player_name: str,
    bnet_id: Any = None,
    subtitle: str = "",
    risk_status: Any = None,
) -> RenderedImage:
    return _pil_to_rendered(
        decorate_image_with_player_title_header(
            _open_rendered(rendered),
            player_name,
            bnet_id=bnet_id,
            subtitle=subtitle,
            risk_status=risk_status,
        ),
        add_promo=False,  # The input render already contains its footer.
    )


def _load_icon_rgba(url: str, *, size: Optional[tuple[int, int]]) -> Any:
    from PIL import Image

    path = _cached_path_for_url(url, ("heroes", "misc", "maps", "perk", "hero_perks"))
    if (not path or not path.exists()) and url:
        path = _find_cached_remote_image_path(url)
    if not path or not path.exists():
        return None
    try:
        with Image.open(path) as raw_icon:
            icon = raw_icon.convert("RGBA")
            return _resize_image(icon, size) if size else icon
    except Exception:
        return None


def _match_hero_art(info: dict[str, Any], hero: dict[str, Any], size: int) -> Any:
    from PIL import Image
    from ..dashen_profile.progression import hero_art

    # Match records don't carry progression levels. Use a neutral frame.
    guid = info.get("heroGuid") or hero.get("heroGuid") or hero.get("heroId")
    art = hero_art(str(guid), 0, lambda: _load_icon_rgba(_hero_icon_url(info, hero), size=None))
    return art.resize((size, size), Image.Resampling.LANCZOS)


def build_target_hero_icons(hero_list: Sequence[dict[str, Any]], *, size: int = 36) -> list[Any]:
    icons = []
    config = _load_ow_config()
    for hero in list(hero_list or [])[:6]:
        hero_info = _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
        icons.append(_match_hero_art(hero_info, hero, size))
    return icons


def _format_stat_value(value: Any, value_text: str = "", value_guid: Any = None) -> str:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value or "-")
    if is_per_second_stat(value_guid):
        numeric *= 600
    if is_hero_avg_percent_stat(value_text):
        percent = numeric * 100 if abs(numeric) <= 1 else numeric
        text = f"{percent:.1f}"
        if text.endswith(".0"):
            text = text[:-2]
        return f"{text}%"
    if is_hero_avg_raw_stat(value_text, value_guid) or abs(numeric) >= 100:
        return f"{int(round(numeric)):,}"
    text = f"{numeric:.2f}"
    if text.endswith(".00"):
        text = text[:-3]
    elif text.endswith("0"):
        text = text[:-1]
    return text


def _format_avg_value(value: Any, value_text: str = "") -> str:
    if value is None:
        return "-"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value)
    if is_hero_avg_percent_stat(value_text):
        return f"{numeric:.1%}"
    if abs(numeric) >= 100:
        return f"{int(round(numeric)):,}"
    text = f"{numeric:.1f}"
    return text[:-2] if text.endswith(".0") else text


def _hero_attr_lookup(config: Dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = defaultdict(dict)
    for item in config.get("heroAttrList", []) or []:
        hero_guid = str(item.get("heroGuid") or "")
        value_guid = str(item.get("valueGuid") or "")
        if hero_guid and value_guid:
            lookup[hero_guid][value_guid] = item
    return lookup


def _build_hero_average_comparison(
    config: Dict[str, Any],
    hero_guid: Any,
    stat_map: Dict[str, Any],
    user_time_sec: Any,
    rank_score: Any = None,
) -> dict[str, dict[str, Any]]:
    hero_guid = str(hero_guid or "")
    if not hero_guid or not stat_map:
        return {}
    stat_guids = [str(guid) for guid in stat_map.keys()]
    rank_bucket = normalize_hero_rank_score(rank_score)
    rank_buckets = [rank_bucket] if rank_bucket is not None else None
    ratio_stat_guids = get_hero_avg_percent_guids(config, stat_guids)
    references = get_cached_statmap_summary(
        MATCH_STATS_DB,
        hero_guid,
        stat_guids,
        rank_buckets,
        ratio_stat_guids,
        rank_bucket is not None,
    )
    attr_lookup = _hero_attr_lookup(config).get(hero_guid, {})
    results = {}
    for guid, raw_value in (stat_map or {}).items():
        guid = str(guid)
        if guid in HERO_AVG_SKIP_VALUE_GUIDS:
            continue
        attr = attr_lookup.get(guid, {})
        normalized = normalize_dashen_hero_stat_value(raw_value, user_time_sec, attr.get("valueText", ""), guid)
        if normalized is None:
            continue
        ref = references.get((guid, rank_bucket)) or references.get((guid, None))
        if not ref:
            continue
        if guid == DEATH_GUID:
            if ref.get("bottom2") is not None and normalized <= ref["bottom2"]:
                band = "top2"
            elif ref.get("bottom5") is not None and normalized <= ref["bottom5"]:
                band = "top5"
            elif ref.get("bottom10") is not None and normalized <= ref["bottom10"]:
                band = "top10"
            elif ref.get("bottom20") is not None and normalized <= ref["bottom20"]:
                band = "top20"
            elif ref.get("avg") is not None and normalized < ref["avg"]:
                band = "above_median"
            else:
                band = "below_median"
        else:
            band = classify_hero_average_band(normalized, ref)
        results[guid] = {"band": band, "avg": ref.get("avg"), "normalized": normalized}
    return results


def _hero_stat_rows(
    config: Dict[str, Any],
    hero: dict[str, Any],
    *,
    rank_info: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    hero_guid = str(hero.get("heroGuid") or hero.get("heroId") or "")
    stat_map = hero.get("statMap", {}) or {}
    if not hero_guid or not stat_map:
        return []
    attr_lookup = _hero_attr_lookup(config).get(hero_guid, {})
    compare_map = _build_hero_average_comparison(
        config,
        hero_guid,
        stat_map,
        stat_map.get(GAME_TIME_GUID, 0),
        get_rank_score(rank_info or {}),
    )
    preferred_order = {KILL_GUID: 0, ASSIST_GUID: 1, DEATH_GUID: 2, FINAL_HIT_GUID: 3}
    rows = []
    for raw_guid, raw_value in stat_map.items():
        guid = str(raw_guid)
        attr = attr_lookup.get(guid, {})
        label = str(attr.get("valueText") or guid)
        value_type = str(attr.get("valueType") or "")
        compare = compare_map.get(guid) or {}
        ratio = None
        try:
            if compare.get("avg") and compare.get("normalized") is not None:
                ratio = float(compare["normalized"]) / float(compare["avg"])
        except (TypeError, ValueError, ZeroDivisionError):
            ratio = None
        rows.append(
            {
                "guid": guid,
                "label": label,
                "hero_guid": hero_guid,
                "value_text": _format_stat_value(raw_value, label, guid),
                "value_type": value_type,
                "band": compare.get("band", "unknown"),
                "avg_text": _format_avg_value(compare.get("avg"), label),
                # Normalized value over the reference average; drives the delta and mini bar.
                "avg_ratio": ratio if ratio is not None and math.isfinite(ratio) and ratio >= 0 else None,
                "lower_is_better": guid == DEATH_GUID,
            }
        )

    def sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
        if item["guid"] in preferred_order:
            return (0, preferred_order[item["guid"]], item["guid"])
        if "common" in item["value_type"].lower():
            group = 1
        elif "special" in item["value_type"].lower():
            group = 2
        else:
            group = 3
        return (group, 0, item["label"])

    rows.sort(key=sort_key)
    return rows


LATIN_RUN_RE = re.compile(r"([!-~](?:[ !-~]*[!-~])?)")
DELTA_UP = (96, 216, 135, 255)
DELTA_DOWN = (236, 112, 99, 255)


FALLBACK_STAT_LABELS = {
    KILL_GUID: "消灭",
    ASSIST_GUID: "助攻",
    DEATH_GUID: "阵亡",
    FINAL_HIT_GUID: "最后一击",
    GAME_TIME_GUID: "游戏时间",
    "603482350067647671": "对英雄伤害量",
    "603482350067646913": "治疗量",
    "603482350067648397": "抵挡伤害量",
    CONTEST_TIME_GUID: "目标争夺时间",
    OBJECTIVE_TIME_GUID: "目标攻防时间",
    "603482350067646509": "单独消灭",
}


def _display_label(row: dict[str, Any]) -> str:
    """Stats missing from the config come through labelled with their raw id."""
    label = str(row.get("label") or "")
    if label.isdigit():
        return FALLBACK_STAT_LABELS.get(str(row.get("guid") or label), "未知数据")
    return label


def _mixed_runs(text: Any, size: int) -> list[tuple[str, Any]]:
    """simhei draws Latin and digits wide and spaced out; give ASCII runs the Latin face."""
    return [
        (part, _font_meta(size) if LATIN_RUN_RE.fullmatch(part) else _font_chinese(size))
        for part in LATIN_RUN_RE.split(str(text or ""))
        if part
    ]


def _mixed_width(draw: Any, text: Any, size: int) -> int:
    return int(sum(draw.textlength(part, font=font) for part, font in _mixed_runs(text, size)))


def _draw_mixed(draw: Any, xy: tuple[float, float], text: Any, size: int, fill: Any) -> int:
    """Draw like a top-left anchored simhei string, with every run on the CJK baseline."""
    x, y = xy
    baseline = y + _font_chinese(size).getmetrics()[0]
    for part, font in _mixed_runs(text, size):
        draw.text((x, baseline), part, font=font, fill=fill, anchor="ls")
        x += draw.textlength(part, font=font)
    return int(x - xy[0])


def _draw_legend(draw: Any, x: int, y: int, font: Any) -> None:
    legend = [
        ("颜色说明：", (185, 194, 210, 255)),
        ("高于均值", HIGHLIGHT_COLORS["above_median"]),
        ("  前20%", HIGHLIGHT_COLORS["top20"]),
        ("  前10%", HIGHLIGHT_COLORS["top10"]),
        ("  前5%", HIGHLIGHT_COLORS["top5"]),
        ("  前2%", HIGHLIGHT_COLORS["top2"]),
        ("  阵亡反向", (185, 194, 210, 255)),
    ]
    current_x = x
    for text, color in legend:
        current_x += _draw_mixed(draw, (current_x, y), text, int(getattr(font, "size", 14)), color)


def _draw_player_portrait(
    image: Any, name: str, icon_url: str, x: int, y: int, size: int,
) -> None:
    from PIL import Image, ImageDraw, ImageOps

    draw = ImageDraw.Draw(image)
    border = max(2, round(size / 28))
    inner = size - 2 * border
    draw.rounded_rectangle((x, y, x + size - 1, y + size - 1), radius=round(size / 18), fill="white")
    portrait = _load_icon_rgba(icon_url, size=None) if icon_url else None
    if portrait is not None:
        portrait = ImageOps.fit(portrait, (inner, inner), method=Image.Resampling.LANCZOS)
        image.alpha_composite(portrait, (x + border, y + border))
    else:
        draw.rounded_rectangle((x + border, y + border, x + size - border - 1, y + size - border - 1),
                               radius=3, fill="#496485")
        draw.text((x + size // 2, y + size // 2), name[0].upper(), anchor="mm",
                  font=_font_chinese(round(size * 3 / 7)), fill="white")


def _draw_player_card(
    image: Any, config: dict[str, Any], player_name: str, card: dict[str, Any],
    *, map_guid: Any, bnet_id: Any, risk_status: Any, subtitle: str = "",
    map_image: Any = None, reserve_right: int = 0,
) -> None:
    from PIL import Image, ImageDraw, ImageOps

    # Fade the map into a solid background behind the name and badges.
    banner = Image.new("RGBA", (image.width, 110), "#2E425F")
    scenery = Image.new("RGBA", (image.width * 2 // 3, banner.height), "#466589")
    if map_image is not None:
        scenery = ImageOps.fit(map_image.convert("RGBA"), scenery.size, method=Image.Resampling.LANCZOS)
    else:
        _paste_map_image(scenery, _find_map(config, map_guid), (0, 0), scenery.size)
    fade = Image.new("L", (scenery.width, 1))
    fade.putdata([min(205, x * 255 // scenery.width) for x in range(scenery.width)])
    banner.paste(scenery, (image.width - scenery.width, 0), fade.resize(scenery.size))
    image.paste(banner, (0, 0))
    draw = ImageDraw.Draw(image)

    name, _, number = str(player_name or "").strip().partition("#")
    name = name.strip() or "本场玩家"
    _draw_player_portrait(image, name, str(card.get("icon") or "").strip(), 28, 20, 112)

    name_font = _font_en_oblique(58) if name.isascii() else _font_chinese(40)
    label = _fit_text(draw, name.upper() if name.isascii() else name, name_font, 390)
    left, top, right, bottom = draw.textbbox((0, 0), label, font=name_font)
    draw.text((160 - left, 42 - (top + bottom) // 2), label, font=name_font, fill="white")
    x = 160 + right - left + 12
    if number.strip():
        tag_font = _font_en_oblique(29)
        tag = _fit_text(draw, "#" + number.strip(), tag_font, 106)
        draw.text((x, 52), tag, font=tag_font, anchor="lm", fill="#CBDBEE")
        x += _text_width(draw, tag, tag_font) + 12
    appreciation = load_appreciation_icon(config, card.get("level"), 48)
    if appreciation is not None:
        image.alpha_composite(appreciation, (x, 18))
        x += appreciation.width + 12
    risk_w, _ = draw_risk_status_badge(
        draw, x, 30, risk_status, font=_font_chinese(12), compact=True,
        padding_x=7, padding_y=3, max_width=132,
    )
    if risk_w:
        x += risk_w + 10
    _draw_title_badges(draw, _group_titles(bnet_id), x, 42, image.width - 28 - reserve_right,
                       badge_height=28, max_badge_width=138, max_font_size=16)
    title = subtitle or str(card.get("title") or "").strip()
    if not title or title == "无头衔":
        title = "对局详细数据"
    title_font = _font_chinese(21)
    draw.text((160, 84), _fit_text(draw, title, title_font, 520),
              font=title_font, anchor="lm", fill="#91DEFF")


def render_player_hero_detail(
    player_name: str,
    player_detail: dict[str, Any],
    *,
    match_game_time_sec: Any = None,
    regions: list | None = None,
    player_card: dict[str, Any] | None = None,
    map_guid: Any = None,
    bnet_id: Any = None,
    risk_status: Any = None,
) -> RenderedImage:
    from PIL import Image, ImageDraw

    config = _load_ow_config()
    hero_list = list(player_detail.get("heroList") or [])
    hero_list.sort(key=lambda item: float((item.get("statMap") or {}).get(GAME_TIME_GUID, 0) or 0), reverse=True)

    card_width = 1140
    page_padding = 28
    card_gap = 18
    grid_gap = 14
    # Tall enough for the value with its average beneath it, without the two overlapping.
    stat_row_h = 48
    stat_tile_h = 43
    # Right-hand columns of each stat tile: value/average, vs-average delta, mini bar.
    stat_value_w = 86
    stat_delta_w = 62
    stat_bar_w = 66
    # Same-play reports supply their own header. An empty card still shows the player.
    has_player_card = player_card is not None
    content_y = 164 if has_player_card else page_padding + 62

    layout_rows = []
    total_height = content_y
    for hero in hero_list:
        stat_rows = _hero_stat_rows(config, hero, rank_info=player_detail.get("rankInfo") or {})
        rows_per_col = max(1, math.ceil(len(stat_rows) / 2))
        # Bottom inset matches the 20px side inset of the stat grid.
        block_h = 107 + rows_per_col * stat_row_h
        layout_rows.append((hero, stat_rows, block_h))
        total_height += block_h + card_gap
    total_height += (page_padding - card_gap) if hero_list else 130

    image = Image.new("RGBA", (card_width, total_height), (18, 22, 30, 255))
    draw = ImageDraw.Draw(image, "RGBA")
    if player_card is not None:
        _draw_player_card(image, config, player_name, player_card, map_guid=map_guid,
                          bnet_id=bnet_id, risk_status=risk_status)
    elif hero_list:
        draw.text((page_padding, 20), "对局详细数据", font=_font_chinese(28), fill="white")
    else:
        draw.text((36, 38), f"{player_name} 对局详细", font=_font_chinese(32), fill="white")
    if not hero_list:
        draw.text((36, content_y + 20), "这场没有可用的英雄详细数据。", font=_font_chinese(22), fill=(200, 208, 220, 255))
        return _pil_to_rendered(image)

    _draw_legend(draw, 160 if has_player_card else page_padding, content_y - 32, _font_chinese(16))
    count_y = content_y - 24 if has_player_card else 35
    draw.text((card_width - page_padding, count_y), f"{len(hero_list)} 位英雄", anchor="rm",
              font=_font_chinese(18), fill=(177, 207, 232))

    hero_lookup = {str(hero.get("heroGuid")): hero for hero in config.get("heroList", []) or [] if hero.get("heroGuid")}
    perk_lookup = _perk_lookup(config)
    y = content_y
    for hero, stat_rows, block_h in layout_rows:
        box = (page_padding, y, card_width - page_padding, y + block_h)
        draw.rounded_rectangle(box, radius=16, fill=(33, 38, 52, 255), outline=(72, 90, 118, 180), width=2)
        header_box = (box[0], box[1], box[2], box[1] + 78)
        draw.rounded_rectangle(header_box, radius=16, fill=(43, 50, 66, 255))
        draw.rectangle((header_box[0], header_box[1] + 52, header_box[2], header_box[3]), fill=(43, 50, 66, 255))

        hero_guid = str(hero.get("heroGuid") or hero.get("heroId") or "")
        hero_info = hero_lookup.get(hero_guid) or _find_hero(config, hero_guid)
        hero_name = hero_info.get("name") or hero_guid or "未知英雄"
        role_type = str(hero_info.get("roleType") or "").lower()
        role_fill = {"tank": (76, 157, 255, 230), "dps": (255, 122, 94, 230), "healer": (88, 199, 126, 230)}.get(role_type, (148, 154, 170, 220))
        icon = _load_icon_rgba(_hero_icon_url(hero_info, hero), size=(54, 54))
        if icon is not None:
            image.paste(icon, (box[0] + 20, box[1] + 12), icon)
        draw_subrole_badge(image, hero_info, box[0]+54, box[1]+46, 22)
        role_icon = _load_role_icon_asset(role_type, size=(30, 30))
        hero_text_x = box[0] + 178
        if role_icon is not None:
            image.paste(role_icon, (box[0] + 98, box[1] + 17), role_icon)
            hero_text_x = box[0] + 144
        else:
            draw.rounded_rectangle((box[0] + 92, box[1] + 19, box[0] + 162, box[1] + 45), radius=12, fill=role_fill)
            draw.text((box[0] + 111, box[1] + 22), (role_type[:1] or "?").upper(), font=_font_meta(16), fill=(255, 255, 255))
        draw.text((hero_text_x, box[1] + 14), hero_name, font=_font_chinese(26), fill=(250, 252, 255, 255))

        hero_time = float((hero.get("statMap") or {}).get(GAME_TIME_GUID, 0) or 0)
        if match_game_time_sec:
            try:
                ratio = max(0.0, min(1.0, hero_time / float(match_game_time_sec)))
            except (TypeError, ValueError, ZeroDivisionError):
                ratio = 0.0
            time_line = f"{int(hero_time // 60):02d}:{int(hero_time % 60):02d}  |  {ratio * 100:.1f}%"
        else:
            time_line = f"{int(hero_time // 60):02d}:{int(hero_time % 60):02d}"
        draw.text((hero_text_x, box[1] + 48), time_line, font=_font_num_display(15), fill=(186, 196, 212, 255))

        compared = [r for r in stat_rows if r["avg_ratio"] is not None]
        better = sum(r["avg_ratio"] < 1 if r["lower_is_better"] else r["avg_ratio"] > 1 for r in compared)
        summary = f"{len(stat_rows)} 项数据"
        if compared:
            summary += f"   ·   {better}/{len(compared)} 项优于均值"
        draw.text((box[2] - 152, y + 38), summary, anchor="rm", font=_font_chinese(17), fill=(203, 218, 237))
        if match_game_time_sec and ratio > 0:
            draw.rectangle((box[0], y + 76, box[0] + round((box[2] - box[0]) * ratio), y + 78), fill=role_fill)
        if regions is not None:
            fields = {"出场时间": time_line, "统计项": len(stat_rows)}
            if compared:
                fields["优于均值"] = f"{better} / {len(compared)}"
            regions.append({"box": [box[0], y, box[2] - box[0], 78], "title": hero_name, "fields": fields})

        perks = _extract_player_perks(hero)
        for perk_index, perk in enumerate(list(perks or [])[:2]):
            px = box[2] - 124 + perk_index * 48
            py = box[1] + 18
            _perk_region(regions, [px, py, 42, 42], perk_lookup, perk)
            draw.rounded_rectangle((px, py, px + 42, py + 42), radius=10, fill=(240, 244, 250, 255))
            if not _paste_perk_icon(image, _perk_icon_url(perk_lookup, perk), (px + 6, py + 6), 30):
                # Icon not cached: an empty slot reads better than a blank white tile.
                draw.rounded_rectangle((px, py, px + 42, py + 42), radius=10, fill=(52, 60, 78, 255), outline=(98, 112, 136, 255), width=2)
                draw.text((px + 21, py + 22), "?", font=_font_num_display(18), fill=(150, 162, 182, 255), anchor="mm")

        inner_left = box[0] + 20
        inner_top = box[1] + 92
        inner_width = box[2] - box[0] - 40
        column_w = (inner_width - grid_gap) // 2
        for index, row in enumerate(stat_rows):
            if row["guid"] == GAME_TIME_GUID:
                row = {**row, "value_text": f"{int(hero_time // 60):02d}:{int(hero_time % 60):02d}"}
            column = index % 2
            row_index = index // 2
            row_x = inner_left + column * (column_w + grid_gap)
            row_y = inner_top + row_index * stat_row_h
            fill = (40, 45, 59, 255) if row_index % 2 == 0 else (33, 38, 50, 255)
            draw.rounded_rectangle((row_x, row_y, row_x + column_w, row_y + stat_tile_h), radius=8, fill=fill)
            value_color = HIGHLIGHT_COLORS.get(row["band"], (246, 248, 255, 255))
            has_avg = row["avg_text"] not in {"", "-"}
            ratio = row.get("avg_ratio") if has_avg else None
            if regions is not None:
                fields = {"本场": row["value_text"]}
                if has_avg:
                    fields["参考均值"] = row["avg_text"]
                if ratio is not None:
                    fields["相对均值"] = f"{(ratio - 1) * 100:+.1f}%"
                regions.append({"box": [row_x, row_y, column_w, stat_tile_h],
                                "title": f"{hero_name} · {row['label']}", "fields": fields})
            value_right = row_x + column_w - 14
            delta_right = value_right - stat_value_w - 10
            bar_right = delta_right - stat_delta_w - 10
            bar_left = bar_right - stat_bar_w
            label_limit = (bar_left if ratio is not None else value_right - stat_value_w) - row_x - 24
            draw_stat_icon(draw, row_x + 10, row_y + stat_tile_h // 2, 23, _display_label(row),
                           hero=row.get("hero_guid"), guid=row.get("guid"))
            draw.text((row_x + 38, row_y + stat_tile_h // 2), _fit_text(draw, _display_label(row), _font_chinese(16), max(1, label_limit - 26)), font=_font_chinese(16), fill=(194, 202, 216, 255), anchor="lm")
            value_y = row_y + 2 if has_avg else row_y + (stat_tile_h - 19) // 2
            draw.text((value_right, value_y), row["value_text"], font=_font_num_display(18), fill=value_color, anchor="ra")
            if has_avg:
                avg_font = _font_num_display(12)
                avg_y = row_y + stat_tile_h - 3
                draw.text((value_right, avg_y), row["avg_text"], font=avg_font, fill=(150, 160, 175, 255), anchor="rd")
                avg_w = draw.textlength(row["avg_text"], font=avg_font)
                draw.text((value_right - avg_w - 4, avg_y), "均值", font=_font_chinese(12), fill=(150, 160, 175, 255), anchor="rd")
            if ratio is not None:
                # Thin track: the tick marks the average, the fill reaches 2x average at most.
                mid_y = row_y + stat_tile_h // 2
                draw.rounded_rectangle((bar_left, mid_y - 3, bar_right, mid_y + 3), radius=3, fill=(24, 28, 38, 255))
                fill_w = int(stat_bar_w * min(ratio, 2.0) / 2.0)
                bar_color = value_color if row["band"] in HIGHLIGHT_COLORS else (112, 122, 140, 255)
                if fill_w >= 6:
                    draw.rounded_rectangle((bar_left, mid_y - 3, bar_left + fill_w, mid_y + 3), radius=3, fill=bar_color)
                tick_x = bar_left + stat_bar_w // 2
                draw.line((tick_x, mid_y - 6, tick_x, mid_y + 6), fill=(210, 216, 228, 200), width=2)
                change = ratio - 1.0
                better = change < 0 if row.get("lower_is_better") else change > 0
                if abs(change) < 0.005:
                    delta_text, delta_color = "±0%", (150, 160, 175, 255)
                else:
                    pct = min(abs(change) * 100, 999)
                    delta_text = f"{'▲' if change > 0 else '▼'}{pct:.0f}%"
                    delta_color = DELTA_UP if better else DELTA_DOWN
                arrow, number = (delta_text[0], delta_text[1:]) if delta_text[0] in "▲▼" else ("", delta_text)
                number_font = _font_num_display(12)
                draw.text((delta_right, mid_y), number, font=number_font, fill=delta_color, anchor="rm")
                if arrow:
                    draw.text((delta_right - draw.textlength(number, font=number_font) - 2, mid_y), arrow, font=_font_chinese(12), fill=delta_color, anchor="rm")
        y += block_h + card_gap

    return _pil_to_rendered(image)


def _perk_icon_url(perk_lookup: Dict[str, Dict[str, Any]], perk: Any) -> str:
    """Perks arrive as ids or dicts; resolve them to an icon URL the way the scoreboard does."""
    for candidate in _perk_guid_candidates(perk):
        icon = (perk_lookup.get(candidate) or {}).get("icon")
        if icon:
            return str(icon)
    if isinstance(perk, dict):
        return str(perk.get("icon") or "")
    return ""


def _waterfall_players(details: Sequence[dict[str, Any]], match: dict[str, Any]) -> list[dict[str, Any]]:
    """Join leavers from the scoreboard even if their personal report is unavailable."""
    players = [dict(item) for item in details if isinstance(item, dict) and item.get("heroList")]
    by_id = {(p.get("team_type"), str(p["bnet_id"])): p for p in players if p.get("bnet_id")}
    by_tag = {(p.get("team_type"), str(p["name"]).strip().casefold()): p for p in players if p.get("name")}
    for key, team in (("teammateList", "teammate"), ("enemyList", "enemy")):
        for row in match.get(key) or []:
            if not isinstance(row, dict) or not _likely_departure(row):
                continue
            bnet_id = str(row.get("bnetId") or "").strip()
            name = str(row.get("name") or "").strip()
            player = by_id.get((team, bnet_id)) or by_tag.get((team, name.casefold()))
            if player is None:
                player = {
                    "name": name or "匿名玩家", "team_type": team, "bnet_id": bnet_id,
                    "riskStatus": row.get("riskStatus"), "heroList": [],
                }
                players.append(player)
            player["departure"] = row
    return players


def _draw_accolades(image: Any, draw: Any, picks: list[Accolade], complete: bool,
                    config: dict, x: int, y: int, columns: int, card_h: int, gap: int) -> None:
    """Keep each team's two highlights together on narrow reports."""
    title_face = _font_chinese(25)
    draw.text((x, y + 15), "高光", font=title_face, fill="#FFC66E", anchor="lm")
    title_x = x + _text_width(draw, "高光", title_face)
    draw.text((title_x, y + 15), "表现", font=title_face, fill="#F5F7FA", anchor="lm")
    note = "记分板与英雄明细" if complete else "按记分板选取"
    face = _font_chinese(15)
    badge_x = title_x + _text_width(draw, "表现", title_face) + 14
    end = badge_x + _text_width(draw, note, face) + 18
    draw.rounded_rectangle((badge_x, y + 2, end, y + 29), radius=5, fill="#3D352D")
    draw.text((badge_x + 9, y + 15), note, font=face, fill="#FFCB81", anchor="lm")
    draw.line((end + 16, y + 15, image.width - x, y + 15), fill="#33455C", width=1)

    available = image.width - x * 2 + gap
    for index, pick in enumerate(picks):
        row, col = divmod(index, columns)
        left = x + available * col // columns
        right = x + available * (col + 1) // columns - gap - 1
        top = y + 44 + row * (card_h + gap)
        ally = pick.team == "teammate"
        fill = "#284956" if ally else "#553642"
        accent = "#68DEC9" if ally else "#FF9199"
        team = "我方" if ally else "敌方"
        info = _find_hero(config, pick.hero)
        hero_name = str(info.get("name") or "")
        draw.rounded_rectangle((left, top, right, top + card_h - 1), radius=10, fill="#202D40")
        draw.rectangle((left, top, right, top + 46), fill=fill)
        draw.rectangle((left, top, left + 4, top + card_h - 1), fill=accent)
        image.alpha_composite(_match_hero_art(info, {"heroId": pick.hero}, card_h), (left + 3, top))

        tx = left + card_h + 10
        tag = f"{team}  ·  {hero_name}" if hero_name else team
        tag_font = _font_chinese(16)
        draw.text((right - 16, top + 23), tag, font=tag_font, fill=accent, anchor="rm")
        name = pick.name.partition("#")[0].strip() or "匿名玩家"
        name_font = _font_en_oblique(32) if name.isascii() else _font_chinese(22)
        name_limit = right - tx - 28 - _text_width(draw, tag, tag_font)
        label = _fit_text(draw, name.upper() if name.isascii() else name, name_font, name_limit)
        draw.text((tx, top + 23), label, font=name_font, fill="white", anchor="lm")

        mid = top + (46 + card_h) // 2
        value_font = _font_num_display(37) if pick.display.isascii() else _font_chinese(26)
        value_w = _text_width(draw, pick.display, value_font)
        draw.text((right - 16, mid), pick.display, font=value_font, fill=accent, anchor="rm")
        draw_stat_icon(draw, tx, mid, 24, pick.stat, hero=pick.hero, guid=pick.guid)
        label_w = right - tx - value_w - 60
        face = _fit_font_for_badge(draw, pick.stat, label_w, 20, 14)
        draw.text((tx + 32, mid), _fit_text(draw, pick.stat, face, label_w),
                  font=face, fill="#E5ECF5", anchor="lm")


def render_all_players_waterfall(
    all_player_data: Sequence[dict[str, Any]],
    *,
    match_data: dict[str, Any] | None = None,
    show_accolades: bool = False,
    match_game_time_sec: Any = None,
    player_name: str = "",
    player_card: dict[str, Any] | None = None,
    map_guid: Any = None,
    bnet_id: Any = None,
    risk_status: Any = None,
) -> RenderedImage:
    from PIL import Image, ImageDraw

    config = _load_ow_config()
    players = _waterfall_players(all_player_data, match_data or {})
    banner_offset = 124 if player_card is not None else 0

    def _draw_banner(canvas: Any) -> None:
        if player_card is None:
            return
        map_name = _find_map(config, map_guid).get("name")
        subtitle = f"全员详细数据  ·  {map_name}" if map_name else "全员详细数据"
        _draw_player_card(canvas, config, player_name, player_card, map_guid=map_guid,
                          bnet_id=bnet_id, risk_status=risk_status, subtitle=subtitle)

    if not players:
        image = Image.new("RGBA", (960, banner_offset + 180), (18, 22, 30, 255))
        _draw_banner(image)
        draw = ImageDraw.Draw(image, "RGBA")
        draw.text((32, banner_offset + 42), "暂无可渲染的全员详细数据", font=_font_chinese(28), fill=(255, 255, 255, 255))
        draw.text((32, banner_offset + 98), "本场没有抓取到足够的公开英雄详细。", font=_font_chinese(18), fill=(180, 188, 202, 255))
        return _pil_to_rendered(image)

    pad = 24
    player_w = 370
    col_gap = 12
    team_row_gap = 28
    header_h = 74
    titles = {id(player): _group_titles(player.get("bnet_id")) for player in players}
    after_title_gap = 14
    stat_row_h = 36
    stat_gap = 6
    hero_header_h = 84
    hero_gap = 10
    bottom_pad = 48
    promoted_stat_guids = {KILL_GUID, ASSIST_GUID, DEATH_GUID, GAME_TIME_GUID}

    bg_color = "#121923"
    card_color = "#202D40"
    row_color = "#2B3A50"
    teammate_color = (78, 180, 122, 255)
    enemy_color = (215, 78, 82, 255)
    text_dim = "#C1D2E6"
    text_main = (245, 247, 250, 255)

    role_order = {"tank": 0, "dps": 1, "healer": 2}
    role_badges = {
        "tank": ("T", (83, 163, 255, 255), (23, 43, 68, 255)),
        "dps": ("D", (255, 111, 103, 255), (71, 31, 30, 255)),
        "healer": ("S", (85, 214, 142, 255), (25, 63, 42, 255)),
    }
    hero_lookup = {str(hero.get("heroGuid")): hero for hero in config.get("heroList", []) or [] if hero.get("heroGuid")}

    def _player_heroes(player: dict[str, Any]) -> list[dict[str, Any]]:
        heroes = [hero for hero in list(player.get("heroList") or []) if isinstance(hero, dict)]
        heroes.sort(key=lambda item: float((item.get("statMap") or {}).get(GAME_TIME_GUID, 0) or 0), reverse=True)
        return heroes

    def _played_roles(player: dict[str, Any]) -> list[str]:
        roles = set()
        for hero in _player_heroes(player) or [player.get("departure") or {}]:
            hero_info = hero_lookup.get(str(hero.get("heroGuid") or hero.get("heroId") or "")) or _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
            role_type = str(hero_info.get("roleType") or "").lower()
            if role_type in role_order:
                roles.add(role_type)
        return sorted(roles, key=lambda item: role_order.get(item, 99))

    def _primary_role(player: dict[str, Any]) -> str:
        heroes = _player_heroes(player)
        hero = heroes[0] if heroes else player.get("departure") or {}
        hero_info = hero_lookup.get(str(hero.get("heroGuid") or hero.get("heroId") or "")) or _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
        return str(hero_info.get("roleType") or "").lower()

    def _player_sort_key(player: dict[str, Any]) -> tuple[int, str]:
        return (role_order.get(_primary_role(player), 99), str(player.get("name") or "").lower())

    def _split_name(full_name: Any) -> tuple[str, str]:
        text = str(full_name or "").strip()
        if "#" in text:
            tag, num = text.split("#", 1)
            return tag.strip() or text, f"#{num.strip()}"
        return text or "未知玩家", ""

    try:
        match_seconds = float(match_game_time_sec or 0)
    except (TypeError, ValueError):
        match_seconds = 0

    def _value_fill(band: str | None) -> tuple[int, int, int, int]:
        return HIGHLIGHT_COLORS.get(str(band or ""), text_main)

    active = [p for p in players if not p.get("departure")]
    teammates = sorted((p for p in active if p.get("team_type") == "teammate"), key=_player_sort_key)
    enemies = sorted((p for p in active if p.get("team_type") != "teammate"), key=_player_sort_key)
    leavers = sorted((p for p in players if p.get("departure")),
                     key=lambda p: (p.get("team_type") != "teammate", _player_sort_key(p)))
    title_row_h = 22 if any(titles[id(p)] for p in active) else 0
    exit_title_h = 22 if any(titles[id(p)] for p in leavers) else 0

    # Only the active teams set the output width. For unusually many leavers,
    # compose their row at normal size and downsample it once, without wrapping.
    columns = max(len(teammates), len(enemies))
    image_w = max(900, pad * 2 + columns * (player_w + col_gap) - col_gap)
    available_w = image_w - 2 * pad
    exit_w = max(player_w, (available_w + col_gap) // max(1, len(leavers)) - col_gap)
    exit_strip_w = max(available_w, len(leavers) * (player_w + col_gap) - col_gap)
    side_header = exit_w >= 2 * player_w + col_gap
    side_stats = exit_w >= 3 * player_w + 2 * col_gap
    inner_w = player_w - 20
    stat_cell_w = (inner_w - stat_gap) // 2
    label_font, value_font = _font_chinese(14), _font_num_display(16)

    def _stat_grid(rows, single_hero):
        # Short lists stay readable at full width. Pair compact metrics on longer lists.
        if single_hero and len(rows) <= 4:
            return [[row] for row in rows]
        lines = []
        can_pair = False
        for row in rows:
            width = label_font.getlength(_display_label(row)) + value_font.getlength(row["value_text"]) + 44
            if can_pair and width <= stat_cell_w:
                lines[-1].append(row)
                can_pair = False
            else:
                lines.append([row])
                can_pair = width <= stat_cell_w
        return lines

    def _hero_block_meta(player):
        blocks = []
        heroes = _player_heroes(player)
        if not heroes and player.get("departure"):
            row = player["departure"]
            return [(row, _resolve_player_hero(config, row), [], hero_header_h + hero_gap, {})]
        for hero in heroes:
            all_rows = _hero_stat_rows(config, hero, rank_info=player.get("rankInfo") or {})
            stat_rows = [row for row in all_rows if row["guid"] not in promoted_stat_guids]
            grid = _stat_grid(stat_rows, len(heroes) == 1)
            block_h = hero_header_h + len(grid) * stat_row_h + hero_gap
            if player.get("departure") and side_stats:
                block_h = max(hero_header_h, len(grid) * stat_row_h) + hero_gap
            hero_guid = str(hero.get("heroGuid") or hero.get("heroId") or "")
            hero_info = hero_lookup.get(hero_guid) or _find_hero(config, hero_guid)
            blocks.append((hero, hero_info, grid, block_h, {row["guid"]: row for row in all_rows}))
        return blocks

    layouts = {id(player): _hero_block_meta(player) for player in players}

    def _player_panel_height(player: dict[str, Any]) -> int:
        content_h = sum(block_h for _, _, _, block_h, _ in layouts[id(player)])
        if player.get("departure"):
            if side_header:
                return max(header_h + exit_title_h, content_h) + after_title_gap
            return header_h + exit_title_h + after_title_gap + content_h
        return header_h + title_row_h + after_title_gap + content_h

    def _team_row_height(team_players: Sequence[dict[str, Any]]) -> int:
        if not team_players:
            return 0
        return max(_player_panel_height(player) for player in team_players)

    def _draw_role_badge(image, draw, x0: int, y0: int, role: str) -> None:
        role_icon = _load_role_icon_asset(role, size=(20, 20))
        if role_icon is not None:
            image.paste(role_icon, (x0, y0), role_icon)
            return
        short, outline, fill = role_badges.get(role, ("?", (190, 196, 210, 255), (50, 54, 66, 255)))
        draw.rounded_rectangle((x0, y0, x0 + 20, y0 + 20), radius=5, fill=fill, outline=outline, width=1)
        draw.text((x0 + 10, y0 + 3), short, font=_font_meta(14), fill=outline, anchor="ma")

    def _draw_hero_summary(image, draw, x, y, width, hero, info, row_map, accent, *, missing=False):
        image.alpha_composite(_match_hero_art(info, hero, 88), (x - 2, y - 5))
        name = str(info.get("name") or "未知英雄")
        name_font = _font_en_oblique(29) if name.isascii() else _font_chinese(21)
        draw.text((x + 85, y + 22), _fit_text(draw, name, name_font, 122),
                  font=name_font, fill=text_main, anchor="lm")

        if missing:
            draw.text((x + 85, y + 52), "暂无英雄明细", font=_font_chinese(14), fill=text_dim, anchor="lm")
            for i, (key, label) in enumerate((("damageTaken", "承受伤害"), ("healingTaken", "受到治疗"))):
                cx = x + 206 + (2 * i + 1) * (width - 206) // 4
                value = hero.get(key)
                draw.text((cx, y + 18), label, font=_font_chinese(14), fill=text_dim, anchor="mm")
                draw.text((cx, y + 50), _format_stat_value(value) if value is not None else "—",
                          font=_font_num_display(21), fill=text_main, anchor="mm")
            return

        seconds = max(0.0, float((hero.get("statMap") or {}).get(GAME_TIME_GUID, 0) or 0))
        duration = f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"
        draw.text((x + 85, y + 48), duration, font=_font_meta(15), fill=text_dim, anchor="lm")
        if match_seconds > 0:
            ratio = seconds / match_seconds
            percent = f"{ratio * 100:.1f}".removesuffix(".0") + "%"
            draw.text((x + 195, y + 48), percent, font=_font_meta(14), fill=accent, anchor="rm")
            draw.line((x + 85, y + 63, x + 195, y + 63), width=3, fill="#40516A")
            if ratio:
                draw.line((x + 85, y + 63, x + 85 + round(110 * min(ratio, 1)), y + 63), width=3, fill=accent)

        for i, (key, label) in enumerate(((KILL_GUID, "消灭"), (ASSIST_GUID, "助攻"), (DEATH_GUID, "阵亡"))):
            row = row_map.get(key, {})
            cx = x + 213 + (width - 217) * (2 * i + 1) // 6
            if i:
                divider_x = x + 212 + (width - 217) * i // 3
                draw.line((divider_x, y + 15, divider_x, y + 61), fill="#394B61")
            draw.text((cx, y + 18), label, font=_font_chinese(14), fill=text_dim, anchor="mm")
            draw.text((cx, y + 50), row.get("value_text") or "0", font=_font_en_oblique(37),
                      fill=_value_fill(row.get("band")), anchor="mm")

    def _draw_player_column(image, draw, player, x, y, row_h, width=player_w):
        # Give sparse stats more breathing room, without stretching a short card to
        # the height of a teammate who switched heroes several times.
        blocks = layouts[id(player)]
        team_color = teammate_color if player.get("team_type") == "teammate" else enemy_color
        departed = bool(player.get("departure"))
        horizontal = departed and side_header
        inline_stats = departed and side_stats
        header_width = player_w if horizontal else width
        title_h = exit_title_h if departed else title_row_h
        natural_h = _player_panel_height(player)
        line_count = sum(len(grid) for _, _, grid, _, _ in blocks)
        max_extra = 24 if len(blocks) == 1 and line_count <= 4 else 8
        extra = 0 if inline_stats else min(max_extra, (row_h - natural_h) // max(1, line_count))
        step = stat_row_h + extra
        panel_h = natural_h + extra * line_count
        if departed or row_h - panel_h <= 48:
            panel_h = row_h
        draw.rounded_rectangle((x, y, x + width, y + panel_h), radius=10, fill=card_color)
        header_fill = "#284956" if team_color == teammate_color else "#553642"
        accent = "#68DEC9" if team_color == teammate_color else "#FF9199"
        header_bottom = y + (panel_h if horizontal else header_h)
        draw.rectangle((x, y, x + header_width, header_bottom), fill=header_fill)
        draw.rectangle((x, y, x + 4, header_bottom), fill=team_color)
        if horizontal:
            current_y = y + after_title_gap + (panel_h - natural_h - extra * line_count) // 2
            y += (panel_h - header_h - title_h) // 2
        else:
            current_y = header_bottom + title_h + after_title_gap
        display_name, battle_num = _split_name(player.get("name"))
        avatar_url = str(player.get("icon") or player.get("avatar") or player.get("playerIcon") or "").strip()
        _draw_player_portrait(image, display_name, avatar_url, x + 14, y + 10, 70)
        roles = _played_roles(player)
        role_x = x + header_width - 14 - max(0, len(roles) * 20 + (len(roles) - 1) * 5)
        if roles:
            cursor = role_x
            for role in roles:
                _draw_role_badge(image, draw, cursor, y + 15, role)
                cursor += 25

        info_right = role_x - 10 if roles else x + header_width - 12
        name_x = x + 96
        appreciation = load_appreciation_icon(config, player.get("appreciation_level"), 34)
        name_limit = info_right - name_x - (appreciation.width + 8 if appreciation else 0)
        name_font = _font_en_oblique(34) if display_name.isascii() else _font_chinese(23)
        label = _fit_text(draw, display_name.upper() if display_name.isascii() else display_name, name_font, name_limit)
        left, top, right, bottom = draw.textbbox((0, 0), label, font=name_font)
        draw.text((name_x - left, y + 25 - (top + bottom) // 2), label, font=name_font, fill=text_main)
        if appreciation is not None:
            image.alpha_composite(appreciation, (name_x + right - left + 8, y + 8))

        # Reserve the second line for the BattleTag, in-game title and any restriction.
        risk_status = player.get("riskStatus") or player.get("risk_status")
        risk_font = _font_chinese(10)
        risk_width, _, _ = measure_risk_status_badge(
            draw,
            risk_status,
            font=risk_font,
            compact=True,
            padding_x=5,
            padding_y=2,
            max_width=88,
        )
        info_right = x + header_width - 12
        if risk_width:
            info_right -= risk_width
            draw_risk_status_badge(
                draw, info_right, y + 46, risk_status, font=risk_font, compact=True,
                padding_x=5, padding_y=2, max_width=88,
            )
            info_right -= 8
        cursor = name_x
        if battle_num:
            tag_font = _font_en_oblique(21)
            tag = _fit_text(draw, battle_num, tag_font, 90)
            draw.text((cursor, y + 54), tag, anchor="lm", font=tag_font, fill="#CBDBEE")
            cursor += _text_width(draw, tag, tag_font) + 12
        title = str(player.get("player_title") or "").strip()
        if title and title != "无头衔":
            title_font = _font_chinese(15)
            draw.text((cursor, y + 54), _fit_text(draw, title, title_font, info_right - cursor),
                      anchor="lm", font=title_font, fill="#91DEFF")

        title_y = y + header_h
        title_list = titles[id(player)]
        if title_list:
            _draw_title_badges(
                draw,
                title_list,
                x + 10,
                title_y + 18,
                x + header_width - 10,
                badge_height=18,
                badge_gap=6,
                max_badge_width=126,
                min_badge_width=54,
                padding_x=7,
                max_font_size=11,
                min_font_size=9,
            )

        if horizontal:
            x += header_width + col_gap
            width -= header_width + col_gap
        for hero, hero_info, grid, block_h, row_map in blocks:
            summary_w = player_w if inline_stats and grid else width
            summary_y = current_y + ((block_h - hero_gap - hero_header_h) // 2 if inline_stats else 0)
            _draw_hero_summary(image, draw, x, summary_y, summary_w, hero, hero_info, row_map, accent,
                               missing=not player.get("heroList"))
            grid_x = x + player_w + col_gap if inline_stats else x
            grid_w = width - (grid_x - x) - 20
            grid_y = current_y + ((block_h - hero_gap - len(grid) * step) // 2 if inline_stats else hero_header_h)
            for row_index, line in enumerate(grid):
                row_y = grid_y + row_index * step
                mid = row_y + (step - stat_gap) // 2
                cell_w = (grid_w - (len(line) - 1) * stat_gap) // len(line)
                for column, row in enumerate(line):
                    row_x = grid_x + 10 + column * (cell_w + stat_gap)
                    draw.rounded_rectangle((row_x, row_y, row_x + cell_w, row_y + step - stat_gap),
                                           radius=6, fill=row_color)
                    roomy = len(line) == 1 and step >= 46
                    icon_size = 21 if roomy else 17
                    label_face = _font_chinese(16) if roomy else label_font
                    value_face = _font_num_display(20) if roomy else value_font
                    label = _display_label(row)
                    draw_stat_icon(draw, row_x + 8, mid, icon_size, label,
                                   hero=row["hero_guid"], guid=row["guid"])
                    label_w = cell_w - icon_size - 27 - _measure(draw, row["value_text"], value_face)
                    draw.text((row_x + 13 + icon_size, mid), _fit_text(draw, label, label_face, max(1, label_w)),
                              font=label_face, fill=text_dim, anchor="lm")
                    draw.text((row_x + cell_w - 9, mid), row["value_text"], font=value_face,
                              fill=_value_fill(row["band"]), anchor="rm")
            current_y += block_h + len(grid) * extra

    teammate_row_h = _team_row_height(teammates)
    enemy_row_h = _team_row_height(enemies)
    team_gap = team_row_gap if teammates and enemies else 0
    picks, complete = select_accolades(match_data, all_player_data) if show_accolades and match_data else ([], False)
    award_cols = 4 if image_w >= 1660 else 2
    award_card_h = 116
    award_rows = len(picks) // award_cols
    awards_h = 44 + award_rows * award_card_h + (award_rows - 1) * col_gap + pad if picks else 0
    image_h = banner_offset + pad + awards_h + teammate_row_h + team_gap + enemy_row_h + bottom_pad
    exit_heading_h = 54
    if leavers:
        exit_h = _team_row_height(leavers)
        scaled_h = max(1, round(exit_h * available_w / exit_strip_w))
        image_h += exit_heading_h + scaled_h

    image = Image.new("RGBA", (image_w, image_h), bg_color)
    _draw_banner(image)
    draw = ImageDraw.Draw(image, "RGBA")

    current_row_y = banner_offset + pad
    if picks:
        _draw_accolades(image, draw, picks, complete, config, pad, current_row_y, award_cols, award_card_h, col_gap)
        current_row_y += awards_h
    for team, row_h in ((teammates, teammate_row_h), (enemies, enemy_row_h)):
        for i, player in enumerate(team):
            _draw_player_column(image, draw, player, pad + i * (player_w + col_gap), current_row_y, row_h)
        current_row_y += row_h
        if team is teammates and team_gap:
            separator_y = current_row_y + team_gap // 2
            draw.line((pad, separator_y, image_w - pad, separator_y), fill="#33455C", width=1)
            current_row_y += team_gap

    if leavers:
        label = f"离开比赛  ·  {len(leavers)} 人"
        label_face = _font_chinese(18)
        cy = current_row_y + exit_heading_h // 2
        draw.text((pad, cy), label, font=label_face, fill=text_dim, anchor="lm")
        draw.line((pad + _text_width(draw, label, label_face) + 16, cy, image_w - pad, cy), fill="#33455C")
        strip = Image.new("RGBA", (exit_strip_w, exit_h), bg_color)
        strip_draw = ImageDraw.Draw(strip, "RGBA")
        for i, player in enumerate(leavers):
            left = i * (exit_strip_w + col_gap) // len(leavers)
            right = (i + 1) * (exit_strip_w + col_gap) // len(leavers) - col_gap
            _draw_player_column(strip, strip_draw, player, left, 0, exit_h, right - left)
        if exit_strip_w != available_w:
            strip = strip.resize((available_w, scaled_h), Image.Resampling.LANCZOS)
        image.paste(strip, (pad, current_row_y + exit_heading_h))

    _draw_legend(draw, pad, image_h - bottom_pad + 15, _font_chinese(15))
    return _pil_to_rendered(image)


def _render_all_players_waterfall_readable(
    all_player_data: Sequence[dict[str, Any]],
    *,
    match_game_time_sec: Any = None,
) -> RenderedImage:
    from PIL import Image, ImageDraw

    config = _load_ow_config()
    players = [dict(item) for item in all_player_data if isinstance(item, dict) and item.get("heroList")]
    if not players:
        image = Image.new("RGBA", (960, 180), (18, 22, 30, 255))
        draw = ImageDraw.Draw(image, "RGBA")
        draw.text((32, 42), "No detailed player data available", font=_font_chinese(28), fill=(255, 255, 255, 255))
        draw.text((32, 98), "No public hero detail data was captured for this match.", font=_font_meta(18), fill=(180, 188, 202, 255))
        return _pil_to_rendered(image)

    pad = 28
    section_gap = 30
    section_header_h = 48
    player_w = 500
    max_columns = 2
    col_gap = 18
    row_gap = 18
    header_h = 90
    title_row_h = 24
    after_title_gap = 10
    stat_row_h = 24
    stat_gap = 6
    hero_header_h = 54
    hero_gap = 10
    card_bottom_pad = 12
    bottom_pad = 46
    promoted_stat_guids = {KILL_GUID, ASSIST_GUID, DEATH_GUID, GAME_TIME_GUID}

    bg_color = (24, 24, 34, 255)
    card_color = (38, 40, 52, 255)
    header_color = (47, 50, 64, 255)
    section_line = (86, 94, 116, 255)
    row_color_a = (45, 48, 60, 255)
    row_color_b = (35, 38, 49, 255)
    teammate_color = (78, 180, 122, 255)
    enemy_color = (215, 78, 82, 255)
    text_dim = (188, 192, 202, 255)
    text_main = (245, 247, 250, 255)
    accent_gold = (255, 212, 96, 255)

    role_order = {"tank": 0, "dps": 1, "healer": 2}
    role_badges = {
        "tank": ("T", (83, 163, 255, 255), (23, 43, 68, 255)),
        "dps": ("D", (255, 111, 103, 255), (71, 31, 30, 255)),
        "healer": ("S", (85, 214, 142, 255), (25, 63, 42, 255)),
    }
    hero_lookup = {str(hero.get("heroGuid")): hero for hero in config.get("heroList", []) or [] if hero.get("heroGuid")}

    def _player_heroes(player: dict[str, Any]) -> list[dict[str, Any]]:
        heroes = [hero for hero in list(player.get("heroList") or []) if isinstance(hero, dict)]
        heroes.sort(key=lambda item: float((item.get("statMap") or {}).get(GAME_TIME_GUID, 0) or 0), reverse=True)
        return heroes

    def _played_roles(player: dict[str, Any]) -> list[str]:
        roles = set()
        for hero in _player_heroes(player):
            hero_info = hero_lookup.get(str(hero.get("heroGuid") or hero.get("heroId") or "")) or _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
            role_type = str(hero_info.get("roleType") or "").lower()
            if role_type in role_order:
                roles.add(role_type)
        return sorted(roles, key=lambda item: role_order.get(item, 99))

    def _primary_role(player: dict[str, Any]) -> str:
        heroes = _player_heroes(player)
        if not heroes:
            return ""
        hero = heroes[0]
        hero_info = hero_lookup.get(str(hero.get("heroGuid") or hero.get("heroId") or "")) or _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
        return str(hero_info.get("roleType") or "").lower()

    def _player_sort_key(player: dict[str, Any]) -> tuple[int, str]:
        return (role_order.get(_primary_role(player), 99), str(player.get("name") or "").lower())

    def _split_name(full_name: Any) -> tuple[str, str]:
        text = str(full_name or "").strip()
        if "#" in text:
            tag, num = text.split("#", 1)
            return tag.strip() or text, f"#{num.strip()}"
        return text or "Unknown", ""

    def _format_seconds(value: Any) -> str:
        try:
            seconds = int(round(float(value or 0)))
        except (TypeError, ValueError):
            seconds = 0
        return f"{seconds}s"

    def _format_ratio(value: Any) -> str:
        try:
            seconds = float(value or 0)
            total_seconds = float(match_game_time_sec or 0)
        except (TypeError, ValueError):
            return "0%"
        if total_seconds <= 0:
            return "0%"
        percent = max(0.0, seconds / total_seconds * 100)
        text = f"{percent:.1f}"
        if text.endswith(".0"):
            text = text[:-2]
        return f"{text}%"

    def _value_fill(band: str) -> tuple[int, int, int, int]:
        return HIGHLIGHT_COLORS.get(str(band or ""), text_main)

    def _hero_block_meta(player: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], int]]:
        blocks = []
        for hero in _player_heroes(player):
            stat_rows = _hero_stat_rows(config, hero, rank_info=player.get("rankInfo") or {})
            stat_rows = [row for row in stat_rows if row["guid"] not in promoted_stat_guids]
            rows_per_col = max(1, math.ceil(len(stat_rows) / 2)) if stat_rows else 0
            block_h = hero_header_h + rows_per_col * stat_row_h + hero_gap
            hero_guid = str(hero.get("heroGuid") or hero.get("heroId") or "")
            hero_info = hero_lookup.get(hero_guid) or _find_hero(config, hero_guid)
            blocks.append((hero, hero_info, stat_rows, block_h))
        return blocks

    def _player_panel_height(player: dict[str, Any]) -> int:
        content_h = sum(block_h for _, _, _, block_h in _hero_block_meta(player))
        return header_h + title_row_h + after_title_gap + content_h + card_bottom_pad

    def _section_layout(team_players: Sequence[dict[str, Any]]) -> tuple[int, list[int], int, int]:
        if not team_players:
            return 0, [], 0, 0
        cols = 1 if len(team_players) <= 1 else min(max_columns, len(team_players))
        row_heights: list[int] = []
        for start in range(0, len(team_players), cols):
            row_players = team_players[start : start + cols]
            row_heights.append(max(_player_panel_height(player) for player in row_players))
        width = cols * player_w + max(0, cols - 1) * col_gap
        height = section_header_h + sum(row_heights) + max(0, len(row_heights) - 1) * row_gap
        return cols, row_heights, width, height

    def _draw_role_badge(draw: Any, x0: int, y0: int, role: str) -> None:
        role_icon = _load_role_icon_asset(role, size=(22, 22))
        if role_icon is not None:
            image.paste(role_icon, (x0, y0), role_icon)
            return
        short, outline, fill = role_badges.get(role, ("?", (190, 196, 210, 255), (50, 54, 66, 255)))
        draw.rounded_rectangle((x0, y0, x0 + 22, y0 + 22), radius=6, fill=fill, outline=outline, width=1)
        draw.text((x0 + 11, y0 + 3), short, font=_font_meta(15), fill=outline, anchor="ma")

    def _draw_player_card(draw: Any, image: Any, player: dict[str, Any], x: int, y: int, row_h: int, team_color: tuple[int, int, int, int]) -> None:
        draw.rounded_rectangle((x, y, x + player_w, y + row_h), radius=18, fill=card_color, outline=(70, 74, 92, 255), width=1)
        draw.rounded_rectangle((x, y, x + player_w, y + header_h), radius=18, fill=header_color, outline=team_color, width=2)
        draw.rectangle((x, y, x + 8, y + header_h), fill=team_color)

        heroes = _player_heroes(player)
        primary_hero = heroes[0] if heroes else {}
        primary_info = hero_lookup.get(str(primary_hero.get("heroGuid") or primary_hero.get("heroId") or "")) or _find_hero(config, primary_hero.get("heroGuid") or primary_hero.get("heroId"))
        avatar_url = str(player.get("icon") or player.get("avatar") or player.get("playerIcon") or "").strip()
        header_icon = _load_icon_rgba(avatar_url, size=(52, 52)) if avatar_url else None
        if header_icon is None and primary_hero:
            header_icon = _load_icon_rgba(_hero_icon_url(primary_info, primary_hero), size=(52, 52))
        icon_x = x + 15
        icon_y = y + 13
        if header_icon is not None:
            image.paste(header_icon, (icon_x, icon_y), header_icon)
        else:
            draw.rounded_rectangle((icon_x, icon_y, icon_x + 52, icon_y + 52), radius=10, fill=(70, 74, 90, 255), outline=team_color, width=2)

        display_name, battle_num = _split_name(player.get("name"))
        roles = _played_roles(player)
        role_x = x + player_w - 16 - max(0, len(roles) * 22 + (len(roles) - 1) * 6)
        cursor = role_x
        for role in roles:
            _draw_role_badge(draw, cursor, y + 9, role)
            cursor += 28

        info_right = role_x - 10 if roles else x + player_w - 12
        name_x = icon_x + 62
        info_w = max(72, info_right - name_x)
        risk_status = player.get("riskStatus") or player.get("risk_status")
        risk_font = _font_chinese(10)
        risk_width, _, _ = measure_risk_status_badge(
            draw,
            risk_status,
            font=risk_font,
            compact=True,
            padding_x=5,
            padding_y=2,
            max_width=92,
        )
        name_width_limit = max(44, info_w - risk_width - (6 if risk_width else 0))
        name_font = _font_chinese(22)
        rendered_name = _fit_text(draw, display_name, name_font, name_width_limit)
        draw.text((name_x, y + 10), rendered_name, font=name_font, fill=text_main)
        if risk_width:
            rendered_name_width = _text_width(draw, rendered_name, name_font)
            draw_risk_status_badge(
                draw,
                name_x + rendered_name_width + 6,
                y + 13,
                risk_status,
                font=risk_font,
                compact=True,
                padding_x=5,
                padding_y=2,
                max_width=92,
            )
        if battle_num:
            draw.text((name_x, y + 38), _fit_text(draw, battle_num, _font_meta(15), info_w), font=_font_meta(15), fill=text_dim)

        title_y = y + header_h
        title_list = _group_titles(player.get("bnet_id"))
        if title_list:
            _draw_title_badges(
                draw,
                title_list,
                x + 10,
                title_y + 11,
                x + player_w - 10,
                badge_height=20,
                badge_gap=6,
                max_badge_width=150,
                min_badge_width=54,
                padding_x=8,
                max_font_size=12,
                min_font_size=9,
            )

        current_y = title_y + title_row_h + after_title_gap
        for hero, hero_info, stat_rows, _block_h in _hero_block_meta(player):
            stat_map = hero.get("statMap", {}) or {}
            hero_guid = str(hero.get("heroGuid") or hero.get("heroId") or "")
            hero_name = hero_info.get("name") or hero_guid or "Unknown Hero"
            row_map = {row["guid"]: row for row in _hero_stat_rows(config, hero, rank_info=player.get("rankInfo") or {})}

            draw.rounded_rectangle((x + 10, current_y, x + player_w - 10, current_y + hero_header_h), radius=12, fill=(30, 32, 42, 255))
            icon = _load_icon_rgba(_hero_icon_url(hero_info, hero), size=(34, 34))
            if icon is not None:
                image.paste(icon, (x + 18, current_y + 8), icon)

            kill_row = row_map.get(KILL_GUID, {})
            assist_row = row_map.get(ASSIST_GUID, {})
            death_row = row_map.get(DEATH_GUID, {})
            kad_parts = [
                (str(kill_row.get("value_text") or "0"), _value_fill(str(kill_row.get("band") or ""))),
                ("/", text_main),
                (str(assist_row.get("value_text") or "0"), _value_fill(str(assist_row.get("band") or ""))),
                ("/", text_main),
                (str(death_row.get("value_text") or "0"), _value_fill(str(death_row.get("band") or ""))),
            ]
            kad_font = _font_num_display(15)
            hero_font = _font_chinese(18)
            kad_width = sum(_measure(draw, text, kad_font) for text, _ in kad_parts)
            draw.text((x + 60, current_y + 8), _fit_text(draw, hero_name, hero_font, player_w - 90 - kad_width), font=hero_font, fill=accent_gold)
            kad_x = x + player_w - 16 - kad_width
            for text, fill in kad_parts:
                draw.text((kad_x, current_y + 8), text, font=kad_font, fill=fill)
                kad_x += _measure(draw, text, kad_font)

            play_seconds = float(stat_map.get(GAME_TIME_GUID, 0) or 0)
            playtime_text = f"TIME {_format_seconds(play_seconds)} | USAGE {_format_ratio(play_seconds)}"
            draw.text((x + 18, current_y + 33), _fit_text(draw, playtime_text, _font_meta(13), player_w - 36), font=_font_meta(13), fill=text_dim)
            current_y += hero_header_h

            stat_cell_w = (player_w - 24 - stat_gap) // 2
            for index, row in enumerate(stat_rows):
                column = index % 2
                row_index = index // 2
                row_x = x + 12 + column * (stat_cell_w + stat_gap)
                row_y = current_y + row_index * stat_row_h
                draw.rounded_rectangle((row_x, row_y, row_x + stat_cell_w, row_y + stat_row_h - 2), radius=8, fill=row_color_a if row_index % 2 == 0 else row_color_b)
                draw_stat_icon(draw, row_x + 8, row_y + stat_row_h // 2, 16, _display_label(row),
                               hero=row.get("hero_guid"), guid=row.get("guid"))
                label_w = stat_cell_w - 44 - _measure(draw, row["value_text"], _font_num_display(15))
                draw.text((row_x + 28, row_y + 4), _fit_text(draw, _display_label(row), _font_chinese(13), max(1, label_w)), font=_font_chinese(13), fill=text_dim)
                draw.text((row_x + stat_cell_w - 8, row_y + 3), row["value_text"], font=_font_num_display(15), fill=_value_fill(str(row["band"])), anchor="ra")
            current_y += math.ceil(len(stat_rows) / 2) * stat_row_h + hero_gap

    teammates = sorted([player for player in players if player.get("team_type") == "teammate"], key=_player_sort_key)
    enemies = sorted([player for player in players if player.get("team_type") != "teammate"], key=_player_sort_key)
    _, _, teammate_section_w, teammate_section_h = _section_layout(teammates)
    _, _, enemy_section_w, enemy_section_h = _section_layout(enemies)

    image_w = max(860, pad * 2 + max(teammate_section_w, enemy_section_w, player_w))
    image_h = pad + teammate_section_h + (section_gap if teammates and enemies else 0) + enemy_section_h + bottom_pad
    image = Image.new("RGBA", (image_w, image_h), bg_color)
    draw = ImageDraw.Draw(image, "RGBA")

    def _draw_team_section(label: str, team_players: Sequence[dict[str, Any]], top: int, team_color: tuple[int, int, int, int]) -> int:
        cols, row_heights, _section_w, section_h = _section_layout(team_players)
        if not team_players:
            return top
        label_box_w = 168
        draw.rounded_rectangle((pad, top, pad + label_box_w, top + 32), radius=12, fill=team_color)
        draw.text((pad + 16, top + 6), label, font=_font_meta(20), fill=(255, 255, 255, 255))
        draw.text((pad + label_box_w + 12, top + 7), f"{len(team_players)} PLAYERS", font=_font_meta(18), fill=text_dim)
        line_y = top + 16
        draw.line((pad + label_box_w + 150, line_y, image_w - pad, line_y), fill=section_line, width=2)

        row_y = top + section_header_h
        for row_index, row_h in enumerate(row_heights):
            row_players = list(team_players[row_index * cols : (row_index + 1) * cols])
            row_w = len(row_players) * player_w + max(0, len(row_players) - 1) * col_gap
            cursor_x = pad + max(0, (image_w - pad * 2 - row_w) // 2)
            for player in row_players:
                _draw_player_card(draw, image, player, cursor_x, row_y, row_h, team_color)
                cursor_x += player_w + col_gap
            row_y += row_h + row_gap
        return top + section_h

    current_row_y = pad
    if teammates:
        current_row_y = _draw_team_section("TEAMMATES", teammates, current_row_y, teammate_color)
        if enemies:
            current_row_y += section_gap

    if enemies:
        _draw_team_section("ENEMIES", enemies, current_row_y, enemy_color)

    _draw_legend(draw, pad, image_h - bottom_pad + 14, _font_chinese(13))
    return _pil_to_rendered(image)


def calculate_match_scores(match_data: dict[str, Any]) -> dict[str, int]:
    match_data = active_match(match_data)
    try:
        team = match_data.get("teammateList", [])
        enemy = match_data.get("enemyList", [])
        game_time = match_data.get("gameTimeSec", 1)

        def sum_stat(player_list: Sequence[dict[str, Any]], key: str) -> float:
            return sum(float(_match_stat(player, key) or 0) for player in player_list)

        s_time = min(100.0, (float(game_time or 0) / 1200.0) * 100.0)
        t_obj = sum_stat(team, "targetCompetingTime")
        e_obj = sum_stat(enemy, "targetCompetingTime")
        s_obj = (t_obj / (t_obj + e_obj) * 100.0) if (t_obj + e_obj) > 0 else 50.0
        t_block = sum_stat(team, "resistDamage")
        e_block = sum_stat(enemy, "resistDamage")
        s_block = (t_block / (t_block + e_block) * 100.0) if (t_block + e_block) > 0 else 50.0
        t_heal = sum_stat(team, "cure")
        t_death = sum_stat(team, "death")
        e_heal = sum_stat(enemy, "cure")
        e_death = sum_stat(enemy, "death")
        t_hd = t_heal / max(1.0, t_death)
        e_hd = e_heal / max(1.0, e_death)
        s_hd = (t_hd / (t_hd + e_hd) * 100.0) if (t_hd + e_hd) > 0 else 50.0
        total_death = t_death + e_death
        s_death = ((1.0 - (t_death / total_death)) * 100.0) if total_death > 0 else 50.0
        anti_pressure = s_time * 0.15 + s_obj * 0.2 + s_block * 0.2 + s_hd * 0.25 + s_death * 0.2

        t_elim = sum_stat(team, "kill")
        t_fb = sum_stat(team, "finalHit")
        t_assist = sum_stat(team, "assist")
        teamwork = min(100.0, (((t_elim - t_fb) + t_assist) / t_elim) * 60.0) if t_elim > 0 else 40.0

        t_dmg = sum_stat(team, "heroDamage")
        e_dmg = sum_stat(enemy, "heroDamage")
        e_elim = sum_stat(enemy, "kill")
        e_fb = sum_stat(enemy, "finalHit")
        s_dmg = (t_dmg / (t_dmg + e_dmg) * 100.0) if (t_dmg + e_dmg) > 0 else 50.0
        s_kill = (t_elim / (t_elim + e_elim) * 100.0) if (t_elim + e_elim) > 0 else 50.0
        s_fb = (t_fb / (t_fb + e_fb) * 100.0) if (t_fb + e_fb) > 0 else 50.0
        aggressiveness = s_dmg * 0.4 + s_kill * 0.3 + s_fb * 0.3

        def balance(v1: float, v2: float) -> float:
            if v1 + v2 == 0:
                return 1.0
            return 1.0 - abs(v1 - v2) / (v1 + v2)

        balance_score = (balance(t_dmg, e_dmg) + balance(t_elim, e_elim) + balance(t_heal, e_heal)) / 3.0 * 100.0
        match_quality = s_time * 0.4 + balance_score * 0.6
        return {
            "anti_pressure": int(anti_pressure),
            "teamwork": int(teamwork),
            "aggressiveness": int(aggressiveness),
            "match_quality": int(match_quality),
        }
    except Exception:
        return {"anti_pressure": 0, "teamwork": 0, "aggressiveness": 0, "match_quality": 0}


def generate_match_summary_text(match_data: dict[str, Any], target_player_id: str) -> str:
    match_data = active_match(match_data)
    config = _load_ow_config()
    map_info = _find_map(config, match_data.get("mapGuid"))
    map_name = map_info.get("name") or "未知地图"
    map_mode = map_info.get("mode") or "未知模式"
    result_text = {1: "胜利", 0: "平局", -1: "失败"}.get(result_code(match_data), "未知")
    score = verified_score(match_data)
    if score:
        result_text += f"（比分：{score[0]} : {score[1]}）"
    game_time_sec = int(match_data.get("gameTimeSec") or 0)
    duration = f"{game_time_sec // 60:02d}:{game_time_sec % 60:02d}" if game_time_sec > 0 else "未知"
    lines = [
        "[对局概览]",
        f"地图：{map_name}（{map_mode}）",
        f"结果：{result_text}",
        f"时长：{duration}",
        f"焦点玩家：{target_player_id}",
        "",
    ]
    columns = {
        "消灭": "kill", "助攻": "assist", "死亡": "death", "最终击杀": "finalHit",
        "单杀": "soloKills", "目标争夺时间": "targetCompetingTime", "英雄伤害": "heroDamage",
        "承伤": "damageTaken", "治疗": "cure", "吃疗": "healingTaken", "格挡": "resistDamage",
    }

    def team_block(player_list: Sequence[dict[str, Any]], team_name: str) -> list[str]:
        block = [f"[{team_name}]", " | ".join(["玩家", "职责", "展示英雄", *columns])]
        for player in player_list or []:
            name = str(player.get("name") or "未知玩家")
            display_name = f"* {name}" if name == target_player_id else name
            hero_info = _resolve_player_hero(config, player)
            values = [display_name, _role_label(player, hero_info) or "未知", hero_info.get("name") or "未知英雄"]
            for key in columns.values():
                value = _match_stat(player, key)
                values.append("未知" if value in (None, "") else str(value))
            block.append(" | ".join(values))
        block.append("")
        return block

    lines.extend(team_block(match_data.get("teammateList", []), "队友"))
    lines.extend(team_block(match_data.get("enemyList", []), "对手"))
    return "\n".join(lines)


def generate_detailed_stats_text(all_player_details: Sequence[dict[str, Any]], target_player_id: str) -> str:
    config = _load_ow_config()
    lines = ["[可用的分英雄明细，按使用时长排序，未列出的明细未知]", ""]
    for player in all_player_details:
        team_tag = "[队友]" if player.get("team_type") == "teammate" else "[对手]"
        player_name = str(player.get("name") or "未知玩家")
        label = f"{team_tag} {player_name}"
        if player_name == target_player_id:
            label += "（焦点）"
        lines.append(label)
        hero_list = [h for h in player.get("heroList") or [] if isinstance(h, dict)]
        if not hero_list:
            lines.append("（没有英雄详细）")
            lines.append("")
            continue
        def played_seconds(h):
            try:
                value = float((h.get("statMap") or {}).get(GAME_TIME_GUID) or h.get("userTimeSec") or 0)
                return value if math.isfinite(value) and value > 0 else 0
            except (TypeError, ValueError):
                return 0

        for hero in sorted(hero_list, key=played_seconds, reverse=True):
            hero_info = _find_hero(config, hero.get("heroGuid") or hero.get("heroId"))
            hero_name = hero_info.get("name") or "未知英雄"
            role = _role_label({}, hero_info) or "未知"
            seconds = played_seconds(hero)
            duration = f"{seconds:.0f}秒" if seconds else "未知"
            lines.append(f"- 英雄：{hero_name}（{role}，使用时长：{duration}）")
            for row in _hero_stat_rows(config, hero, rank_info=player.get("rankInfo") or {}):
                if row["guid"] == GAME_TIME_GUID:
                    continue
                label_text = _display_label(row)
                if not label_text or label_text in {"未知数据", "英雄获胜", "英雄比赛场次"}:
                    continue
                ratio = row.get("avg_ratio") if seconds >= 30 else None
                suffix = f"（同口径参考均值的{ratio:.0%}）" if ratio is not None else ""
                lines.append(f"  * {label_text}：{row['value_text']}{suffix}")
            lines.append("")
        lines.append("")
    return "\n".join(lines)


def match_performance(match_data, config):
    return score_match(match_data, lambda p: _resolve_player_hero(config, p).get("roleType"))


def build_carry_index_data(match_data: dict[str, Any]) -> list[dict[str, Any]]:
    config = _load_ow_config()
    performance = match_performance(match_data, config)
    match_data = active_match(match_data)
    carry_index_data: list[dict[str, Any]] = []

    for team_label, player_list in (("teammate", match_data.get("teammateList", [])), ("enemy", match_data.get("enemyList", []))):
        for player in player_list or []:
            score = performance.by_player.get(id(player))
            hero_info = _resolve_player_hero(config, player)
            hero_icon = _match_hero_art(hero_info, player, 56)
            carry_index_data.append(
                {
                    "name": (str(player.get("name") or "").split("#", 1)[0].strip()
                             or str(player.get("bnetId") or "未知")),
                    "team": team_label,
                    "player_id": str(player.get("name") or player.get("bnetId") or "").strip(),
                    "grade": performance.grade_for(player),
                    "effort": id(player) in performance.effort,
                    "score": score,
                    "provisional": performance.provisional,
                    "hero_name": hero_info.get("name") or "—",
                    "icon": hero_icon,
                    "risk_status": player.get("riskStatus") or player.get("risk_status"),
                }
            )

    carry_index_data.sort(key=lambda item: item["score"] if item["score"] is not None else -1, reverse=True)
    return carry_index_data


EMPTY_SECTION_TEXT = {"", "无", "暂无", "none", "null", "n/a", "-"}
_TEAM_COLUMNS = (("消灭", "kill"), ("伤害", "heroDamage"), ("治疗", "cure"),
                 ("助攻", "assist"), ("死亡", "death"))


def match_team_averages(match_data):
    """Keep active players, including backfills, independent of simulated slots."""
    match_data = active_match(match_data)
    rows = []
    for side in ("teammateList", "enemyList"):
        players = match_data.get(side) or []
        averages = []
        for _, key in _TEAM_COLUMNS:
            try:
                values = [float(player.get(key)) for player in players]
            except (TypeError, ValueError):
                values = []
            averages.append(sum(values) / len(values) if values and all(map(math.isfinite, values)) else None)
        rows.append((len(players), averages))
    return rows


def render_analysis_report(
    json_data: dict[str, Any],
    *,
    match_data: Optional[dict[str, Any]] = None,
    target_hero_images: Optional[Sequence[Any]] = None,
    risk_status: Any = None,
    map_name: Optional[str] = None,
    map_icon_img: Any = None,
    match_result: Optional[str] = None,
    footer_source: Optional[str] = None,
    player_name: str = "",
    player_card: dict[str, Any] | None = None,
    bnet_id: Any = None,
    map_guid: Any = None,
) -> RenderedImage:
    from PIL import Image, ImageDraw

    width, padding, inset = 1140, 28, 24
    text_x = padding + inset
    right = width - text_x
    text_w = right - text_x
    text_size, line_h = 22, 34
    font_risk = _font_chinese(12)
    background, panel, tile = "#121923", "#202D40", "#2B3A50"
    body_color, muted_color = "#EBF3FF", "#B1C4DC"
    accent_color, highlight_color = "#91DEFF", "#FFCF78"
    ally, enemy = "#68DEC9", "#FF9199"
    score_colors = {"S": "#FFD469", "A": "#D0A2FF", "B": "#81BDFF", "C": ally, "D": "#C1CADD"}
    config = _load_ow_config()
    match = match_data or {}
    has_ai = json_data.get("has_ai", True)
    focus_id = str(json_data.get("player_id") or player_name or "").strip()
    ranks = personal_ranks(match, focus_id, bnet_id)
    carry = json_data.get("carry_index_data") or []
    focus_rank = next((i for i, p in enumerate(carry, 1) if p.get("player_id") == focus_id), 0)
    focus = carry[focus_rank - 1] if focus_rank else {}
    grade = str(json_data.get("score") or focus.get("grade") or "—").strip().upper()
    grade_color = score_colors.get(grade, muted_color)
    attributes = json_data.get("attribute_scores") or {}
    lineup = json_data.get("lineup")
    actual = match_team_averages(match) if match.get("teammateList") or match.get("enemyList") else None
    temp_draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    def clean(value: Any) -> str:
        text = str(value or "").strip()
        return "" if text.lower() in EMPTY_SECTION_TEXT else text

    def text_width(text: Any) -> int:
        return _mixed_width(temp_draw, text, text_size)

    def wrap_rich(segments: Sequence[tuple[Any, Any]], max_w: int) -> list[list[tuple[str, Any]]]:
        """Wrap coloured runs; Latin words and numbers stay whole, CJK breaks per character."""
        lines: list[list[tuple[str, Any]]] = []
        current: list[tuple[str, Any]] = []
        used = 0

        def push(text: str, color: Any) -> None:
            nonlocal used
            if current and current[-1][1] == color:
                current[-1] = (current[-1][0] + text, color)
            else:
                current.append((text, color))
            used += text_width(text)

        def flush() -> None:
            nonlocal current, used
            if current:
                lines.append(current)
            current, used = [], 0

        for text, color in segments:
            for index, segment in enumerate(str(text or "").split("\n")):
                if index:
                    flush()
                # Keep closing punctuation with its preceding word on narrow review rows.
                for token in re.findall(r"(?:[A-Za-z0-9_'%.+-]+|.)[，。！？；、）】]*", segment):
                    token_w = text_width(token)
                    if used + token_w <= max_w:
                        push(token, color)
                        continue
                    flush()
                    if token.isspace():
                        continue
                    for char in token if token_w > max_w else [token]:
                        if current and used + text_width(char) > max_w:
                            flush()
                        push(char, color)
        flush()
        return lines

    def draw_rich(segments: Sequence[tuple[Any, Any]], y: int, dry: bool, x: int = text_x, max_w: int = text_w) -> int:
        for line in wrap_rich(segments, max_w):
            if not dry:
                cursor = x
                for text, color in line:
                    cursor += _draw_mixed(draw, (cursor, y), text, text_size, color)
            y += line_h
        return y

    summary = clean(json_data.get("general_summary")) if has_ai else ""
    key_point = clean(json_data.get("key_to_win_loss")) if has_ai else ""
    overview = clean(json_data.get("summary")) if has_ai else ""
    red_black = json_data.get("red_black_list") if has_ai else None
    review = red_black if isinstance(red_black, dict) else {}
    highlight = clean(red_black if isinstance(red_black, str) else review.get("mvp_or_potg"))
    roles = review.get("role_comparison") or []
    roles = [clean(t) for t in (roles if isinstance(roles, list) else [roles]) if clean(t)]
    outstanding = clean(review.get("outstanding_performance"))
    evaluation = clean(json_data.get("evaluation")) if has_ai else ""
    extra = clean(json_data.get("extra")) if has_ai else ""

    def heading(label: str, y: int, x: int = text_x) -> None:
        draw.polygon([(x, y + 26), (x + 6, y + 1), (x + 13, y + 1), (x + 7, y + 26)], fill=accent_color)
        draw.text((x + 23, y + 14), label, font=_font_chinese(26), anchor="lm", fill="white")

    def note(label, value, y, dry, color=accent_color, x=text_x):
        if not value:
            return y
        return draw_rich([(label + "  ", color), (value, body_color)], y, dry, x=x, max_w=right - x) + 6

    def draw_focus(y, dry):
        start = y
        x = text_x + 154
        if not dry:
            heading("本场表现", y + 3, x)
            icons = list(target_hero_images or ())[:6]
            for i, icon in enumerate(icons):
                image.alpha_composite(icon, (right - (len(icons) - i) * 58 - 3, y - 15))
        y += 55
        if summary:
            # Keep the interpretation together if only its last few characters would wrap.
            first, stop, rest = summary.partition("。")
            summary_text = summary
            if (stop and rest and text_width(summary) > right - x
                    and max(text_width(first + stop), text_width(rest)) <= right - x):
                summary_text = first + stop + "\n" + rest
            y = draw_rich([(summary_text, body_color)], y, dry, x=x, max_w=right - x) + 6
        elif not key_point:
            if focus.get("score") is not None:
                rated = sum(row.get("score") is not None for row in carry)
                stats = f"对位分  {score_text(focus['score'])}     全场排名  {focus_rank} / {rated}"
                y = draw_rich([(stats, body_color)], y, dry, x=x, max_w=right - x)
            if not has_ai:
                y = draw_rich([("本场未生成 AI 点评，以下评分来自对局统计。", muted_color)],
                              y, dry, x=x, max_w=right - x)
        y = note("胜负关键", key_point, y, dry, highlight_color, x)
        end = max(start + 116, y - 6)
        if not dry:
            center = (start + end) // 2
            left = text_x + 61
            draw.line((x - 24, start, x - 24, end), fill="#41536B", width=2)
            draw.text((left, center - 12), grade if grade in score_colors else "—",
                      font=_font_en_oblique(96) if grade in score_colors else _font_chinese(44),
                      anchor="mm", fill=grade_color)
            draw.text((left, center + 40), "尽力局" if focus.get("effort") else "对位评级",
                      font=_font_chinese(17), anchor="mm", fill=highlight_color if focus.get("effort") else muted_color)
        return end

    def draw_highlights(y, dry):
        y = note("关键表现", highlight, y, dry, highlight_color)
        for item in roles:
            parts = re.match(r"^([^：:]{1,6})[：:]\s*(.+)$", item, re.S)
            if not parts:
                y = draw_rich([(item, body_color)], y, dry) + 8
                continue
            label, detail = parts.groups()
            role = next((role for name, role in (("坦克", "tank"), ("重装", "tank"), ("输出", "dps"),
                         ("辅助", "healer"), ("支援", "healer")) if name in label), None)
            tone = {"tank": accent_color, "dps": "#FFAF8C", "healer": ally}.get(role, body_color)
            chip_w = max(108, _mixed_width(temp_draw, label, 18) + 46)
            if not dry:
                draw.rounded_rectangle((text_x, y - 4, text_x + chip_w, y + 28), radius=6, fill=tile)
                icon = _load_role_icon_asset(role, size=(18, 18)) if role else None
                if icon is not None:
                    image.alpha_composite(icon, (text_x + 9, y + 3))
                _draw_mixed(draw, (text_x + (34 if icon else 12), y + 2), label, 18, tone)
            x = text_x + chip_w + 16
            y = draw_rich([(detail, body_color)], y, dry, x=x, max_w=right - x) + 10
        y = note("个人亮点", outstanding, y, dry)
        y = note("最终局势", overview, y, dry)
        return y - 6

    def draw_ranks(y, dry):
        gap, cell_h = 10, 94
        bottom = y + 3 * cell_h + 2 * gap
        if dry:
            return bottom
        face, small = _font_chinese(19), _font_chinese(16)
        for index, stat in enumerate(ranks):
            row, col = divmod(index, 3)
            left = text_x + (text_w + gap) * col // 3
            end = text_x + (text_w + gap) * (col + 1) // 3 - gap
            top = y + row * (cell_h + gap)
            draw.rounded_rectangle((left, top, end, top + cell_h), radius=8, fill=tile)
            cx, cy = left + 26, top + 25
            if stat.key == "death":
                draw.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), outline=muted_color, width=2)
                for sign in (-1, 1):
                    draw.line((cx - 4, cy - sign * 4, cx + 4, cy + sign * 4), fill=muted_color, width=2)
            elif stat.key == "damageTaken":
                for dx in (-8, 1):
                    draw.line([(cx + dx, cy - 8), (cx + dx + 7, cy), (cx + dx, cy + 8)],
                              fill=muted_color, width=3)
            else:
                icon = "自我治疗量" if stat.key == "healingTaken" else stat.label
                guid = FINAL_HIT_GUID if stat.key == "finalHit" else ""
                draw_stat_icon(draw, cx - 11, cy, 22, icon, guid=guid, fill=muted_color)
            label = stat.label + " ↓" if stat.key == "death" else stat.label
            draw.text((left + 45, cy), label, font=face, fill=body_color, anchor="lm")
            if stat.key == "healingTaken":
                share = f"{stat.team_share:.1%}" if stat.team_share is not None else "—"
                share_face = _font_num_display(19) if stat.team_share is not None else face
                draw.text((end - 16, cy), share, font=share_face, fill=ally, anchor="rm")
                share_x = end - 24 - _text_width(draw, share, share_face)
                draw.text((share_x, cy), "占本队", font=small, fill=muted_color, anchor="rm")

            value_x, mid = left + 16, top + 64
            if stat.value is None or stat.rank is None:
                draw.text((value_x, mid), "—", font=face, fill=muted_color, anchor="lm")
                draw.text((end - 16, mid), "数据不足", font=small, fill=muted_color, anchor="rm")
                continue
            if stat.key == "damageTaken":
                draw.text((value_x, mid), "承伤↓", font=small, fill=muted_color, anchor="lm")
                value_x += _text_width(draw, "承伤↓", small) + 6
            value = f"{stat.value:,.0f}"
            value_face = _font_num_display(29 if len(value) <= 7 else 23)
            draw.text((value_x, mid), value, font=value_face, fill=body_color, anchor="lm")

            rank_tone = highlight_color if stat.rank == 1 else accent_color if stat.rank <= 3 else body_color
            rank_face = _font_en_oblique(48)
            suffix = f"/ {stat.total}"
            count_face = _font_num_display(18)
            draw.text((end - 15, mid), "名", font=small, fill=muted_color, anchor="rm")
            draw.text((end - 37, mid), suffix, font=count_face, fill=muted_color, anchor="rm")
            rank_x = end - 45 - _text_width(draw, suffix, count_face)
            draw.text((rank_x, mid - 7), str(stat.rank), font=rank_face, fill=rank_tone, anchor="rm")
            rank_x -= _text_width(draw, str(stat.rank), rank_face) + 6
            draw.text((rank_x, mid), "并列第" if stat.tied else "第", font=small, fill=muted_color, anchor="rm")

        return bottom

    def draw_carry(y, dry):
        row_h = 56
        if dry:
            return y + len(carry) * row_h
        values = [float(item.get("score") or 0) for item in carry]
        low, high = min(0, min(values)), max(0, max(values))
        show_effort = any(item.get("effort") for item in carry)
        bar_x, bar_end = text_x + 530, right - (179 if show_effort else 116)

        def scale(value):
            return bar_x + round((value - low) * (bar_end - bar_x) / max(1, high - low))

        for index, (item, value) in enumerate(zip(carry, values)):
            mid = y + row_h // 2
            color = ally if item.get("team") == "teammate" else enemy
            selected = index + 1 == focus_rank
            fill = "#344E67" if selected else (tile if index % 2 == 0 else "#253449")
            draw.rounded_rectangle((text_x, y + 1, right, y + row_h - 2), radius=6, fill=fill)
            draw.rectangle((text_x, y + 5, text_x + 3, y + row_h - 6), fill=color)
            draw.text((text_x + 28, mid), str(index + 1) if item.get("score") is not None else "–", font=_font_en_oblique(30),
                      fill=highlight_color if index < 3 else muted_color, anchor="mm")
            if item.get("icon") is not None:
                icon = item["icon"]
                image.alpha_composite(icon, (text_x + 76 - icon.width // 2, mid - icon.height // 2))
            name_x = text_x + 112
            badge_w, _, _ = measure_risk_status_badge(
                draw, item.get("risk_status"), font=font_risk, compact=True, padding_x=5, padding_y=2, max_width=98,
            )
            available = 220 - (badge_w + 8 if badge_w else 0) - (48 if selected else 0)
            name = str(item.get("name") or "未知玩家")
            face = _font_en_oblique(30) if name.isascii() else _font_chinese(21)
            name = _fit_text(draw, name, face, available)
            draw.text((name_x, mid), name, anchor="lm", font=face, fill="white")
            cursor = name_x + _text_width(draw, name, face) + 8
            if selected and name != "本人":
                draw.text((cursor, mid), "焦点", font=_font_chinese(16), fill=accent_color, anchor="lm")
                cursor += 44
            if badge_w:
                draw_risk_status_badge(draw, cursor, mid - 10, item.get("risk_status"), font=font_risk,
                                       compact=True, padding_x=5, padding_y=2, max_width=98)
            hero_name = str(item.get("hero_name") or "")
            draw.text((text_x + 345, mid), _fit_text(draw, hero_name, _font_chinese(18), 119),
                      anchor="lm", font=_font_chinese(18), fill=muted_color)
            letter = item.get("grade") or "—"
            draw.text((text_x + 489, mid), letter, anchor="mm", fill=score_colors.get(letter, muted_color),
                      font=_font_en_oblique(34) if letter in score_colors else _font_chinese(19))
            draw.rounded_rectangle((bar_x, mid - 5, bar_end, mid + 5), radius=5, fill="#162233")
            a, b = sorted((scale(0), scale(value)))
            if b > a:
                draw.rounded_rectangle((a, mid - 5, b, mid + 5), radius=min(5, (b-a)//2), fill=color)
            if low < 0:
                draw.line((scale(0), mid - 9, scale(0), mid + 9), fill=muted_color)
            if item.get("effort"):
                draw.rounded_rectangle((right - 160, mid - 14, right - 92, mid + 14), radius=6, fill="#5B4627")
                draw.text((right - 126, mid), "尽力局", font=_font_chinese(17), anchor="mm", fill=highlight_color)
            draw.text((right - 14, mid), score_text(item.get("score")), font=_font_num_display(20), anchor="rm", fill=body_color)
            y += row_h
        return y

    def draw_attributes(y, dry):
        if attributes:
            metrics = (("抗压", "anti_pressure"), ("团队协作", "teamwork"),
                       ("进攻", "aggressiveness"), ("对局质量", "match_quality"))
            if not dry:
                block_w = (text_w - 3 * 12) // 4
                for i, (label, key) in enumerate(metrics):
                    try:
                        value = max(0, min(100, int(attributes.get(key, 0))))
                    except (TypeError, ValueError):
                        value = 0
                    x = text_x + i * (block_w + 12)
                    end = x + block_w
                    color = ally if value >= 70 else highlight_color if value >= 40 else enemy
                    draw.rounded_rectangle((x, y, end, y + 83), radius=8, fill=tile)
                    draw.text((x + 15, y + 31), label, anchor="lm", font=_font_chinese(21), fill=body_color)
                    draw.text((end - 16, y + 31), str(value), font=_font_en_oblique(41), anchor="rm", fill=color)
                    draw.line((x + 16, y + 63, end - 16, y + 63), width=7, fill="#162233")
                    if value:
                        draw.line((x + 16, y + 63, x + 16 + round((block_w - 32) * value / 100), y + 63),
                                  width=7, fill=color)
                    for step in (1, 2, 3):
                        tick = x + 16 + (block_w - 32) * step // 4
                        draw.line((tick, y + 59, tick, y + 67), fill=tile, width=3)
            y += 84 + (20 if evaluation or extra else 0)
        y = note("综合评价", evaluation, y, dry)
        y = note("下一场", extra, y, dry, highlight_color)
        return y - (6 if evaluation or extra else 0)

    def draw_comparison(y, dry):
        blocks = []
        if lineup and lineup.get("stats"):
            blocks.append(("历史场均", [(None, values) for values in lineup["stats"]]))
        if actual:
            blocks.append(("本场人均", actual))
        col_w = (text_w - 176) // len(_TEAM_COLUMNS)
        for title, rows in blocks:
            y += 12
            if not dry:
                draw.rounded_rectangle((text_x, y, right, y + 38), radius=6, fill=tile)
                draw.text((text_x + 15, y + 19), title, font=_font_chinese(19), fill=body_color, anchor="lm")
                for i, (label, _) in enumerate(_TEAM_COLUMNS):
                    cx = text_x + 176 + i * col_w + col_w // 2
                    draw_stat_icon(draw, cx - 31, y + 19, 18, label)
                    draw.text((cx - 6, y + 19), label, anchor="lm", font=_font_chinese(18), fill=muted_color)
                for i, (count, row) in enumerate(rows):
                    color = ally if i == 0 else enemy
                    side = "我方" if i == 0 else "敌方"
                    if count is not None:
                        side += f"  ·  {count}人"
                    mid = y + 62 + i * 37
                    _draw_mixed(draw, (text_x + 15, mid - 11), side, 19, color)
                    for col, value in enumerate(row):
                        cx = text_x + 176 + col * col_w + col_w // 2
                        number = f"{value:,.1f}" if value is not None else "—"
                        draw.text((cx, mid), number, font=_font_num_display(19), fill=color, anchor="mm")
            y += 44 + len(rows) * 37
        return y

    def draw_lineup(y, dry):
        if not lineup:
            if "lineup" in json_data:
                y = draw_rich([("韩国 Nexon 守望先锋官网历史数据暂不可用。", muted_color)], y, dry)
            return draw_comparison(y, dry)
        for text in lineup.get("notes") or []:
            y = draw_rich([(text, highlight_color)], y, dry) + 8
        if not dry:
            scope = (lineup.get("map_name") or "本场地图") if lineup["mapped"] else "全部地图"
            _draw_mixed(draw, (text_x, y), f"韩国 Nexon 守望先锋官网  /  竞技全段位  /  {scope}", 17, muted_color)
            rate = lineup["rate"]
            draw.text((text_x, y + 55), "我方预计胜率", font=_font_chinese(21), fill=ally, anchor="lm")
            draw.text((text_x + 144, y + 54), f"{rate:.1f}%", font=_font_en_oblique(38), fill=ally, anchor="lm")
            draw.text((right - 104, y + 55), "敌方", font=_font_chinese(21), fill=enemy, anchor="rm")
            draw.text((right, y + 54), f"{100-rate:.1f}%", font=_font_en_oblique(38), fill=enemy, anchor="rm")
            split = text_x + round(text_w * rate / 100)
            if split > text_x + 2:
                draw.rounded_rectangle((text_x, y + 84, split - 2, y + 95), radius=5, fill=ally)
            if split < right - 2:
                draw.rounded_rectangle((split + 2, y + 84, right, y + 95), radius=5, fill=enemy)
            for i, (label, value) in enumerate(zip(("克制", "协同", "地图"), lineup["factors"])):
                unavailable = i == 2 and not lineup["mapped"]
                value_text = "—" if unavailable else f"{value:+.1f}%" if abs(value) >= .05 else "0.0%"
                cx = text_x + (2 * i + 1) * text_w // 6
                draw.text((cx - 12, y + 123), label, font=_font_chinese(19), fill=muted_color, anchor="rm")
                _draw_mixed(draw, (cx, y + 112), value_text, 19, body_color)
        return draw_comparison(y + 143, dry)

    def draw_swaps(y, dry):
        portraits = {}
        heroes = {h["name"]: h for h in config.get("heroList", []) if h.get("name")}

        def draw_hero(x, mid, name, gain=None):
            if name not in portraits:
                portraits[name] = _match_hero_art(heroes.get(name, {}), {}, 62)
            image.alpha_composite(portraits[name], (x, mid - 31))
            face = _font_chinese(19)
            draw.text((x + 64, mid), _fit_text(draw, name, face, 115), font=face, fill=body_color, anchor="lm")
            if gain is not None:
                draw.text((x + 247, mid), f"+{gain:.1f}", font=_font_meta(19), fill=ally, anchor="rm")

        for hero, options in lineup.get("swaps") or []:
            if not dry:
                draw.rounded_rectangle((text_x, y, right, y + 64), radius=7, fill=tile)
                draw_hero(text_x + 5, y + 32, hero)
                draw.text((text_x + 198, y + 32), "→", font=_font_chinese(24), anchor="mm", fill=muted_color)
                if not options:
                    draw.text((text_x + 243, y + 32), "暂无更优选择", font=_font_chinese(18), fill=muted_color, anchor="lm")
                for i, (name, gain) in enumerate(options[:3]):
                    draw_hero(text_x + 222 + i * 272, y + 32, name, gain)
            y += 70
        if not dry:
            _draw_mixed(draw, (text_x, y + 9), "按展示英雄逐位替换，数值表示预计胜率提升的百分点。", 17, muted_color)
        y += 38
        bans = lineup.get("bans")
        if bans is not None:
            if not dry:
                heading("禁用建议", y + 29)
                if not bans:
                    draw.text((text_x + 160, y + 43), "暂无建议", font=_font_chinese(18), fill=muted_color, anchor="lm")
                for i, name in enumerate(bans[:5]):
                    draw_hero(text_x + 144 + i * ((text_w - 144) // 5), y + 43, name)
            y += 80
        return y

    # Measure the same text runs and table rows used for painting each section.
    sections = []
    if has_ai or focus or target_hero_images:
        sections.append(("", "", draw_focus))
    if highlight or roles or outstanding or overview:
        sections.append(("关键数据红黑榜" if highlight or roles or outstanding else "比赛回顾", "", draw_highlights))
    if ranks:
        sections.append(("个人全场排名", "", draw_ranks))
    if carry:
        hint = GRADE_HINT
        if any(row.get("provisional") for row in carry):
            hint += " · 仅供参考"
        sections.append(("全场表现评分", hint, draw_carry))
    if attributes or evaluation or extra:
        sections.append(("团队属性与综合评价" if evaluation else "团队属性", "满分 100", draw_attributes))
    if lineup or actual or "lineup" in json_data:
        sections.append(("阵容评价", "", draw_lineup))
    if lineup and (lineup.get("swaps") or lineup.get("bans") is not None):
        sections.append(("我方更换建议", "", draw_swaps))

    y = 150
    panels = []
    for title, hint, paint in sections:
        start = y + 21 + (48 if title else 0)
        bottom = paint(start, True) + 19
        panels.append((y, bottom, start, title, hint, paint))
        y = bottom + 16
    generated = clean(json_data.get("generated_at"))
    image = Image.new("RGBA", (width, y + (40 if generated or footer_source else 12)), background)
    draw = ImageDraw.Draw(image)
    mode = "AI 锐评" if has_ai else "对局分析"
    _draw_player_card(image, config, player_name or focus_id, player_card or {},
                      map_guid=map_guid or match.get("mapGuid"), bnet_id=bnet_id,
                      risk_status=risk_status, map_image=map_icon_img, reserve_right=246,
                      subtitle=f"{mode}  ·  {map_name or '本场对局'}")
    result = match_result or "总览"
    result_color = {"胜利": ally, "失败": enemy}.get(result, body_color)
    card_right = width - padding
    draw.rounded_rectangle((card_right - 225, 23, card_right, 87), radius=9, fill="#1D2C40")
    draw_map_mode_icon(image, map_name, card_right - 210, 42, 26)
    draw.text((card_right - 171, 55), result, font=_font_chinese(24), fill=result_color, anchor="lm")
    # Use elapsed time when the raw scores don't agree with the reported result.
    seconds = int(match.get("gameTimeSec") or 0)
    detail = f"{seconds // 60:02d}:{seconds % 60:02d}" if seconds else ""
    if score := verified_score(match):
        detail = f"{score[0]} - {score[1]}"
    draw.text((card_right - 53, 54), detail, font=_font_en_oblique(39), fill=body_color, anchor="mm")
    for top, bottom, start, title, hint, paint in panels:
        draw.rounded_rectangle((padding, top, width - padding, bottom), radius=14, fill=panel)
        if title:
            heading(title, top + 20)
        if hint:
            _draw_mixed(draw, (right - _mixed_width(draw, hint, 17), top + 24), hint, 17, muted_color)
        paint(start, False)
    if footer_source:
        _draw_mixed(draw, (padding, y + 1), f"提示词来源  {footer_source}", 16, muted_color)
    if generated:
        stamp = f"生成时间  {generated}"
        _draw_mixed(draw, (width - padding - _mixed_width(draw, stamp, 16), y + 1), stamp, 16, muted_color)
    return _pil_to_rendered(image)


def map_icon_image_for_match(match_data: dict[str, Any]) -> Any:
    config = _load_ow_config()
    map_info = _find_map(config, match_data.get("mapGuid"))
    return _load_icon_rgba(str(map_info.get("icon") or ""), size=None)


def map_name_for_match(match_data: dict[str, Any]) -> str:
    config = _load_ow_config()
    map_info = _find_map(config, match_data.get("mapGuid"))
    return str(map_info.get("name") or "未知地图")
