"""Adaptive season-report image, sharing the daily summary's assets and typography."""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import json
import math
import re
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageOps

from ...constants.ranks import (
    RAW_RANK_ID_TO_NAME, display_rank_label, get_rank_name, get_rank_score, get_rank_sub_tier,
    is_unranked_placeholder, rank_name_cn, rank_name_to_icon_level, raw_rank_score_parts, stadium_rank,
)
from ...constants.rank_queues import QUEUE_LABELS, RANK_QUEUE_ORDER, ROLE_LABELS, queue_mode
from ..dashen_promo import append_dashen_promo
from .engine import _load_runtime
from .season_report import HIGHLIGHT_TYPES, RESOURCE_DIR, fmt, mapping, mode_name, rows
from .season_report_fields import first_value, name_text, number
from .season_report_ranks import rank_role
from .season_loot import count_value, loot_panel_height, render_loot_panel
from .runtime.period_activity import hourly_activity
from .runtime.season_panels import (
    draw_season_heroes, draw_season_panel, season_glow,
    season_hero_columns, season_hero_height, season_panel_height,
)
from .runtime.summary_perks import PerkCatalog, guid
from .runtime.summary_style import (
    C, RADIUS_CARD, RADIUS_CHIP, RADIUS_TILE,
    themed, tinted as tint, vertical_scrim, with_alpha,
)

PAGE_W = 1400
PAGE_L, PAGE_R = 40, 1360
CARD_W = PAGE_R - PAGE_L
CARD_PAD = 24
INNER_L, INNER_R = PAGE_L + CARD_PAD, PAGE_R - CARD_PAD
INNER_W = INNER_R - INNER_L
SECTION_GAP = 20

ROLE_ICON_FILES = {"tank": "tank.png", "dps": "dps.png", "healer": "healer.png"}
ROLE_COLOR_KEYS = {"tank": "Tank", "dps": "Damage", "healer": "Support"}
FRIEND_GROUP_LABELS = {1: "最长组队搭档", 2: "默契同行搭档", 3: "最佳胜率搭档", None: "其他组队记录"}
UNRANKED_LABELS = {"未完成定级", "未定级", "Unranked", "None"}


def plain_text(value):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html.unescape(str(value)))).strip()


def perk_title(value):
    # Some config names append a description after an HTML line break.
    return plain_text(re.split(r"<br\s*/?>|\n", str(value or ""), maxsplit=1, flags=re.I)[0])


def is_percentage_label(label):
    return any(word in label for word in ("命中率", "胜率", "准确率", "暴击率"))


def date_text(value):
    try:
        return dt.datetime.strptime(str(value), "%Y%m%d").strftime("%Y/%m/%d")
    except (ValueError, TypeError):
        return "—"


def split_battletag(raw_name, fallback=""):
    full = name_text(raw_name) or str(fallback or "")
    base, marker, tag = full.rpartition("#")
    if marker and base:
        return base, f"#{tag}"
    return full, ""


def rank_heroes(row):
    value = row.get("most_play_hero_guid")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    values = value if isinstance(value, list) else [value]
    return list(dict.fromkeys(key for value in values if (key := guid(value)).isdecimal() and key != "0"))


def rank_label(info, is_stadium=False):
    name = get_rank_name(info)
    if is_unranked_placeholder(info) or str(name).casefold() in {"none", "unranked"}:
        return rank_name_cn("Unranked")
    tier = get_rank_sub_tier(info)
    if is_stadium:
        level, label = stadium_rank(f"{name}{tier or ''}")
        return label if level else ""
    if not rank_name_to_icon_level(name):
        parts = raw_rank_score_parts(get_rank_score(info))
        if parts is None:
            return ""
        name, tier = RAW_RANK_ID_TO_NAME[parts[0]], parts[1]
    return f"{rank_name_cn(name)}{tier if tier else ''}"


def report_rank_label(value, queue_type=None):
    label = name_text(display_rank_label(value))
    if not label:
        return ""
    if queue_type == "stadium":
        return stadium_rank(label)[1]
    base = re.sub(r"\s*\d+$", "", label)
    return rank_name_cn(base) + label[len(base):] if rank_name_to_icon_level(base) else label


def has_match_context(row):
    return any(name_text(row.get(key)) for key in ("hero_name", "hero_icon", "map_name")) or any(
        guid(row.get(key)) not in {"", "0"} for key in ("hero", "map")
    ) or any(number(row.get(key)) is not None for key in (
        "kill", "assist", "death", "result", "team_score", "opponent_score", "damage", "cure", "resist_damage",
    )) or bool(row.get("perks"))


def has_match_detail(row):
    return has_match_context(row) or bool(row.get("rank"))


def has_highlight_card_data(row):
    return (
        guid(row.get("hero")) not in {"", "0"}
        or any(name_text(row.get(key)) for key in ("hero_name", "hero_icon"))
        or any(number(row.get(key)) is not None for key in ("kill", "assist", "death"))
        or all(number(row.get(key)) is not None for key in ("team_score", "opponent_score"))
    )


def highlight_value(row, match_rank):
    match_type = row.get("match_type")
    value = number(row.get("value"))
    if match_type == 8 and match_rank:
        return match_rank
    if match_type == 5:
        try:
            return dt.datetime.fromisoformat(name_text(row.get("value"))).strftime("%m/%d %H:%M")
        except ValueError:
            timestamp = number(row.get("begin_ts"))
            if timestamp and timestamp > 0:
                seconds = timestamp / 1000 if timestamp >= 10**11 else timestamp
                try:
                    return dt.datetime.fromtimestamp(seconds, dt.timezone(dt.timedelta(hours=8))).strftime("%m/%d %H:%M")
                except (OverflowError, OSError, ValueError):
                    pass
        return "—"
    if match_type in (6, 7):
        return fmt(value, 2, " 分钟")
    if match_type == 4:
        return fmt(value, suffix=" 赞")
    return fmt(value)


def role_accent(role_key):
    mapped = ROLE_COLOR_KEYS.get(str(role_key or "").lower())
    return C.ROLE_COLORS.get(mapped) if mapped else None


def queue_accent(queue_type, role_key):
    if queue_type == "stadium":
        return role_accent(role_key) or C.DRAW
    if queue_type == "open":
        return C.ACCENT
    return role_accent(role_key) or C.INFO


def winrate_tone(rate_pct):
    val = number(rate_pct)
    if val is None:
        return C.MUTED
    if val >= 50.5:
        return C.WIN
    if val <= 49.5:
        return C.LOSS
    return C.DRAW


def percentile_tone(rate_pct):
    """Map rank-ratio percentage (lower = higher percentile) to BAND_COLORS."""
    val = number(rate_pct)
    if val is None or not (0 <= val <= 100):
        return C.MUTED, False
    bands = C.BAND_COLORS
    if val <= 2:
        return bands["top2"], True
    if val <= 5:
        return bands["top5"], True
    if val <= 10:
        return bands["top10"], True
    if val <= 20:
        return bands["top20"], False
    if val <= 50:
        return bands["above_median"], False
    return C.MUTED, False


def highlight_accent(match_type):
    return {
        8: C.DRAW,
        7: C.ACCENT,
        6: C.TEAL,
        5: C.PURPLE,
        4: C.WIN,
        3: C.WIN,
        2: C.PURPLE,
        1: C.ACCENT,
    }.get(match_type, C.INFO)


@themed
async def render_report(report, role_id):
    s = _load_runtime().summary
    season, overview = report["season"], report["overview"]
    queue_order = {key: index for index, key in enumerate(RANK_QUEUE_ORDER)}
    ranks = sorted(report["ranks"], key=lambda row: queue_order.get(row.get("queue_key"), len(queue_order)))
    role_order = {role: index for index, role in enumerate(ROLE_LABELS)}
    heroes = sorted(report["heroes"], key=lambda row: role_order.get(row.get("role_key") or rank_role(row), len(role_order)))
    focus = report["focus"]
    focus_rows = [
        row for row in rows(focus.get("stat_map"))
        if name_text(row.get("index_name")) and number(row.get("index_value")) is not None
    ]
    focus_hero = guid(focus.get("role_most_play_hero_guid"))
    focus_index = next(
        (i for i, row in enumerate(heroes)
         if focus_hero not in {"", "0"} and guid(row.get("role_most_play_hero_guid")) == focus_hero),
        None,
    )

    friends = report["friends"]
    friend_groups = {group: [] for group in FRIEND_GROUP_LABELS}
    for row in friends:
        group = number(row.get("friend_type"))
        friend_groups[group if group in FRIEND_GROUP_LABELS else None].append(row)
    for group in friend_groups.values():
        group.sort(key=lambda row: first_value(number(row.get("rank")), math.inf))
    friend_team = report.get("friend_team") or []
    lost_friends = sorted(
        report.get("lost_friends") or [],
        key=lambda row: -first_value(number(row.get("lost_day")), -1),
    )
    low = report.get("low_win_heroes", [])
    highlights = [
        row for row in report.get("highlights", [])
        if row.get("value") is not None or has_match_detail(row)
    ]
    season_statistics = report.get("season_statistics")
    chart_matches = report.get("season_chart_matches") or []
    weather_matches = [match for match in chart_matches if match["matchRet"] is not None]
    activity = hourly_activity(chart_matches, {})
    daily_chart_h, activity_chart_h = 306, 196
    weather_h = 0
    if weather_matches:
        _, _, weeks = s._weather_calendar_range(s._daily_win_stats(weather_matches))
        weather_h = max(306, 62 + weeks * 42)
    right_charts_h = (daily_chart_h if weather_matches else 0) + (activity_chart_h if activity["valid"] else 0)
    if weather_matches and activity["valid"]:
        right_charts_h += 22
    charts_h = max(weather_h, right_charts_h)
    season_roster = season_hero_columns(s.HERO_BY_GUID, s._role_label, INNER_W) if season_statistics else []
    roster_h = season_hero_height(season_roster)
    perk_catalog = PerkCatalog(s.OW_CONFIG)
    map_aliases = {
        guid(value): str(item["guid"])
        for item in rows(s.OW_CONFIG.get("mapList")) if item.get("guid")
        for value in (item.get("guid"), item.get("id")) if value
    }

    def hero_name(hero, fallback=None):
        resolved = name_text(s._hero_name(guid(hero)))
        if resolved and resolved != "Unknown Hero":
            return resolved
        return name_text(fallback)

    def hero_role_color(hero, fallback=None):
        label = s._role_label(guid(hero))
        return C.ROLE_COLORS.get(label) or fallback or C.INFO

    def map_key(row):
        key = guid(row.get("map"))
        return map_aliases.get(key, key)

    def match_hero_icon(row):
        return s._hero_icon_url(guid(row.get("hero"))) or row.get("hero_icon")

    highlight_map_urls = {
        id(row): url for row in highlights
        if has_highlight_card_data(row) and (url := s._map_icon_url(map_key(row)))
    }
    map_urls = list(dict.fromkeys(highlight_map_urls.values()))
    map_images = dict(zip(map_urls, await asyncio.gather(*(s._load_summary_image(url) for url in map_urls))))

    def highlight_map(row):
        return map_images.get(highlight_map_urls.get(id(row)))

    def perks_for(row):
        choices = [
            {"guid": key, "level": count_value(first_value(perk.get("perkLevel"), perk.get("level"))) or 0}
            for perk in rows(row.get("perks"))
            if (key := guid(perk.get("guid") or perk.get("id") or perk.get("perkGuid") or perk.get("value")))
        ]
        found = [{**perk, "name": perk_title(perk["name"])} for perk in perk_catalog.resolve(row.get("hero"), choices)]
        return [perk for perk in found if perk["icon"] or name_text(perk["name"])][:2]

    # --- Prepare Overview Data (Core KPIs, Combat Metrics, Season Records) ---
    season_matches = number(season.get("match_cnt"))
    overview_matches = number(overview.get("match_cnt"))
    total_matches = first_value(season_matches, overview_matches)
    matches_extra = (
        f"总览场次 {fmt(overview_matches)}"
        if season_matches is not None and overview_matches is not None and season_matches != overview_matches
        else ""
    )
    online_time = number(season.get("online_time"))
    overview_online = number(overview.get("online_time"))
    primary_online = first_value(online_time, overview_online)
    ahead_rate = number(season.get("ahead_rate"))
    win_raw = number(overview.get("win_rate"))
    win_pct = win_raw * 100 if win_raw is not None else None
    active_days = number(overview.get("active_day_cnt"))

    core = [
        {
            "label": "总场次",
            "value": fmt(total_matches),
            "unit": "场" if total_matches is not None else "",
            "rate": None,
            "extra": matches_extra,
            "extra_color": C.MUTED,
            "color": C.INFO,
        },
        {
            "label": "赛季胜率",
            "value": fmt(win_pct, 1, "%"),
            "unit": "",
            "rate": number(overview.get("win_rate_rate")),
            "extra": "",
            "extra_color": C.MUTED,
            "color": winrate_tone(win_pct),
        },
        {
            "label": "在线时长",
            "value": fmt(primary_online, 2 if online_time is not None else 0),
            "unit": "小时" if primary_online is not None else "",
            "rate": number(overview.get("online_time_rate")),
            "extra": f"超越 {fmt(ahead_rate, 2, '%')}" if ahead_rate is not None else "",
            "extra_color": C.WIN,
            "color": C.TEAL,
        },
        {
            "label": "活跃天数",
            "value": fmt(active_days),
            "unit": "天" if active_days is not None else "",
            "rate": number(overview.get("active_day_rate")),
            "extra": "",
            "extra_color": C.MUTED,
            "color": C.ACCENT,
        },
    ]
    core = [item for item in core if item["value"] != "—" or item["rate"] is not None or item["extra"]]

    combat_specs = (
        ("消灭", "kill_sum", "kill_rnk_rate", C.INK),
        ("助攻", "assist_sum", "assist_rnk_rate", C.INFO),
        ("伤害", "damage_sum", "damage_rnk_rate", C.DRAW),
        ("治疗", "cure_sum", "cure_rnk_rate", C.WIN),
        ("阻挡", "resist_damage_sum", "resist_damage_rate", C.PURPLE),
    )
    combat = []
    for label, key, rate_key, color in combat_specs:
        val_str = fmt(overview.get(key))
        rate_val = number(overview.get(rate_key))
        if val_str != "—" or rate_val is not None:
            combat.append({"label": label, "value": val_str, "rate": rate_val, "color": color})

    scalar_records = [
        ("收到赞赏", fmt(season.get("get_honors_cnt")), C.WIN),
        ("送出赞赏", fmt(season.get("send_honors_cnt")), C.TEAL),
        ("单日最长在线", fmt(season.get("oneday_max_online_time"), 2, " 小时"), C.INFO),
    ]
    longest_day = date_text(season.get("oneday_max_online_dt"))
    if longest_day != "—":
        scalar_records.append(("在线最久的一天", longest_day, C.INK))
    scalar_records.extend([
        ("角斗领域场次", fmt(season.get("stadium_match_cnt")), C.INFO),
        ("角斗领域经济", fmt(season.get("stadium_worth")), C.DRAW),
    ])
    scalar_records = [item for item in scalar_records if item[1] != "—"]

    favourite_mode_id = first_value(season.get("mode_most_play"), overview.get("mode_most_play"))
    favourite_mode = mode_name(favourite_mode_id)
    if not favourite_mode and favourite_mode_id is not None:
        mode_id = guid(favourite_mode_id)
        favourite_mode = f"未知模式 #{mode_id}" if mode_id.isdecimal() else "未知模式"
    favourite_count = number(season.get("mode_most_play_match_cnt"))
    has_fav_mode = bool(favourite_mode or favourite_count is not None)
    has_records = bool(scalar_records or has_fav_mode)
    overview_main = bool(core or combat)

    # --- Dynamic Section Heights ---
    has_core_notes = any(item["rate"] is not None or item["extra"] for item in core)
    has_combat_rates = any(item["rate"] is not None for item in combat)
    core_h = (116 if has_core_notes else 88) if core else 0
    combat_h = (32 + (88 if has_combat_rates else 62)) if combat else 0
    overview_main_h = core_h + combat_h + (18 if core and combat else 0)

    rec_cols = 2 if overview_main else 4
    rec_grid_rows = math.ceil(len(scalar_records) / rec_cols) if scalar_records else 0
    rec_row_h = 52
    fav_mode_h = (54 if scalar_records else 48) if has_fav_mode else 0
    records_h = (42 + rec_grid_rows * rec_row_h + fav_mode_h + 6) if has_records else 0

    header_top, header_bottom = 32, 260
    sections = {}
    cursor = header_bottom + SECTION_GAP

    def add_section(key, height):
        nonlocal cursor
        sections[key] = (cursor, height)
        cursor += height + SECTION_GAP

    if overview_main or has_records:
        add_section("overview", 78 + max(overview_main_h, records_h))

    rank_row_h = 68
    if ranks:
        add_section("ranks", 102 + len(ranks) * rank_row_h)

    role_row_h = 66
    focus_cols = min(4, len(focus_rows)) if focus_rows else 4
    focus_cell_h = 74
    focus_grid_rows = math.ceil(len(focus_rows) / focus_cols) if focus_rows else 0
    focus_box_h = 0
    if focus_rows:
        grid_h = focus_grid_rows * focus_cell_h + max(0, focus_grid_rows - 1) * 10
        focus_box_h = max(106 if focus_grid_rows == 1 else 168, grid_h + 28)
    if heroes or focus_rows:
        heroes_body_h = (34 + len(heroes) * role_row_h) if heroes else 0
        focus_extra_h = (focus_box_h + (12 if heroes else 0)) if focus_rows else 0
        add_section("heroes", 78 + heroes_body_h + focus_extra_h)

    detailed_highlights = [row for row in highlights if highlight_map(row) is not None]
    compact_highlights = [row for row in highlights if highlight_map(row) is None]
    hl_rows_data = []
    if highlights:
        detail_cols = 3 if len(detailed_highlights) <= 3 else 4
        for start in range(0, len(detailed_highlights), detail_cols):
            chunk = detailed_highlights[start:start + detail_cols]
            row_perks = [perks_for(item) for item in chunk]
            hl_rows_data.append((chunk, row_perks, 290 if any(row_perks) else 248, detail_cols))
        if compact_highlights:
            hl_rows_data.append((compact_highlights, [()] * len(compact_highlights),
                                 94, max(4, len(compact_highlights))))
        hl_body_h = sum(rh for _, _, rh, _ in hl_rows_data) + max(0, len(hl_rows_data) - 1) * 14
        add_section("highlights", 80 + hl_body_h)

    if low:
        low_rows = math.ceil(len(low) / 3)
        add_section("low", 70 + low_rows * 56 + max(0, low_rows - 1) * 10)

    friend_row_h = 50
    team_cols = 2 if friends else 4
    team_rows = math.ceil(len(friend_team) / team_cols) if friend_team else 0
    team_h = (46 + team_rows * 48 + 8) if friend_team else 0
    inactivity_h = (46 + len(lost_friends) * 50 + 8) if lost_friends else 0
    if friends or friend_team or lost_friends:
        sidebar_h = team_h + inactivity_h + (14 if team_h and inactivity_h else 0)
        active_groups = [members for members in friend_groups.values() if members]
        friend_list_h = (
            54 + sum(26 + len(members) * friend_row_h + 6 for members in active_groups)
        ) if friends else 0
        add_section("friends", 80 + max(friend_list_h, sidebar_h))

    if report["lootbox"]:
        add_section("loot", loot_panel_height(CARD_W))

    if season_statistics or season_matches is not None or overview_matches is not None or favourite_count is not None:
        stats_h = (
            (86 + season_panel_height() + (16 + roster_h if roster_h else 0) + (32 + charts_h if charts_h else 0))
            if season_statistics else 168
        )
        add_section("statistics", stats_h)

    footer_y = cursor + 2
    canvas_h = footer_y + 30

    # --- Prefetch All Remote & Cached Assets ---
    banner_map_guid = None
    if season_statistics and season_statistics.get("maps"):
        banner_map_guid = str(season_statistics["maps"][0][0])
    if not banner_map_guid:
        for row in (*detailed_highlights, *(report.get("true_matches") or [])):
            candidate = map_key(row)
            if candidate and candidate != "0":
                banner_map_guid = candidate
                break

    urls = [report.get("icon")]
    if banner_map_guid:
        urls.append(s._map_icon_url(banner_map_guid))
    urls.extend(row.get("friend_icon") for row in (*friends, *friend_team, *lost_friends))
    guids = [r.get("role_most_play_hero_guid") for r in heroes]
    if focus_rows and focus_hero not in {"", "0"}:
        guids.append(focus_hero)
    guids.extend(g for r in ranks for g in rank_heroes(r)[:3])
    guids.extend(r.get("hero_guid") for r in low)
    all_perks = []
    for _, row_perks, _, _ in hl_rows_data:
        for plist in row_perks:
            all_perks.extend(plist)
    for row in detailed_highlights:
        urls.append(match_hero_icon(row))
    urls.extend(s._hero_icon_url(guid(g)) for g in guids if g)
    if all_perks and hasattr(s, "_prefetch_perk_icons"):
        await s._prefetch_perk_icons(all_perks)
    else:
        urls.extend(p["icon"] for p in all_perks if p.get("icon"))
    await s._prefetch_summary_images(urls)

    canvas = await s._make_period_background((PAGE_W, canvas_h), [])
    if C.REPORT_WASH:
        canvas = Image.alpha_composite(canvas.convert("RGBA"), Image.new("RGBA", canvas.size, C.REPORT_WASH))
    draw = s._summary_draw(canvas)

    # --- Core Drawing Primitives ---
    def text(x, y, value, size=20, color=C.INK, width=570, bold=False, anchor=None):
        font = s._load_font(size, bold=bold or size >= 26)
        rendered = s._truncate_to_width(draw, plain_text(value), font, width)
        draw.text((x, y), rendered, font=font, fill=color, anchor=anchor)
        return font, rendered

    def fit_text(x, y, value, width, max_size, min_size, color=C.INK, bold=True, anchor=None):
        clean = plain_text(value)
        font = s._fit_text_font(draw, clean, width, max_size, min_size, bold=bold)
        rendered = s._truncate_to_width(draw, clean, font, width)
        draw.text((x, y), rendered, font=font, fill=color, anchor=anchor)
        return font, rendered

    def card(x, y, w, h, title, *, subtitle="", quiet=False, accent=None):
        slash = (C.MUTED if quiet else C.ACCENT) if accent is None else accent
        draw.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=RADIUS_CARD, fill=C.SURFACE, outline=C.STROKE, width=1)
        draw.polygon([(x + 25, y + 21), (x + 31, y + 21), (x + 27, y + 41), (x + 21, y + 41)], fill=slash)
        text(x + 40, y + 17, title, 21 if quiet else 24, C.MUTED if quiet else C.INK, w - 260 if subtitle else w - 64, bold=True)
        if subtitle:
            text(x + w - CARD_PAD, y + 31, subtitle, 13, C.FAINT if quiet else C.MUTED, 360, anchor="rm")
        draw.line((x + CARD_PAD, y + 56, x + w - CARD_PAD, y + 56), fill=C.HAIRLINE, width=1)

    def paste(asset, x, y, w, h, radius=10, contain=False):
        asset = asset.convert("RGBA")
        if contain:
            fitted = ImageOps.contain(asset, (w, h), Image.Resampling.LANCZOS)
            canvas.paste(fitted, (x + (w - fitted.width) // 2, y + (h - fitted.height) // 2), fitted)
        else:
            fitted = s._cover_fit(asset, (w, h))
            mask = ImageChops.multiply(fitted.getchannel("A"), s._rounded_mask((w, h), radius))
            canvas.paste(fitted, (x, y), mask)

    async def picture(url, x, y, w, h, radius=10, contain=False, ring=None, ring_width=2):
        asset = await s._load_summary_image(url)
        if asset is not None:
            paste(asset, x, y, w, h, radius, contain)
        else:
            draw.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=radius, fill=C.SURFACE_RAISED, outline=C.STROKE)
        if ring is not None:
            if radius >= min(w, h) // 2:
                draw.ellipse((x - 1, y - 1, x + w, y + h), outline=ring, width=ring_width)
            else:
                draw.rounded_rectangle((x - 1, y - 1, x + w, y + h), radius=radius + 1, outline=ring, width=ring_width)
        elif C.PORTRAIT_EDGE and radius >= min(w, h) // 2:
            draw.ellipse((x - 1, y - 1, x + w, y + h), outline=C.PORTRAIT_EDGE, width=1)

    def local_icon(path, x, y, w, h, *, gray=False, tint_color=None, tint_icon=False, emblem=False):
        try:
            with Image.open(path) as raw:
                asset = raw.convert("RGBA")
            if gray:
                alpha = asset.getchannel("A")
                asset = ImageOps.grayscale(asset).convert("RGBA")
                asset.putalpha(alpha)
            chosen_tint = tint_color or (C.ROLE_ICON if tint_icon else None)
            if chosen_tint:
                inked = Image.new("RGBA", asset.size, (*chosen_tint[:3], 255))
                inked.putalpha(asset.getchannel("A"))
                asset = inked
            if emblem and C.STICKER:
                asset = s._sticker_outline(ImageOps.contain(asset, (w - 6, h - 6), Image.Resampling.LANCZOS), C.STICKER)
            paste(asset, x, y, w, h, contain=True)
        except (OSError, ValueError):
            pass

    def badge(label, x, y, size=72, queue_type=None):
        if queue_type == "unknown":
            return
        clean = str(label or "").strip()
        if queue_type == "stadium":
            level, _ = stadium_rank(clean)
            if level:
                local_icon(RESOURCE_DIR / "rank_flat" / f"f{level}_pure.png", x, y, size, size, emblem=True)
                return
            if clean not in UNRANKED_LABELS:
                return
        level = rank_name_to_icon_level(re.sub(r"\d+\s*$", "", clean).strip())
        unranked = clean in UNRANKED_LABELS
        if level or unranked:
            local_icon(RESOURCE_DIR / "rank_flat" / f"{level or 8}_pure.png", x, y, size, size, gray=not level, emblem=True)

    def rank_bar(value, queue_type, x, y, *, highlight_color=None):
        label = report_rank_label(value, queue_type)
        if label in UNRANKED_LABELS:
            badge("未定级", x, y + 4, 28, None if queue_type == "unknown" else queue_type)
            text(x + 34, y + 9, "未定级", 15, C.MUTED, 72, bold=True)
            return
        if queue_type == "unknown":
            text(x + 2, y + 9, label or "—", 16, C.MUTED, 150, bold=True)
            return
        match = re.fullmatch(r"(.*?)\s*(\d+)", label)
        base, division = match.groups() if match else (label, "")
        if queue_type == "stadium":
            level, _ = stadium_rank(base)
        else:
            level = rank_name_to_icon_level(base)
        prefix = "c" if queue_type == "stadium" else ""
        asset = RESOURCE_DIR / "rank_flat" / f"{prefix}{level}.png"
        if not level or not asset.is_file():
            text(x + 2, y + 9, label or "—", 16, C.MUTED, 150, bold=True)
            return
        bar_w, bar_h = 114, 36
        local_icon(asset, x, y + 1, bar_w, bar_h)
        if division:
            draw.text(
                (x + round(bar_w * .73), y + 1 + bar_h // 2),
                division,
                font=s._load_font(21, bold=True),
                fill=(22, 25, 32),
                anchor="mm",
            )
        text(x + bar_w + 8, y + 9, base, 16, highlight_color or C.INK, 72, bold=True)

    def soft_tag(x, y, label, color=C.INFO, *, max_width=230, height=28, icon_role=None):
        """Borderless soft-tinted tag (like Daily Summary's profile tag)."""
        font = s._load_font(14, bold=True)
        icon_pad = 21 if icon_role in ROLE_ICON_FILES else 0
        clean = s._truncate_to_width(draw, plain_text(label), font, max_width - 20 - icon_pad)
        width = int(draw.textlength(clean, font=font)) + 20 + icon_pad
        draw.rounded_rectangle((x, y, x + width, y + height), radius=7, fill=tint(color, .18))
        if icon_pad:
            local_icon(RESOURCE_DIR / ROLE_ICON_FILES[icon_role], x + 9, y + (height - 16) // 2, 16, 16, tint_color=color)
        draw.text((x + 10 + icon_pad, y + height / 2), clean, font=font, fill=color, anchor="lm")
        return width

    def draw_battletag(x, y, raw_name, *, fallback="玩家", main_size=17, tag_size=13, max_width=240, color=C.INK):
        base, tag = split_battletag(raw_name, fallback)
        main_font = s._load_font(main_size, bold=True)
        tag_font = s._load_font(tag_size)
        tag_w = (s._text_size(draw, tag, tag_font)[0] + 6) if tag else 0
        if tag and max_width - tag_w < 72:
            tag_str = s._truncate_to_width(draw, tag, tag_font, max(0, max_width - 78))
            tag_w = (s._text_size(draw, tag_str, tag_font)[0] + 6) if tag_str else 0
        else:
            tag_str = tag
        base_str = s._truncate_to_width(draw, base, main_font, max(40, max_width - tag_w))
        draw.text((x, y), base_str, font=main_font, fill=color, anchor="lm")
        if tag_str:
            bw = s._text_size(draw, base_str, main_font)[0]
            draw.text((x + bw + 5, y + 1), tag_str, font=tag_font, fill=C.MUTED, anchor="lm")

    # =========================================================================
    # 0. TOP IDENTITY BANNER
    # =========================================================================
    header_box = (PAGE_L, header_top, PAGE_R, header_bottom)
    banner_url = s._map_icon_url(banner_map_guid) if banner_map_guid else None
    if not (banner_url and await s._paste_remote_cover(
        canvas, header_box, banner_url, radius=RADIUS_CARD, tint=None, scrim=C.BANNER_SCRIM
    )):
        draw.rounded_rectangle((PAGE_L, header_top, PAGE_R - 1, header_bottom - 1), radius=RADIUS_CARD, fill=C.SURFACE)
    draw.rounded_rectangle((PAGE_L, header_top, PAGE_R - 1, header_bottom - 1), radius=RADIUS_CARD, outline=C.STROKE, width=1)

    avatar_x, avatar_y, avatar_size = 66, 58, 112
    draw.ellipse(
        (avatar_x - 6, avatar_y - 6, avatar_x + avatar_size + 5, avatar_y + avatar_size + 5),
        outline=C.ACCENT,
        width=3,
    )
    avatar_img = await s._load_summary_image(report.get("icon"))
    base_name, discriminator = split_battletag(report.get("player_name"), role_id)
    if avatar_img is not None:
        paste(avatar_img, avatar_x, avatar_y, avatar_size, avatar_size, avatar_size // 2)
    else:
        draw.ellipse((avatar_x, avatar_y, avatar_x + avatar_size - 1, avatar_y + avatar_size - 1), fill=C.SURFACE_RAISED)
        draw.text(
            (avatar_x + avatar_size // 2, avatar_y + avatar_size // 2),
            (base_name[:1] or "?").upper(),
            font=s._load_font(40, bold=True),
            fill=C.ACCENT,
            anchor="mm",
        )

    name_x = 200
    name_font = s._load_battletag_font(44)
    fitted_name = s._truncate_to_width(draw, plain_text(base_name), name_font, 540)
    draw.text((name_x, 50), fitted_name, font=name_font, fill=C.INK)

    season_no = season.get("season", "—")
    subtitle_y = 104
    sub_x = name_x
    title_font = s._load_font(19)
    scope_title = f"第 {season_no} 赛季总结"
    if discriminator:
        suffix_font = s._load_battletag_font(20)
        baseline_y = subtitle_y + title_font.getmetrics()[0]
        draw.text((sub_x, baseline_y), discriminator, font=suffix_font, fill=C.MUTED, anchor="ls")
        sub_x += s._text_size(draw, discriminator, suffix_font)[0]
        scope_title = f" · {scope_title}"
    draw.text((sub_x, subtitle_y), scope_title, font=title_font, fill=C.MUTED)

    pill_y = 140
    px_cursor = name_x
    px_cursor += soft_tag(px_cursor, pill_y, f"第 {season_no} 赛季", C.ACCENT, max_width=150) + 8
    preferred_role_raw = overview.get("role_most_play")
    preferred_role_key = rank_role({"mode_type": preferred_role_raw})
    role_text = ROLE_LABELS.get(preferred_role_key) or (
        preferred_role_raw if preferred_role_raw in ROLE_LABELS.values() else ""
    )
    if not preferred_role_key and role_text:
        preferred_role_key = next((k for k, v in ROLE_LABELS.items() if v == role_text), None)
    if role_text:
        r_color = role_accent(preferred_role_key) or C.WIN
        px_cursor += soft_tag(
            px_cursor, pill_y, f"主打 · {role_text}", r_color, max_width=175, icon_role=preferred_role_key
        ) + 8
    preferred_mode = mode_name(overview.get("mode_most_play")) or favourite_mode
    if preferred_mode and px_cursor < 710:
        soft_tag(px_cursor, pill_y, preferred_mode, C.INFO, max_width=max(110, 755 - px_cursor))

    first_day = date_text(overview.get("first_landing_day"))
    meta_parts = []
    if first_day != "—":
        meta_parts.append(f"初次登陆 {first_day}")
    if active_days is not None:
        meta_parts.append(f"本季活跃 {fmt(active_days)} 天")
    honors_got = number(season.get("get_honors_cnt"))
    if honors_got is not None and honors_got > 0:
        meta_parts.append(f"收获赞赏 {fmt(honors_got)} 次")
    if meta_parts:
        text(name_x, 182, "  ·  ".join(meta_parts), 15, C.TEXT, 555)

    story_parts = []
    if ahead_rate is not None:
        story_parts.append(f"在线时长超越 {fmt(ahead_rate, 2, '%')} 玩家")
    if has_fav_mode and favourite_mode:
        fav_str = f"最钟爱{favourite_mode}" + (f"（{fmt(favourite_count)} 场）" if favourite_count is not None else "")
        story_parts.append(fav_str)
    if story_parts:
        text(name_x, 211, "，".join(story_parts) + "。", 14, C.MUTED, 555)

    # --- Header Right Zone: Open KPIs + Frameless Peak Rank + Slanted Role Share Bar ---
    kpi_left = 776
    ring_cx, ring_cy = kpi_left + 50, header_top + 74
    ring_ratio = max(0.0, min(1.0, (win_pct or 0.0) / 100.0)) if win_pct is not None else 0.0
    ring_label = fmt(win_pct, 1, "%") if win_pct is not None else "—"
    s._draw_winrate_ring(
        draw, ring_cx, ring_cy, 50, ring_ratio, winrate_tone(win_pct), ring_label, caption="赛季胜率"
    )

    highest = report_rank_label(overview.get("max_rank_level"))
    kpi_limit_r = 1168 if highest else 1332
    kpi_span = kpi_limit_r - (kpi_left + 124)
    m1_x = kpi_left + 126
    m2_x = m1_x + kpi_span // 2 + 4
    col_budget = kpi_span // 2 - 8
    fit_text(m1_x, header_top + 32, fmt(total_matches), col_budget, 38, 24, C.INFO, bold=True)
    text(m1_x, header_top + 82, "总场次", 15, C.MUTED, col_budget)

    hours_display = f"{fmt(primary_online, 1)}h" if primary_online is not None else "—"
    fit_text(m2_x, header_top + 32, hours_display, col_budget, 38, 24, C.TEAL, bold=True)
    text(m2_x, header_top + 82, "在线时长", 15, C.MUTED, col_budget)

    if highest:
        badge(highest, 1178, header_top + 31, 60)
        fit_text(1244, header_top + 35, highest, 92, 28, 18, C.DRAW, bold=True)
        text(1245, header_top + 82, "赛季最高", 15, C.MUTED, 92)

    role_counts = {"Tank": 0.0, "Damage": 0.0, "Support": 0.0}
    for row in heroes:
        r_key = row.get("role_key") or rank_role(row)
        mapped = ROLE_COLOR_KEYS.get(str(r_key or "").lower())
        cnt = number(row.get("role_match_cnt"))
        if mapped in role_counts and cnt and cnt > 0:
            role_counts[mapped] += cnt
    role_total = sum(role_counts.values())
    bar_x, bar_y, bar_w, bar_h = kpi_left, header_top + 150, 1334 - kpi_left, 13
    text(bar_x, bar_y - 26, "职责场次占比", 14, C.MUTED, 140)
    if role_total > 0:
        role_defs = [
            ("Tank", "重装", C.ROLE_COLORS["Tank"], "tank.png"),
            ("Damage", "输出", C.ROLE_COLORS["Damage"], "dps.png"),
            ("Support", "支援", C.ROLE_COLORS["Support"], "healer.png"),
        ]
        lx_cursor = bar_x + bar_w
        legend_font = s._load_font(13, bold=True)
        for r_id, r_label, r_col, r_asset in reversed(role_defs):
            active_role = role_counts[r_id] > 0
            leg_col = r_col if active_role else C.FAINT
            share_str = f"{r_label} {role_counts[r_id] / role_total:.0%}"
            sw = s._text_size(draw, share_str, legend_font)[0]
            lx_cursor -= sw
            draw.text((lx_cursor, bar_y - 24), share_str, font=legend_font, fill=leg_col)
            lx_cursor -= 21
            local_icon(RESOURCE_DIR / r_asset, int(lx_cursor), bar_y - 24, 17, 17, tint_color=leg_col)
            lx_cursor -= 14

        bar_img = Image.new("RGBA", (int(bar_w), bar_h), (*C.INK[:3], 26))
        bar_pen = ImageDraw.Draw(bar_img)
        active_segs = [(role_counts[r_id], r_col) for r_id, _, r_col, _ in role_defs if role_counts[r_id] > 0]
        edges = [(0.0, 0.0, 0.0)]
        acc = 0.0
        for (lv, _), (rv, _) in zip(active_segs, active_segs[1:]):
            acc += lv
            boundary = acc * bar_w / role_total
            slant = min(4.0, min(lv, rv) * bar_w / role_total * .25)
            half_gap = min(2.0, min(lv, rv) * bar_w / role_total * .15)
            edges.append((boundary, slant, half_gap))
        edges.append((float(bar_w), 0.0, 0.0))
        for idx, (_, seg_col) in enumerate(active_segs):
            lf, ls, lg = edges[idx]
            rt, rs, rg = edges[idx + 1]
            bar_pen.polygon(
                [(lf + ls + lg, 0), (rt + rs - rg, 0), (rt - rs - rg, bar_h - 1), (lf - ls + lg, bar_h - 1)],
                fill=(*seg_col[:3], 255),
            )
        canvas.paste(bar_img, (int(bar_x), bar_y), s._rounded_mask(bar_img.size, bar_h // 2))
    else:
        draw.rounded_rectangle((bar_x, bar_y, bar_x + bar_w, bar_y + bar_h), radius=bar_h / 2, fill=with_alpha(C.INK, 24))
        text(bar_x + bar_w, bar_y - 18, "暂无分职责场次", 12, C.FAINT, 140, anchor="rm")

    # =========================================================================
    # 1. SEASON OVERVIEW (Clean Open Grid + Hairlines, Zero Nested Boxes!)
    # =========================================================================
    if "overview" in sections:
        y, h = sections["overview"]
        ov_sub = f"总览样本 {fmt(overview_matches)} 场" if overview_matches is not None else ""
        card(PAGE_L, y, CARD_W, h, "赛季总览", subtitle=ov_sub)
        top = y + 68
        zone_h = max(overview_main_h, records_h)
        main_w = 772 if has_records else INNER_W

        if core:
            # Single quiet sunken band for L1 core metrics (no 4 separate bordered boxes)
            draw.rounded_rectangle((INNER_L, top, INNER_L + main_w, top + core_h), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN)
            c_count = len(core)
            col_w = main_w // c_count
            for i, item in enumerate(core):
                tx = INNER_L + i * col_w
                t_col = item["color"]
                if i:
                    draw.line((tx, top + 16, tx, top + core_h - 16), fill=C.HAIRLINE, width=1)
                draw.rounded_rectangle((tx + 18, top + 11, tx + 42, top + 14), radius=2, fill=t_col)
                text(tx + 18, top + 20, item["label"], 14, C.MUTED, col_w - 32, bold=True)

                val_y = top + 43
                val_budget = col_w - 32
                if item["unit"]:
                    u_font = s._load_font(13)
                    uw = s._text_size(draw, item["unit"], u_font)[0] + 5
                    v_font, v_str = fit_text(tx + 18, val_y, item["value"], val_budget - uw, 32, 20, t_col, bold=True)
                    vw = s._text_size(draw, v_str, v_font)[0]
                    draw.text((tx + 18 + vw + 5, val_y + 12), item["unit"], font=u_font, fill=C.MUTED)
                else:
                    fit_text(tx + 18, val_y, item["value"], val_budget, 32, 20, t_col, bold=True)

                note_y = top + 84
                if item["rate"] is not None:
                    r_tone, r_strong = percentile_tone(item["rate"])
                    text(
                        tx + 18, note_y,
                        f"排名比例 {fmt(item['rate'], 2, '%')}",
                        12, r_tone if r_strong or item["rate"] <= 35 else C.MUTED,
                        col_w - 28,
                        bold=r_strong,
                    )
                    note_y += 17
                if item["extra"]:
                    text(tx + 18, note_y, item["extra"], 12, item["extra_color"], col_w - 28, bold=(item["extra_color"] == C.WIN))

        if combat:
            combat_y = top + (core_h + 18 if core else 0)
            text(INNER_L, combat_y, "战斗数据", 15, C.ACCENT, 180, bold=True)
            if has_combat_rates:
                text(INNER_L + main_w, combat_y + 9, "含同服排名比例", 12, C.FAINT, 200, anchor="rm")
            draw.line((INNER_L, combat_y + 26, INNER_L + main_w, combat_y + 26), fill=C.HAIRLINE, width=1)

            cb_count = len(combat)
            cb_step = main_w // cb_count
            cb_top = combat_y + 34
            for i, item in enumerate(combat):
                cx = INNER_L + i * cb_step
                if i:
                    draw.line((cx - 10, cb_top + 4, cx - 10, cb_top + (74 if has_combat_rates else 48)), fill=C.HAIRLINE, width=1)
                r_tone, r_strong = percentile_tone(item["rate"])
                text(cx, cb_top, item["label"], 14, C.MUTED, cb_step - 18)
                fit_text(cx, cb_top + 22, item["value"], cb_step - 18, 25, 16, item["color"], bold=True)
                if item["rate"] is not None:
                    text(
                        cx, cb_top + 55,
                        f"排名比例 {fmt(item['rate'], 2, '%')}",
                        11, r_tone if item["rate"] <= 50 else C.MUTED,
                        cb_step - 18,
                        bold=r_strong,
                    )
                    if 0 <= item["rate"] <= 100:
                        s._draw_bar(draw, cx, cb_top + 75, cb_step - 24, 3, max(0.06, (100 - item["rate"]) / 100), r_tone)

        if has_records:
            rec_x = (INNER_L + main_w + 24) if overview_main else INNER_L
            rec_w = INNER_R - rec_x
            rec_box_h = zone_h if overview_main else records_h
            draw.rounded_rectangle((rec_x, top, INNER_R, top + rec_box_h), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN)
            text(rec_x + 18, top + 11, "赛季记录", 16, C.ACCENT, 180, bold=True)
            draw.line((rec_x + 18, top + 39, INNER_R - 18, top + 39), fill=C.HAIRLINE, width=1)

            grid_step = (rec_w - 36) // rec_cols
            avail_grid_h = rec_box_h - 46 - (54 if has_fav_mode else 6)
            eff_row_h = max(rec_row_h, min(68, avail_grid_h // max(1, rec_grid_rows))) if rec_grid_rows else rec_row_h
            for i, (label, val_str, col) in enumerate(scalar_records):
                gx = rec_x + 18 + (i % rec_cols) * grid_step
                gy = top + 46 + (i // rec_cols) * eff_row_h
                text(gx, gy, label, 13, C.MUTED, grid_step - 12)
                fit_text(gx, gy + 19, val_str, grid_step - 12, 20, 14, col, bold=True)

            if has_fav_mode:
                fav_top = top + rec_box_h - 52
                draw.line((rec_x + 18, fav_top - 4, INNER_R - 18, fav_top - 4), fill=C.HAIRLINE, width=1)
                text(rec_x + 18, fav_top + 3, "最常玩的模式", 12, C.MUTED, 150)
                count_badge = ""
                if favourite_count is not None:
                    share_suffix = ""
                    if total_matches and 0 < favourite_count <= total_matches:
                        share_suffix = f" · {favourite_count / total_matches:.0%}"
                    count_badge = f"{fmt(favourite_count)} 场{share_suffix}"
                if count_badge:
                    text(INNER_R - 18, fav_top + 28, count_badge, 16, C.INFO, 170, bold=True, anchor="rm")
                mode_w = (rec_w - 205) if count_badge else (rec_w - 36)
                fit_text(rec_x + 18, fav_top + 22, favourite_mode or "模式统计", mode_w, 18, 13, C.INK, bold=True)

    # =========================================================================
    # 2. COMPETITIVE RANKS (Frameless Hairline Rows + 省份#名次)
    # =========================================================================
    if "ranks" in sections:
        y, h = sections["ranks"]
        rank_games = [number(r.get("match_cnt")) or 0 for r in ranks]
        max_rank_games = max(rank_games or [1]) or 1
        total_rank_games = sum(g for g in rank_games if g > 0)
        rk_sub = f"共 {len(ranks)} 个排位队列" + (f" · 累计 {fmt(total_rank_games)} 场" if total_rank_games else "")
        card(PAGE_L, y, CARD_W, h, "排位表现", subtitle=rk_sub)

        col_role, col_final, col_max, col_cnt, col_wr, col_hero = INNER_L + 10, 318, 520, 722, 824, 942
        for cx, clabel in (
            (INNER_L, "队列 / 职责"),
            (col_final, "赛季结束"),
            (col_max, "赛季最高"),
            (col_cnt, "场次"),
            (col_wr, "胜率"),
            (col_hero, "常用英雄"),
        ):
            text(cx, y + 66, clabel, 14, C.MUTED, 140, bold=True)
        draw.line((INNER_L, y + 92, INNER_R, y + 92), fill=C.HAIRLINE, width=1)

        for i, row in enumerate(ranks):
            ry = y + 96 + i * rank_row_h
            role = row.get("role_type")
            queue_type = row.get("queue_type", "unknown")
            q_color = queue_accent(queue_type, role)

            draw.rounded_rectangle((INNER_L, ry + 13, INNER_L + 3, ry + rank_row_h - 15), radius=2, fill=q_color)

            role_label = ROLE_LABELS.get(role)
            queue_label = row.get("queue_label") or QUEUE_LABELS.get(queue_type, QUEUE_LABELS["unknown"])
            if queue_type == "unknown" and queue_label == role_label:
                queue_label = "队列未识别"
            main_label = role_label or ("职责未识别" if queue_type in {"preset", "stadium"} else queue_label)

            region = name_text(row.get("ip_province"))
            position = number(row.get("player_rank"))
            if region and position is not None and position > 0:
                ranking = f"{region}#{int(position)}"
            elif position is not None and position > 0:
                ranking = f"#{int(position)}"
            else:
                ranking = region
            top_offset = 10 if ranking else 21

            icon_name = ROLE_ICON_FILES.get(role)
            if icon_name:
                local_icon(RESOURCE_DIR / icon_name, col_role, ry + top_offset + 2, 20, 20, tint_color=q_color)
                lx_role = col_role + 28
            else:
                cx_d, cy_d = col_role + 9, ry + top_offset + 12
                draw.polygon([(cx_d, cy_d - 6), (cx_d + 6, cy_d), (cx_d, cy_d + 6), (cx_d - 6, cy_d)], outline=q_color, width=2)
                lx_role = col_role + 26

            lbl_font, lbl_str = text(lx_role, ry + top_offset, main_label, 19, C.INK, 128, bold=True)
            if queue_label != main_label:
                lw = s._text_size(draw, lbl_str, lbl_font)[0]
                qx = lx_role + lw + 8
                if qx < col_final - 44:
                    text(qx, ry + top_offset + 5, queue_label, 14, C.MUTED, col_final - qx - 8)

            if ranking:
                rk_tone = C.DRAW if (position is not None and 0 < position <= 500) else C.MUTED
                text(lx_role, ry + 38, ranking, 14, rk_tone, col_final - lx_role - 10, bold=(rk_tone == C.DRAW))

            final_lbl = report_rank_label(row.get("final_rank_level"), queue_type)
            max_lbl = report_rank_label(row.get("max_rank_level"), queue_type)
            rank_bar(row.get("final_rank_level"), queue_type, col_final, ry + 14)
            peak_tone = C.DRAW if (max_lbl and max_lbl not in UNRANKED_LABELS and max_lbl != final_lbl) else None
            rank_bar(row.get("max_rank_level"), queue_type, col_max, ry + 14, highlight_color=peak_tone)

            cnt_val = number(row.get("match_cnt"))
            fit_text(col_cnt, ry + 12, fmt(cnt_val), 82, 21, 15, C.INK, bold=True)
            if cnt_val is not None:
                s._draw_bar(draw, col_cnt, ry + 46, 72, 5, cnt_val / max_rank_games, q_color)

            wr_val = number(row.get("win_rate"))
            wr_col = winrate_tone(wr_val)
            fit_text(col_wr, ry + 12, fmt(wr_val, 1, "%"), 94, 21, 15, wr_col, bold=True)
            if wr_val is not None:
                s._draw_bar(draw, col_wr, ry + 46, 82, 5, wr_val / 100.0, wr_col)

            h_keys = rank_heroes(row)[:3]
            h_step = 128
            for j, h_key in enumerate(h_keys):
                hx = col_hero + j * h_step
                h_col = hero_role_color(h_key, q_color)
                await picture(s._hero_icon_url(h_key), hx, ry + 15, 34, 34, 17, ring=h_col, ring_width=2)
                fit_text(hx + 40, ry + 32, hero_name(h_key) or "—", h_step - 44, 14, 11, C.TEXT, bold=False, anchor="lm")
            if not h_keys:
                text(col_hero, ry + 32, "—", 15, C.FAINT, 60, anchor="lm")

            if i + 1 < len(ranks):
                draw.line((INNER_L, ry + rank_row_h - 2, INNER_R, ry + rank_row_h - 2), fill=C.HAIRLINE, width=1)

    # =========================================================================
    # 3. ROLE SUMMARY & HERO SPECIALIZATION (Open Grid Inside Single Sunken Panel)
    # =========================================================================
    if "heroes" in sections:
        y, h = sections["heroes"]
        role_games = [number(r.get("role_match_cnt")) or 0 for r in heroes]
        max_role_games = max(role_games or [1]) or 1
        sum_role_games = sum(g for g in role_games if g > 0)
        top_role_idx = role_games.index(max(role_games)) if any(g > 0 for g in role_games) else -1
        card(PAGE_L, y, CARD_W, h, "职责总结", subtitle="各职责代表英雄与累计表现")

        columns = (
            (INNER_L, "职责", None, C.INK),
            (236, "代表英雄", None, C.INK),
            (422, "场次", "role_match_cnt", C.INK),
            (524, "胜率", "role_win_rate", C.INK),
            (638, "消灭", "kill", C.INK),
            (754, "助攻", "assist", C.INFO),
            (874, "伤害", "damage", C.DRAW),
            (1032, "治疗", "cure", C.WIN),
            (1188, "阻挡", "resist_damage", C.PURPLE),
        )
        role_primary_keys = {
            "tank": {"resist_damage", "damage"},
            "dps": {"kill", "damage"},
            "healer": {"cure", "assist"},
        }

        async def draw_hero_details(top, attached, parent_role=None):
            f_accent = role_accent(parent_role) or hero_role_color(focus_hero, C.ACCENT)
            box = (INNER_L, top, INNER_R, top + focus_box_h)
            if attached:
                nx = 258
                draw.polygon([(nx - 8, top), (nx + 8, top), (nx, top - 7)], fill=C.SURFACE_SUNKEN)
            draw.rounded_rectangle(box, radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN, outline=C.HAIRLINE, width=1)

            spot_r = INNER_L + 192
            draw.line((spot_r, top + 16, spot_r, top + focus_box_h - 16), fill=C.HAIRLINE, width=1)
            f_name = hero_name(focus_hero, focus.get("role_most_play_hero_name")) or "主打英雄"
            portrait_url = s._hero_icon_url(focus_hero)
            if focus_grid_rows == 1:
                p_size = 62
                px, py = INNER_L + 16, top + (focus_box_h - p_size) // 2
                if portrait_url:
                    season_glow(canvas, (px - 2, py - 2, px + p_size + 2, py + p_size + 2), C, 12, spread=8, strength=145)
                await picture(portrait_url, px, py, p_size, p_size, 10, ring=f_accent, ring_width=2)
                fit_text(px + p_size + 12, py + 9, f_name, 96, 20, 15, C.INK, bold=True)
                text(px + p_size + 12, py + 38, "专项数据", 13, f_accent, 96, bold=True)
            else:
                p_size = 80
                block_h = p_size + 50
                px = INNER_L + (192 - p_size) // 2
                py = top + max(14, (focus_box_h - block_h) // 2)
                if portrait_url:
                    season_glow(canvas, (px - 2, py - 2, px + p_size + 2, py + p_size + 2), C, 14, spread=9, strength=160)
                await picture(portrait_url, px, py, p_size, p_size, 12, ring=f_accent, ring_width=2)
                cx_spot = INNER_L + 96
                fit_text(cx_spot, py + p_size + 17, f_name, 168, 20, 15, C.INK, bold=True, anchor="mm")
                text(cx_spot, py + p_size + 40, f"专项数据 · {len(focus_rows)} 项", 12, f_accent, 168, bold=True, anchor="mm")

            # Open 4-Column Stat Grid (no inner boxes, no pill frames around Top X%)
            grid_x = spot_r + 22
            grid_w = INNER_R - 20 - grid_x
            col_step = grid_w // focus_cols
            row_pitch = focus_cell_h + 10
            grid_total_h = focus_grid_rows * focus_cell_h + max(0, focus_grid_rows - 1) * 10
            grid_top = top + (focus_box_h - grid_total_h) // 2

            for idx, f_row in enumerate(focus_rows):
                col_i, row_i = idx % focus_cols, idx // focus_cols
                tx = grid_x + col_i * col_step
                ty_s = grid_top + row_i * row_pitch
                cell_inner_w = col_step - 22
                if col_i == 0 and row_i > 0:
                    draw.line((grid_x, ty_s - 6, INNER_R - 22, ty_s - 6), fill=C.HAIRLINE, width=1)
                if col_i > 0:
                    draw.line((tx - 11, ty_s + 4, tx - 11, ty_s + focus_cell_h - 6), fill=C.HAIRLINE, width=1)

                rate = number(f_row.get("index_rate"))
                t_tone, t_strong = percentile_tone(rate)
                rate_w = 0
                if rate is not None and 0 <= rate <= 100:
                    decimals = 2 if rate < 10 else 1
                    rate_lbl = f"Top {rate:.{decimals}f}%"
                    rf = s._load_font(11, bold=True)
                    rate_w = math.ceil(draw.textlength(rate_lbl, font=rf))
                    draw.text((tx + cell_inner_w, ty_s + 12), rate_lbl, font=rf, fill=t_tone, anchor="rm")

                label = name_text(f_row.get("index_name"))
                lbl_w = cell_inner_w - (rate_w + 8 if rate_w else 0)
                fit_text(tx, ty_s + 12, label, max(48, lbl_w), 13, 10, C.MUTED, bold=False, anchor="lm")

                is_pct = is_percentage_label(label)
                val_str = fmt(f_row.get("index_value"), 1 if is_pct or "效率" in label else 0, "%" if is_pct else "")
                val_color = t_tone if (t_strong and rate is not None and rate <= 5) else C.INK
                fit_text(tx, ty_s + 27, val_str, cell_inner_w, 26, 17, val_color, bold=True)
                if rate is not None and 0 <= rate <= 100:
                    s._draw_bar(draw, tx, ty_s + focus_cell_h - 7, cell_inner_w, 3, max(0.06, (100 - rate) / 100), t_tone)

        ty = y + 68
        if heroes:
            for cx, clabel, _, _ in columns:
                text(cx, y + 66, clabel, 14, C.MUTED, 140, bold=True)
            draw.line((INNER_L, y + 92, INNER_R, y + 92), fill=C.HAIRLINE, width=1)
            ty = y + 96

        for i, row in enumerate(heroes):
            role = row.get("role_key") or rank_role(row)
            r_col = role_accent(role) or C.INFO
            is_top_role = (i == top_role_idx and role_games[i] > 0)

            draw.rounded_rectangle((INNER_L, ty + 12, INNER_L + 3, ty + role_row_h - 14), radius=2, fill=r_col)

            icon_name = ROLE_ICON_FILES.get(role)
            has_share = sum_role_games > 0 and role_games[i] > 0
            r_off = 10 if has_share else 20
            if icon_name:
                local_icon(RESOURCE_DIR / icon_name, INNER_L + 10, ty + r_off + 2, 20, 20, tint_color=r_col)
            text(INNER_L + 38, ty + r_off, ROLE_LABELS.get(role, "职责未识别"), 19, C.INK, 118, bold=True)
            if has_share:
                text(INNER_L + 38, ty + 38, f"占比 {role_games[i] / sum_role_games:.0%}", 12, r_col, 110, bold=True)

            hero = guid(row.get("role_most_play_hero_guid"))
            portrait = s._hero_icon_url(hero)
            if portrait:
                if is_top_role:
                    season_glow(canvas, (234, ty + 9, 282, ty + 57), C, 24, spread=8, strength=155)
                await picture(portrait, 236, ty + 11, 44, 44, 22, ring=r_col, ring_width=2)
            hx = 290 if portrait else 236
            text(hx, ty + 33, hero_name(hero, row.get("role_most_play_hero_name")) or "—", 17, C.INK, 412 - hx, bold=True, anchor="lm")

            cnt_v = number(row.get("role_match_cnt"))
            fit_text(422, ty + 11, fmt(cnt_v), 88, 21, 15, C.INK, bold=True)
            if cnt_v is not None:
                s._draw_bar(draw, 422, ty + 45, 76, 5, cnt_v / max_role_games, r_col)

            wr_v = number(row.get("role_win_rate"))
            wr_c = winrate_tone(wr_v)
            fit_text(524, ty + 11, fmt(wr_v, 1, "%"), 96, 21, 15, wr_c, bold=True)
            if wr_v is not None:
                s._draw_bar(draw, 524, ty + 45, 84, 5, wr_v / 100.0, wr_c)

            primaries = role_primary_keys.get(role, set())
            for idx_col, (cx, _, key, col) in enumerate(columns[4:], start=4):
                next_x = columns[idx_col + 1][0] if idx_col + 1 < len(columns) else INNER_R - 4
                budget = next_x - cx - 12
                raw_num = number(row.get(key))
                val_str = fmt(raw_num)
                if raw_num == 0 or val_str == "—":
                    stat_col = C.FAINT
                elif key in primaries or col != C.INK:
                    stat_col = col
                else:
                    stat_col = C.TEXT
                fit_text(cx, ty + 19, val_str, budget, 21, 14, stat_col, bold=(raw_num not in (None, 0)))

            ty += role_row_h
            if focus_rows and i == focus_index:
                ty += 4
                await draw_hero_details(ty, attached=True, parent_role=role)
                ty += focus_box_h + 8
            elif i + 1 < len(heroes):
                draw.line((INNER_L, ty - 1, INNER_R, ty - 1), fill=C.HAIRLINE, width=1)

        if focus_rows and focus_index is None:
            if heroes:
                ty += 8
            await draw_hero_details(ty, attached=False)

    # =========================================================================
    # 4. SINGLE-MATCH HIGHLIGHTS (Clean Card Body + Borderless Perk Chips)
    # =========================================================================
    async def draw_perk_pill(px, py, pw, perk):
        level = perk.get("level")
        p_col = C.PURPLE if level == 2 else C.INFO
        draw.rounded_rectangle((px, py, px + pw, py + 25), radius=RADIUS_CHIP, fill=(*p_col[:3], 34))
        icon_asset = await s._load_summary_image(perk.get("icon")) if perk.get("icon") else None
        if icon_asset is not None:
            glyph = ImageOps.contain(icon_asset.convert("RGBA"), (17, 17), Image.Resampling.LANCZOS)
            colored = Image.new("RGBA", glyph.size, (*p_col[:3], 255))
            colored.putalpha(glyph.getchannel("A"))
            canvas.paste(colored, (px + 6 + (17 - glyph.width) // 2, py + 4 + (17 - glyph.height) // 2), colored)
        else:
            tag_ch = "Ⅱ" if level == 2 else "Ⅰ" if level == 1 else "◇"
            draw.text((px + 14, py + 12), tag_ch, font=s._load_font(12, bold=True), fill=p_col, anchor="mm")
        text(px + 27, py + 12, name_text(perk.get("name")) or "威能", 12, p_col, pw - 33, bold=True, anchor="lm")

    async def match_tile(row, row_perks, x, y, w, card_h, title, row_has_perks):
        m_type = row.get("match_type")
        accent = highlight_accent(m_type)
        category = queue_mode(row.get("game_mode"))
        match_rank = rank_label(mapping(row.get("rank")), category == "stadium")
        map_asset = highlight_map(row)
        if map_asset is None:
            draw.rounded_rectangle((x, y, x + w - 1, y + card_h - 1), radius=RADIUS_TILE,
                                   fill=C.SURFACE_RAISED, outline=C.HAIRLINE)
            content_y = y - 3
            draw.rounded_rectangle((x + 16, content_y + 16, x + 39, content_y + 19), radius=2, fill=accent)
            text(x + 16, content_y + 25, title, 15, accent, w - 32, bold=True)
            value = highlight_value(row, match_rank)
            value_x = x + 16
            if m_type == 8 and match_rank:
                badge(match_rank, value_x, content_y + 50, 30, category)
                value_x += 36
            max_size, min_size = (24, 14) if m_type == 5 else (30, 19)
            fit_text(value_x, content_y + 52, value, x + w - 16 - value_x, max_size, min_size, C.INK, bold=True)
            return
        tile_img = Image.new("RGBA", (w, card_h), C.SURFACE_RAISED)

        map_guid = map_key(row)
        banner_h = 108
        cover = s._cover_fit(map_asset.convert("RGBA"), (w, banner_h))
        if C.TILE_COVER_TINT:
            cover = Image.alpha_composite(cover, Image.new("RGBA", (w, banner_h), C.TILE_COVER_TINT))
        cover = Image.alpha_composite(cover, vertical_scrim((w, banner_h), 12, 248, C.SURFACE_RAISED[:3]))
        tile_img.paste(cover, (0, 0))
        canvas.paste(tile_img, (x, y), s._rounded_mask((w, card_h), RADIUS_TILE))
        draw.rounded_rectangle((x, y, x + w - 1, y + card_h - 1), radius=RADIUS_TILE, outline=C.HAIRLINE, width=1)

        if match_rank and m_type != 8:
            rk_font = s._load_font(14, bold=True)
            rk_txt = s._truncate_to_width(draw, match_rank, rk_font, 86)
            rk_w = math.ceil(draw.textlength(rk_txt, font=rk_font)) + 48
            draw.rounded_rectangle((x + 10, y + 10, x + 10 + rk_w, y + 44), radius=8, fill=C.CHIP)
            badge(match_rank, x + 15, y + 13, 28, category)
            draw.text((x + 47, y + 27), rk_txt, font=rk_font, fill=C.CHIP_TEXT, anchor="lm")
        else:
            raw_gm = str(row.get("game_mode") or "").lower()
            is_comp = "sport" in raw_gm or m_type == 8 or bool(match_rank)
            is_fight = "fight" in raw_gm
            mode_lbl = (
                ("角斗竞技" if is_comp else "角斗快速") if is_fight
                else ("竞技" if is_comp else "快速" if raw_gm else "")
            )
            if mode_lbl:
                m_col = C.MODE_COMP if is_comp else C.MODE_QUICK
                mf = s._load_font(12, bold=True)
                mw = math.ceil(draw.textlength(mode_lbl, font=mf)) + 22
                draw.rounded_rectangle((x + 10, y + 10, x + 10 + mw, y + 38), radius=7, fill=C.CHIP)
                draw.text((x + 10 + mw / 2, y + 24), mode_lbl, font=mf, fill=m_col, anchor="mm")

        result = number(row.get("result"))
        result_label = {1: "胜利", -1: "失败", 0: "平局"}.get(result)
        team_score, opponent_score = number(row.get("team_score")), number(row.get("opponent_score"))
        score = ""
        if team_score is not None and opponent_score is not None:
            score_result = (team_score > opponent_score) - (team_score < opponent_score)
            if result_label is None or score_result == result:
                score = f"{fmt(team_score)}:{fmt(opponent_score)}"
        badge_text = " · ".join(filter(None, (result_label, score)))
        if badge_text:
            badge_font = s._load_font(13, bold=True)
            badge_w = math.ceil(draw.textlength(badge_text, font=badge_font)) + 20
            right = x + w - 10
            draw.rounded_rectangle((right - badge_w, y + 10, right, y + 38), radius=7, fill=C.CHIP)
            r_color = {1: C.CHIP_WIN, -1: C.CHIP_LOSS}.get(result, C.CHIP_MUTED)
            draw.text((right - 10, y + 24), badge_text, font=badge_font, fill=r_color, anchor="rm")

        hero_icon = match_hero_icon(row)
        h_ring = hero_role_color(row.get("hero"), accent)
        if hero_icon:
            px_h, py_h, hs = x + w - 68, y + 70, 54
            draw.ellipse((px_h - 4, py_h - 4, px_h + hs + 3, py_h + hs + 3), fill=C.SURFACE_RAISED)
            await picture(hero_icon, px_h, py_h, hs, hs, hs // 2, ring=h_ring, ring_width=2)

        text(x + 16, y + 111, title, 14, accent, w - 96, bold=True)
        val_display = highlight_value(row, match_rank)
        if m_type == 8 and match_rank:
            badge(match_rank, x + 14, y + 133, 38, category)
            fit_text(x + 56, y + 135, val_display, w - 74, 28, 20, C.DRAW, bold=True)
        else:
            fit_text(x + 16, y + 134, val_display if val_display != "—" else title, w - 32, 29, 20, C.INK, bold=True)

        draw.line((x + 16, y + 178, x + w - 16, y + 178), fill=C.HAIRLINE, width=1)
        map_name = name_text(s._map_name(map_guid))
        if map_name == "Unknown Map":
            map_name = ""
        map_name = map_name or name_text(row.get("map_name"))
        h_label = hero_name(row.get("hero"), row.get("hero_name"))
        metadata = " · ".join(part for part in (h_label, map_name) if part)
        if metadata:
            mode_icon = bool(map_name and s.draw_map_mode_icon(canvas, map_guid, x + 15, y + 189, 17))
            m_off = 37 if mode_icon else 16
            text(x + m_off, y + 188, metadata, 14, C.TEXT, w - m_off - 14, bold=True)

        k_v, a_v, d_v = number(row.get("kill")), number(row.get("assist")), number(row.get("death"))
        stats = [
            f"{lbl} {fmt(val)}"
            for val, lbl in ((k_v, "消灭"), (a_v, "助攻"), (d_v, "死亡"))
            if val is not None
        ]
        kda_w = 0
        kad_y = (y + 224) if metadata else (y + 198)
        if k_v is not None and a_v is not None and d_v is not None:
            kda_str = f"KDA {(k_v + a_v) / max(1.0, d_v):.1f}"
            kf = s._load_font(12, bold=True)
            kda_w = math.ceil(draw.textlength(kda_str, font=kf))
            draw.text((x + w - 16, kad_y), kda_str, font=kf, fill=C.DRAW, anchor="rm")
        if stats:
            fit_text(x + 16, kad_y, " · ".join(stats), w - 32 - (kda_w + 10 if kda_w else 0), 13, 10, C.MUTED, bold=False, anchor="lm")

        if row_has_perks and row_perks:
            py_p = y + 250
            p_gap = 6
            pw = (w - 32 - p_gap) // 2 if len(row_perks) > 1 else (w - 32)
            for idx_p, perk in enumerate(row_perks):
                await draw_perk_pill(x + 16 + idx_p * (pw + p_gap), py_p, pw, perk)

    if "highlights" in sections:
        y, h = sections["highlights"]
        summary_only = len(compact_highlights)
        subtitle = f"本赛季 {len(highlights)} 项高光"
        if summary_only:
            subtitle += f" · {summary_only} 项仅有统计值"
        card(PAGE_L, y, CARD_W, h, "单场高光", subtitle=subtitle)
        hl_gap = 14
        ry_cursor = y + 68
        for chunk, row_perks, rh, cols in hl_rows_data:
            tile_w = (INNER_W - hl_gap * (cols - 1)) // cols
            has_perks = any(row_perks)
            for j, (row, plist) in enumerate(zip(chunk, row_perks)):
                title = HIGHLIGHT_TYPES.get(row.get("match_type"), ("对局高光",))[0]
                await match_tile(
                    row, plist, INNER_L + j * (tile_w + hl_gap), ry_cursor, tile_w, rh, title, has_perks
                )
            ry_cursor += rh + 14

    # =========================================================================
    # 5. LOW-WINRATE HEROES (Frameless 3-Column Layout + Low-Contrast Bars)
    # =========================================================================
    if "low" in sections:
        y, h = sections["low"]
        card(PAGE_L, y, CARD_W, h, "低胜率英雄", subtitle="小样本胜率易受单局波动影响，仅供复盘参考", quiet=True, accent=C.LOSS)
        lw_step = INNER_W // 3
        for i, row in enumerate(low):
            col_i, row_i = i % 3, i // 3
            tx = INNER_L + col_i * lw_step
            ty = y + 66 + row_i * 66
            cell_w = lw_step - 24
            if col_i > 0:
                draw.line((tx - 12, ty + 8, tx - 12, ty + 48), fill=C.HAIRLINE, width=1)
            hero = guid(row.get("hero_guid"))
            await picture(s._hero_icon_url(hero), tx, ty + 8, 40, 40, 20)
            text(tx + 52, ty + 7, hero_name(hero, row.get("hero_name")) or "英雄记录", 15, C.TEXT, cell_w - 135, bold=True)
            text(tx + 52, ty + 27, f"{fmt(row.get('match_cnt'))} 场", 12, C.MUTED, 120)
            wr_v = number(row.get("win_rate"))
            fit_text(tx + cell_w, ty + 18, fmt(wr_v, 1, "%"), 84, 19, 14, C.LOSS, bold=True, anchor="rm")
            if wr_v is not None:
                s._draw_bar(
                    draw, tx + 52, ty + 46, cell_w - 52, 4, wr_v / 100.0,
                    with_alpha(C.LOSS, 140), with_alpha(C.INK, 20),
                )

    # =========================================================================
    # 6. FRIENDS & SQUADS (Clean Subheaders & Single-Layer Sunken Sidebars)
    # =========================================================================
    if "friends" in sections:
        y, h = sections["friends"]
        card(PAGE_L, y, CARD_W, h, "好友与小队", subtitle="赛季开黑搭档、推荐阵容与故友动态")
        top = y + 68
        has_sidebar = bool(friend_team or lost_friends)

        async def friend_avatar(row, ax, ay, size, *, accent_col=C.INFO, dimmed=False):
            icon_url = row.get("friend_icon")
            asset = await s._load_summary_image(icon_url) if icon_url else None
            if asset is not None:
                if dimmed:
                    alpha = asset.convert("RGBA").getchannel("A")
                    gray = ImageOps.grayscale(asset).convert("RGBA")
                    gray.putalpha(alpha)
                    asset = gray
                paste(asset, ax, ay, size, size, size // 2)
                if C.PORTRAIT_EDGE:
                    draw.ellipse((ax - 1, ay - 1, ax + size, ay + size), outline=C.PORTRAIT_EDGE, width=1)
            else:
                base_n, _ = split_battletag(row.get("friend_name"), "?")
                fill_c = C.SURFACE_RAISED if dimmed else tint(accent_col, .18)
                txt_c = C.MUTED if dimmed else accent_col
                draw.ellipse((ax, ay, ax + size, ay + size), fill=fill_c)
                draw.text(
                    (ax + size // 2, ay + size // 2),
                    (base_n[:1] or "?").upper(),
                    font=s._load_font(max(13, size // 2 - 1), bold=True),
                    fill=txt_c,
                    anchor="mm",
                )

        if friends:
            list_w = 768 if has_sidebar else INNER_W
            cnt_col_x = INNER_L + list_w - 208
            wr_col_x = INNER_L + list_w - 92
            max_f_cnt = max((number(r.get("with_friend_match_cnt")) or 0 for r in friends), default=1) or 1

            text(INNER_L, top, "组队战绩", 16, C.ACCENT, 160, bold=True)
            for hx, hlbl in ((INNER_L, "好友"), (cnt_col_x, "组队场次"), (wr_col_x, "组队胜率")):
                text(hx, top + 28, hlbl, 13, C.MUTED, 100, bold=True)
            draw.line((INNER_L, top + 49, INNER_L + list_w, top + 49), fill=C.HAIRLINE, width=1)

            ty = top + 55
            first_group = True
            for group, members in friend_groups.items():
                if not members:
                    continue
                if not first_group:
                    draw.line((INNER_L, ty - 2, INNER_L + list_w, ty - 2), fill=C.HAIRLINE, width=1)
                first_group = False
                if group == 3:
                    avg_wr = sum(number(m.get("with_friend_win_rate")) or 50 for m in members) / len(members)
                    g_col = C.LOSS if avg_wr < 49.5 else C.WIN
                elif group == 2:
                    g_col = C.TEAL
                elif group == 1:
                    g_col = C.INFO
                else:
                    g_col = C.MUTED
                draw.rounded_rectangle((INNER_L, ty + 5, INNER_L + 3, ty + 19), radius=2, fill=g_col)
                text(INNER_L + 11, ty + 2, FRIEND_GROUP_LABELS[group], 13, g_col, 260, bold=True)
                ty += 25
                for i, row in enumerate(members):
                    cy = ty + friend_row_h // 2
                    await friend_avatar(row, INNER_L + 4, cy - 17, 34, accent_col=g_col)
                    draw_battletag(
                        INNER_L + 48, cy, row.get("friend_name"),
                        fallback="组队记录", main_size=16, tag_size=13, max_width=cnt_col_x - INNER_L - 64,
                    )
                    f_cnt = number(row.get("with_friend_match_cnt"))
                    fit_text(cnt_col_x, ty + 6, fmt(f_cnt), 92, 18, 14, C.INK, bold=True)
                    if f_cnt is not None:
                        s._draw_bar(draw, cnt_col_x, ty + 35, 74, 4, f_cnt / max_f_cnt, g_col)

                    f_wr = number(row.get("with_friend_win_rate"))
                    f_wr_col = winrate_tone(f_wr)
                    fit_text(wr_col_x, ty + 6, fmt(f_wr, 1, "%"), 90, 18, 14, f_wr_col, bold=True)
                    if f_wr is not None:
                        s._draw_bar(draw, wr_col_x, ty + 35, 78, 4, f_wr / 100.0, f_wr_col)

                    if i + 1 < len(members):
                        draw.line((INNER_L + 48, ty + friend_row_h - 1, INNER_L + list_w, ty + friend_row_h - 1), fill=C.HAIRLINE)
                    ty += friend_row_h
                ty += 6

        side_x = (INNER_L + 788) if friends else INNER_L
        side_w = INNER_R - side_x
        if friend_team:
            draw.rounded_rectangle((side_x, top, INNER_R, top + team_h), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN)
            text(side_x + 16, top + 11, "推荐小队", 16, C.ACCENT, 180, bold=True)
            text(INNER_R - 16, top + 21, f"{len(friend_team)} 人阵容", 12, C.MUTED, 110, anchor="rm")
            draw.line((side_x + 16, top + 39, INNER_R - 16, top + 39), fill=C.HAIRLINE)

            col_step = (side_w - 32) // team_cols
            for i, row in enumerate(friend_team):
                cx = side_x + 16 + (i % team_cols) * col_step
                cy_top = top + 46 + (i // team_cols) * 48
                await friend_avatar(row, cx, cy_top + 6, 34, accent_col=C.ACCENT)
                base_n, tag_n = split_battletag(row.get("friend_name"), "好友")
                if tag_n:
                    text(cx + 43, cy_top + 4, base_n, 14, C.INK, col_step - 52, bold=True)
                    text(cx + 43, cy_top + 24, tag_n, 11, C.MUTED, col_step - 52)
                else:
                    text(cx + 43, cy_top + 22, base_n, 14, C.INK, col_step - 52, bold=True, anchor="lm")

        if lost_friends:
            inactive_top = top + (team_h + 14 if team_h else 0)
            draw.rounded_rectangle((side_x, inactive_top, INNER_R, inactive_top + inactivity_h), radius=RADIUS_TILE, fill=C.SURFACE_SUNKEN)
            text(side_x + 16, inactive_top + 11, "久未活跃的好友", 16, C.MUTED, 240, bold=True)
            draw.line((side_x + 16, inactive_top + 39, INNER_R - 16, inactive_top + 39), fill=C.HAIRLINE)
            for i, row in enumerate(lost_friends):
                ty = inactive_top + 45 + i * 50
                await friend_avatar(row, side_x + 16, ty + 6, 34, dimmed=True)
                days = number(row.get("lost_day"))
                day_w = 0
                if days is not None:
                    day_lbl = f"未活跃 {fmt(days)} 天"
                    df = s._load_font(12, bold=True)
                    day_w = math.ceil(draw.textlength(day_lbl, font=df))
                    draw.text((INNER_R - 16, ty + 23), day_lbl, font=df, fill=C.MUTED, anchor="rm")
                name_budget = side_w - 76 - (day_w + 12 if day_w else 0)
                last_seen = date_text(str(row.get("lost_friend_max_act_dt") or "")[:10].replace("-", ""))
                if last_seen != "—":
                    draw_battletag(
                        side_x + 58, ty + 13, row.get("friend_name"),
                        fallback="好友", main_size=14, tag_size=12, max_width=name_budget, color=C.TEXT,
                    )
                    text(side_x + 58, ty + 27, f"最近活跃 {last_seen}", 11, C.FAINT, name_budget)
                else:
                    draw_battletag(
                        side_x + 58, ty + 23, row.get("friend_name"),
                        fallback="好友", main_size=14, tag_size=12, max_width=name_budget, color=C.TEXT,
                    )
                if i + 1 < len(lost_friends):
                    draw.line((side_x + 58, ty + 48, INNER_R - 16, ty + 48), fill=C.HAIRLINE)

    # =========================================================================
    # 7. LOOTBOX & 8. SEASON STATISTICS + FOOTER
    # =========================================================================
    if "loot" in sections:
        y, _ = sections["loot"]
        render_loot_panel(canvas, PAGE_L, y, CARD_W, report["lootbox"], s._load_font, s._summary_draw)

    if "statistics" in sections:
        y, h = sections["statistics"]
        st_sub = "基于赛季对局概览 · 高亮头像为本季已登场英雄" if season_statistics else "基础模式分布"
        card(PAGE_L, y, CARD_W, h, "赛季统计", subtitle=st_sub)
        top = y + 66
        if season_statistics:
            draw_season_panel(
                canvas, draw, season_statistics,
                (INNER_L, top, INNER_R, top + season_panel_height()),
                s._load_font, C, s._map_name, s._truncate_to_width, compare_period=False,
            )
            if roster_h:
                roster_ids = [key for _, grouped_rows in season_roster for row in grouped_rows for key, _ in row]
                portraits = await asyncio.gather(*(s._load_season_hero_portrait(key) for key in roster_ids))
                draw_season_heroes(
                    canvas, draw, season_roster, dict(zip(roster_ids, portraits)),
                    season_statistics["played_heroes"], INNER_L, top + season_panel_height() + 14,
                    INNER_W, s._load_font, C,
                )
            if charts_h:
                chart_y = top + season_panel_height() + (16 + roster_h if roster_h else 0) + 32
                draw.line((INNER_L, chart_y - 17, INNER_R, chart_y - 17), fill=C.HAIRLINE, width=1)
                charts_x, charts_w = INNER_L, INNER_W
                if weather_matches:
                    calendar_w = 620
                    charts_x = INNER_L + calendar_w + 36
                    charts_w = INNER_R - charts_x
                    s._draw_period_weather_calendar(draw, weather_matches, INNER_L, chart_y, calendar_w, weather_h)
                    draw.line((charts_x - 18, chart_y, charts_x - 18, chart_y + charts_h), fill=C.HAIRLINE, width=1)
                    s._draw_daily_results(draw, weather_matches, charts_x, chart_y, charts_w,
                                          daily_chart_h if activity["valid"] else charts_h)
                    chart_y += daily_chart_h + 22
                if activity["valid"]:
                    s._draw_activity_chart(draw, activity, charts_x, chart_y, charts_w, activity_chart_h,
                                           caption="赛季累计")
        else:
            text(INNER_L, top + 2, "赛季总场次", 14, C.MUTED, 158)
            fit_text(INNER_L, top + 24, fmt(total_matches), 158, 30, 20, C.INFO, bold=True)
            draw.line((INNER_L + 184, top + 4, INNER_L + 184, top + 60), fill=C.HAIRLINE, width=1)

            mode_x = INNER_L + 210
            if has_fav_mode:
                text(mode_x, top + 2, "最多游玩的模式", 14, C.MUTED, 220)
                mode_str = " · ".join(filter(None, (
                    favourite_mode,
                    fmt(favourite_count, suffix=" 场") if favourite_count is not None else "",
                )))
                has_bar = bool(total_matches and favourite_count is not None and 0 <= favourite_count <= total_matches)
                fit_text(mode_x, top + 26, mode_str, 460 if has_bar else INNER_R - mode_x, 22, 16, C.INK, bold=True)
                if has_bar:
                    share = favourite_count / total_matches
                    bx1, bx2 = mode_x + 485, INNER_R - 74
                    s._draw_bar(draw, bx1, top + 36, bx2 - bx1, 10, share, C.INFO)
                    text(INNER_R, top + 41, f"{share:.1%}", 16, C.INFO, 64, bold=True, anchor="rm")
            else:
                text(mode_x, top + 20, "暂无详细模式场次分布", 15, C.MUTED, 420)
            text(INNER_L, top + 74, "未获取完整赛季对局列表，暂缺常用地图、玩法分布与英雄登场图谱。", 14, C.MUTED, INNER_W)

    footer_text = f"生成时间 {dt.datetime.now().strftime('%Y-%m-%d %H:%M')}"
    draw.text((PAGE_R, footer_y), footer_text, font=s._load_font(13), fill=C.FAINT, anchor="ra")

    out = BytesIO()
    canvas = append_dashen_promo(canvas, compact=False)
    canvas.convert("RGB").save(out, "PNG")
    return out.getvalue(), "image/png"
