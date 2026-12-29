from __future__ import annotations

from ..stat_icons import draw_stat_icon
import html
import logging
from ..map_modes import draw_map_mode_icon, gameplay_mode

from ..subroles import draw_subrole_badge, get_subrole

from ..dashen_promo import append_dashen_promo

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import re
import time
from typing import Any, Dict, Sequence
from urllib.parse import urlparse

from .requests import match_stat_number as _match_stat_number

try:
    from overstats.src.modules.query_tool import get_cached_asset_path, load_query_tool
except ModuleNotFoundError:
    from src.modules.query_tool import get_cached_asset_path, load_query_tool

try:
    from overstats.src.modules.font_resolver import load_font, resolve_resource_dir
except ModuleNotFoundError:
    from src.modules.font_resolver import load_font, resolve_resource_dir

try:
    from overstats.src.modules.risk_status import draw_risk_status_badge, measure_risk_status_badge
except ModuleNotFoundError:
    from src.modules.risk_status import draw_risk_status_badge, measure_risk_status_badge

try:
    from overstats.src.constants.ranks import (
        get_rank_name,
        get_rank_score,
        is_unranked_placeholder,
        display_rank_label,
        get_rank_sub_tier,
        rank_name_cn,
        rank_info_to_icon_level,
        raw_rank_score_to_strength,
        strength_score_to_rank,
    )
except ModuleNotFoundError:
    from src.constants.ranks import (
        get_rank_name,
        get_rank_score,
        is_unranked_placeholder,
        display_rank_label,
        get_rank_sub_tier,
        rank_name_cn,
        rank_info_to_icon_level,
        raw_rank_score_to_strength,
        strength_score_to_rank,
    )


RESOURCE_DIR = resolve_resource_dir()
ASSET_MANIFEST_PATH = RESOURCE_DIR / "query_tool_assets" / "assets_manifest.json"
_ASSET_MANIFEST_CACHE: Dict[str, Any] | None = None
# Scoreboard rectangles use exclusive right and bottom edges, like Image.paste.
SCOREBOARD_WIDTH = 1822
SCOREBOARD_TEAM_TOP = 44
SCOREBOARD_TEAM_H = 415
SCOREBOARD_VS_H = 118
SCOREBOARD_MIN_HEIGHT = SCOREBOARD_TEAM_TOP + 2 * SCOREBOARD_TEAM_H + SCOREBOARD_VS_H
SCOREBOARD_LEFT_W = 1061
SCOREBOARD_PANEL_X = SCOREBOARD_LEFT_W + 64
SCOREBOARD_PANEL_PAD = 40
SCOREBOARD_MAP_H = 440
SCOREBOARD_ROLE_W = 38
SCOREBOARD_PORTRAIT_W = 80
SCOREBOARD_BADGE_X = SCOREBOARD_ROLE_W + SCOREBOARD_PORTRAIT_W + 13
SCOREBOARD_NAME_X = SCOREBOARD_BADGE_X + 16
SCOREBOARD_PERKS_X = 320
SCOREBOARD_STATS_X = SCOREBOARD_LEFT_W - 3 * 128 - 3 * 70
SCOREBOARD_DAMAGE_X = SCOREBOARD_STATS_X + 3 * 70
SCOREBOARD_COLUMNS = (
    ("kill", "E", SCOREBOARD_STATS_X + 35),
    ("assist", "A", SCOREBOARD_STATS_X + 105),
    ("death", "D", SCOREBOARD_STATS_X + 175),
    ("heroDamage", "DMG", SCOREBOARD_DAMAGE_X + 64),
    ("cure", "H", SCOREBOARD_DAMAGE_X + 192),
    ("resistDamage", "MIT", SCOREBOARD_DAMAGE_X + 320),
)
ENDORSE_TAG_FILL = (135, 206, 235, 255)
ENDORSE_TAG_TEXT = (16, 36, 52, 255)
ENDORSE_TAGS_INLINE = 2
ENDORSE_TAG_MAX_TEXT_W = 84
# Name, #tag and endorser line positions (fractions of the row) and the name font size,
# by how many endorser lines sit below the #tag.
ENDORSE_ROW_LAYOUTS = {
    0: (0.35, 0.70, [], 40),
    1: (0.26, 0.56, [0.83], 32),
    2: (0.18, 0.40, [0.63, 0.85], 26),
}
# Overwatch endorsement glyph (white, transparent) on its magenta badge.
ENDORSE_ICON_PATH = RESOURCE_DIR / "endorse_icon.png"
ENDORSE_ICON_FILL = (200, 31, 245, 255)
ROLE_ICON_FILENAMES = {
    "tank": "tank.png",
    "dps": "dps.png",
    "healer": "healer.png",
}


@dataclass(frozen=True)
class RenderedImage:
    content: bytes
    media_type: str = "image/png"


def _resampling_lanczos() -> Any:
    from PIL import Image

    resampling = getattr(Image, "Resampling", Image)
    return getattr(resampling, "LANCZOS")


def _resize_image(image: Any, size: tuple[int, int]) -> Any:
    return image.resize(size, _resampling_lanczos())


def render_match_list(
    matches: Sequence[Dict[str, Any]],
    *,
    title: str = "大神对局列表",
    full_id: str = "",
    footer_lines: Sequence[str] | None = None,
    hint_text: str | None = None,
    risk_status: Any = None,
    title_risk_statuses: Sequence[tuple[str, Any]] | None = None,
) -> RenderedImage:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ModuleNotFoundError as exc:
        raise RuntimeError("render.py requires Pillow to output images") from exc

    config = _load_ow_config()
    recent_matches = list(matches or [])[:20]
    row_h = 80
    default_hint_text = "回复此图并@机器人发送 1 / 1* / 1**，可查看单场详情 / 全员详细 / AI锐评"
    rendered_footer_lines = [str(line).strip() for line in (footer_lines or []) if str(line).strip()]
    effective_hint_text = default_hint_text if hint_text is None else str(hint_text or "").strip()
    if effective_hint_text:
        rendered_footer_lines.append(effective_hint_text)
    baselines = _match_list_baselines(recent_matches)
    if baselines:
        rendered_footer_lines.insert(0, f"黄色数字为全场最高。条形对比所列 {len(recent_matches)} 场，竖线为均值，绿色高于均值，红色为阵亡偏多")
    footer_h = max(58, 24 + 22 * max(len(rendered_footer_lines), 1))
    img_h = row_h * max(len(recent_matches), 1) + 70 + footer_h
    img = Image.new("RGBA", (900, img_h), (22, 23, 30, 255))
    draw = ImageDraw.Draw(img, "RGBA")

    font_title = _font(24)
    font = _font(18)
    font_sm = _font(16)

    title_text = title
    if full_id and title == "大神对局列表":
        title_text = f"{full_id} 近期对局列表"
    title_entries = list(title_risk_statuses or ())
    if not title_entries and full_id:
        title_entries = [(full_id, risk_status)]
    _draw_title_with_risk_statuses(
        draw,
        _fit_text(draw, title_text, font_title, 585),
        title_entries,
        x=20,
        y=15,
        font=font_title,
        fill=(0, 255, 200),
    )

    total_recent = len(recent_matches)
    wins_recent = sum(1 for match in recent_matches if match.get("matchRet") == 1)
    win_rate = (wins_recent / total_recent * 100) if total_recent else 0
    wr_color = (100, 255, 120) if win_rate >= 50 else (255, 100, 100)
    # Share the title's baseline so the small label and the large rate line up; numbers use the number face.
    wr_baseline = 15 + font_title.getmetrics()[0]
    wr_x = 640
    for part, part_font in (("所列 ", font), (str(total_recent), _font_num_display(18)), (" 场胜率:", font)):
        draw.text((wr_x, wr_baseline), part, fill=(220, 220, 220), font=part_font, anchor="ls")
        wr_x += _text_width(draw, part, part_font) + (2 if part_font is not font else 0)
    draw.text((wr_x + 10, wr_baseline), f"{win_rate:.1f}%", fill=wr_color, font=_font_num_display(24), anchor="ls")

    y = 60
    if not recent_matches:
        _rounded_rect(draw, [20, y, 880, y + 50], radius=8, fill=(35, 37, 45, 255))
        draw.text((40, y + 15), "未找到可用对局。", fill=(230, 235, 245), font=font)
    for index, match in enumerate(recent_matches, start=1):
        _draw_match_row(draw, img, config, match, index, y, font, font_sm, baselines)
        y += row_h

    footer_top = img_h - footer_h
    draw.line([(20, footer_top), (880, footer_top)], fill=(60, 67, 82, 255), width=1)
    for line_index, line_text in enumerate(rendered_footer_lines or [default_hint_text]):
        draw.text(
            (20, footer_top + 16 + line_index * 22),
            _fit_text(draw, line_text, font_sm, 860),
            fill=(190, 198, 210),
            font=font_sm,
        )

    output = BytesIO()
    img = append_dashen_promo(img)
    img.convert("RGB").save(output, format="PNG", optimize=True)
    return RenderedImage(content=output.getvalue())


def _draw_title_with_risk_statuses(
    draw: Any,
    title: str,
    entries: Sequence[tuple[str, Any]],
    *,
    x: int,
    y: int,
    font: Any,
    fill: Any,
) -> None:
    active_entries = [
        (str(player_id or ""), risk_status)
        for player_id, risk_status in (entries or ())
        if str(player_id or "") and risk_status is not None
    ]
    if not active_entries:
        draw.text((x, y), str(title or ""), fill=fill, font=font)
        return

    cursor_x = int(x)
    source = str(title or "")
    source_offset = 0
    badge_font = _font_chinese(11)
    for player_id, risk_status in active_entries:
        match_at = source.find(player_id, source_offset)
        if match_at < 0:
            continue
        leading = source[source_offset:match_at]
        if leading:
            draw.text((cursor_x, y), leading, fill=fill, font=font)
            cursor_x += _text_width(draw, leading, font)

        draw.text((cursor_x, y), player_id, fill=fill, font=font)
        cursor_x += _text_width(draw, player_id, font)
        badge_width, _ = draw_risk_status_badge(
            draw,
            cursor_x + 6,
            y + 1,
            risk_status,
            font=badge_font,
            compact=True,
            padding_x=6,
            padding_y=3,
            max_width=126,
        )
        cursor_x += badge_width + (12 if badge_width else 0)
        source_offset = match_at + len(player_id)

    trailing = source[source_offset:]
    if trailing:
        draw.text((cursor_x, y), trailing, fill=fill, font=font)


def _player_ranks(player, participants):
    ranks = []
    for key, label in (("kill", "消灭"), ("assist", "助攻"), ("death", "阵亡 ↓"),
                       ("heroDamage", "伤害"), ("cure", "治疗"), ("resistDamage", "抵挡"),
                       ("finalHit", "最后一击"), ("soloKills", "单独消灭"),
                       ("damageTaken", "承受伤害"), ("healingTaken", "受到治疗"),
                       ("targetCompetingTime", "目标争夺"), ("endWorth", "资金")):
        values = []
        current = None
        for peer in participants:
            raw = peer.get(key)
            if key == "finalHit" and raw in (None, ""):
                raw = peer.get("finalBlows")
            try:
                value = int(float(raw))
            except (ValueError, TypeError, OverflowError):
                continue
            values.append(value)
            if peer is player:
                current = value
        if current is None or len(values) < 2:
            continue
        rank = 1 + sum((v < current if key == "death" else v > current) for v in values)
        ranks.append({"key": key, "raw": current, "label": label, "rank": rank, "count": len(values),
                      "tied": values.count(current) > 1,
                      "value": _format_duration(current) if key == "targetCompetingTime" else _fmt_num(current)})
    return ranks


def _player_region(regions, box, player, config, side, seconds, participants):
    hero = _resolve_player_hero(config, player)
    name = str(player.get("name") or player.get("battletag") or "匿名玩家").split("#")[0]
    fields = {"英雄": hero.get("name") or "—", "职责": _role_label(player, hero) or "—"}
    for key, label in (("finalHit", "最后一击"), ("soloKills", "单独消灭"), ("damageTaken", "承受伤害"),
                       ("healingTaken", "受到治疗"), ("endWorth", "资金")):
        value = player.get(key)
        if key == "finalHit" and value is None:
            value = player.get("finalBlows")
        if value is not None:
            fields[label] = _fmt_num(value)
    if player.get("targetCompetingTime") is not None:
        fields["目标争夺"] = _format_duration(player["targetCompetingTime"])
    duration = _safe_int(seconds)
    if duration > 0:
        for key, label in (("heroDamage", "伤害"), ("cure", "治疗"), ("resistDamage", "抵挡")):
            value = _safe_int(player.get(key))
            if value > 0:
                fields["每10分钟" + label] = f"{value * 600 / duration:,.0f}"
    regions.append({"box": box, "title": f"{side} · {name}", "fields": fields,
                    "playerName": name, "team": side.split(" · ")[-1], "round": side.rpartition(" · ")[0],
                    "ranks": _player_ranks(player, participants)})


def render_match_detail(
    detail_payload: Dict[str, Any],
    *,
    title: str = "Dashen Match Detail",
    source_match: Dict[str, Any] | None = None,
    query_full_id: str = "",
    query_bnet_id: str = "",
    query_customer_token: str = "",
    regions: list | None = None,
) -> RenderedImage:
    try:
        from PIL import Image, ImageDraw
    except ModuleNotFoundError as exc:
        raise RuntimeError("render.py requires Pillow to output images") from exc

    data = _extract_match_detail_data(detail_payload)
    source_match = source_match or {}
    config = _load_ow_config()
    if data.get("totalCount") or data.get("roundCountList"):
        return _render_fight_match_detail(
            data,
            config,
            regions=regions, title=title,
            source_match=source_match,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=query_customer_token,
        )

    return _render_scoreboard_match_detail(
        data,
        config,
        regions=regions, title=title,
        source_match=source_match,
        query_full_id=query_full_id,
        query_bnet_id=query_bnet_id,
        query_customer_token=query_customer_token,
    )


def _render_scoreboard_match_detail(
    data: Dict[str, Any],
    config: Dict[str, Any],
    *,
    title: str,
    source_match: Dict[str, Any],
    query_full_id: str = "",
    query_bnet_id: str = "",
    query_customer_token: str = "",
    regions: list | None = None,
) -> RenderedImage:
    from PIL import ImageDraw

    teammate_list = list(data.get("teammateList") or [])
    enemy_list = list(data.get("enemyList") or [])
    teammates = _sort_players(teammate_list, config)
    enemies = _sort_players(enemy_list, config)
    pitch = SCOREBOARD_TEAM_H / (5 if max(len(teammates), len(enemies)) <= 5 else 6)
    team_edges = _scoreboard_row_edges(SCOREBOARD_TEAM_TOP, len(teammates), pitch)
    enemy_edges = _scoreboard_row_edges(team_edges[-1] + SCOREBOARD_VS_H, len(enemies), pitch)
    img = _scoreboard_background(team_edges, enemy_edges)

    draw = ImageDraw.Draw(img, "RGBA")
    font_en_large = _font_en_oblique(80)
    font_cn = _font_chinese(40)
    font_meta = _font_meta(25)

    map_guid = data.get("mapGuid") or source_match.get("mapGuid")
    map_info = _find_map(config, map_guid)
    map_name = map_info.get("name") or str(map_guid or "未知地图")
    panel_w = img.width - SCOREBOARD_PANEL_X
    content_x = SCOREBOARD_PANEL_X + SCOREBOARD_PANEL_PAD
    _paste_map_image(img, map_info, (SCOREBOARD_PANEL_X, 0), (panel_w, SCOREBOARD_MAP_H))
    _shade_map_title(img, SCOREBOARD_PANEL_X, 110)

    match_ret = data.get("matchRet", source_match.get("matchRet"))
    result_en = "VICTORY" if match_ret == 1 else "TIE" if match_ret == 0 else "DEFEAT"
    result_color = (100, 255, 120) if match_ret == 1 else (255, 255, 150) if match_ret == 0 else (255, 100, 100)
    draw.text((content_x, 465), result_en, font=font_en_large, fill=result_color)
    map_mode = str(map_info.get("mode") or gameplay_mode(map_guid) or "未知模式")
    draw_map_mode_icon(img, map_mode, 1140, 24, 32)
    draw.text((1180, 20), _fit_text(draw, map_name, font_cn, 580), font=font_cn, fill="white")

    team_score = data.get("teamScore", source_match.get("teamScore", "-"))
    opponent_score = data.get("opponentScore", source_match.get("opponentScore", "-"))
    game_time_sec = data.get("gameTimeSec")
    start_time = data.get("startTime")
    if start_time:
        try:
            date_text = time.strftime("%m/%d/%y - %H:%M", time.localtime(int(start_time) + int(game_time_sec or 0)))
        except Exception:
            date_text = _format_begin_ts(source_match.get("beginTs"))
    else:
        date_text = _format_begin_ts(source_match.get("beginTs"))
    font_mode_value = _font_chinese(25) if re.search(r"[一-鿿]", map_mode) else font_meta
    font_num_display = _font_num_display(25)

    _draw_labeled_value(draw, content_x, 570, "· FINAL SCORE: ", f"{team_score} VS {opponent_score}", font_meta, font_num_display, fill="white")
    _draw_labeled_value(draw, content_x, 610, "· DATE: ", date_text, font_meta, font_num_display, fill="white")
    _draw_labeled_value(draw, content_x, 650, "· GAME MODE: ", map_mode, font_meta, font_mode_value, fill="white")
    _draw_labeled_value(draw, content_x, 690, "· GAME LENGTH: ", _format_duration(game_time_sec), font_meta, font_num_display, fill="white")
    _draw_ban_heroes(img, draw, data, config)
    if regions is not None:
        mode_label, _ = _mode_label({**source_match, **data})
        regions.append({"box": [SCOREBOARD_PANEL_X, 0, panel_w, SCOREBOARD_MAP_H], "title": map_name, "mapId": str(map_guid or ""),
                        "fields": {"玩法": map_mode, "模式": mode_label,
                                   "比分": f"{team_score} : {opponent_score}", "时长": _format_duration(game_time_sec)}})
        totals = {}
        for key, label in (("heroDamage", "伤害"), ("cure", "治疗"), ("resistDamage", "抵挡")):
            values = [sum(_safe_int(p.get(key)) for p in team) for team in (teammate_list, enemy_list)]
            totals[label] = f"{values[0]:,} / {values[1]:,}"
        regions.append({"box": [SCOREBOARD_PANEL_X, SCOREBOARD_MAP_H, panel_w, 290], "title": "我方 / 对方", "fields": totals})

    lobby_names = {
        str(player.get("bnetId")): _split_battletag(player)[0]
        for player in teammate_list + enemy_list
        if player.get("bnetId")
    }
    teammate_parties = _process_friend_list(teammate_list)
    enemy_parties = _process_friend_list(enemy_list)
    if regions is not None:
        for team, edges, side in ((teammates, team_edges, "我方"), (enemies, enemy_edges, "对方")):
            for player, top, bottom in zip(team, edges, edges[1:]):
                _player_region(regions, [0, top, SCOREBOARD_LEFT_W, bottom - top],
                               player, config, side, game_time_sec, teammates + enemies)
    perk_lookup = _perk_lookup(config)
    _draw_scoreboard_players(
        draw,
        img,
        teammates,
        config,
        team_edges,
        False,
        perk_lookup=perk_lookup,
        party_list=teammate_parties,
        lobby_names=lobby_names,
        regions=regions,
        query_full_id=query_full_id,
        query_bnet_id=query_bnet_id,
        query_customer_token=query_customer_token,
    )
    _draw_scoreboard_players(
        draw,
        img,
        enemies,
        config,
        enemy_edges,
        True,
        perk_lookup=perk_lookup,
        party_list=enemy_parties,
        lobby_names=lobby_names,
        regions=regions,
        query_full_id=query_full_id,
        query_bnet_id=query_bnet_id,
        query_customer_token=query_customer_token,
    )

    output = BytesIO()
    img = append_dashen_promo(img)
    img.convert("RGB").save(output, format="PNG", optimize=True)
    return RenderedImage(content=output.getvalue())


def _scoreboard_row_edges(top: int, count: int, pitch: float) -> list[int]:
    """Round each boundary once for the background, player artwork and web hit areas."""
    return [top + round(i * pitch) for i in range(max(1, count) + 1)]


def _scoreboard_background(team_edges: Sequence[int], enemy_edges: Sequence[int]) -> Any:
    """Draw clean bands at their final sizes, without stretching slices of a screenshot."""
    from PIL import Image, ImageDraw

    height = max(SCOREBOARD_MIN_HEIGHT, enemy_edges[-1])
    img = Image.new("RGBA", (SCOREBOARD_WIDTH, height), "#1d253a")
    left_w = SCOREBOARD_LEFT_W
    img.paste("#171f2e", (0, 0, SCOREBOARD_PANEL_X, height))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, left_w - 1, SCOREBOARD_TEAM_TOP - 1), radius=7, fill="#d7dce2")
    img.paste("#d7dce2", (0, SCOREBOARD_TEAM_TOP // 2, left_w, SCOREBOARD_TEAM_TOP))
    header_font = _font_num_display(21)
    for _, label, x in SCOREBOARD_COLUMNS:
        color = "#111625" if x < SCOREBOARD_DAMAGE_X else "#4c5360"
        draw.text((x, SCOREBOARD_TEAM_TOP // 2 - 1), label, font=header_font, fill=color, anchor="mm")

    for edges, rail, base, stats in (
        (team_edges, "#09c6cb", "#087f83", "#066b70"),
        (enemy_edges, "#ded126", "#807d20", "#696718"),
    ):
        top, bottom = edges[0], edges[-1]
        img.paste(base, (0, top, left_w, bottom))
        img.paste(rail, (0, top, SCOREBOARD_ROLE_W, bottom))
        img.paste(stats, (SCOREBOARD_STATS_X, top, SCOREBOARD_DAMAGE_X, bottom))
        for y in edges[1:-1]:
            img.paste("#171f2e", (0, y - 1, left_w, y + 1))

    cx = left_w // 2
    cy = (team_edges[-1] + enemy_edges[0]) // 2
    for x1, x2 in ((150, cx - 56), (left_w - cx + 56, left_w - 150)):
        img.paste("#606b7c", (x1, cy - 1, x2, cy + 1))
    # Center the visible ink, including the oblique font's right overhang.
    font = _font_en_oblique(94)
    left, top, right, bottom = font.getmask("VS").getbbox() or font.getbbox("VS")
    dx, dy = font.getbbox("VS")[:2]
    draw.text((cx - dx - (left + right) // 2, cy - dy - (top + bottom) // 2), "VS", font=font, fill="#d7dce2")
    return img


_ENDORSE_ICON_CACHE: Dict[int, Any] = {}


def _load_endorse_icon(height: int) -> Any:
    if height not in _ENDORSE_ICON_CACHE:
        icon = None
        try:
            from PIL import Image

            source = Image.open(ENDORSE_ICON_PATH).convert("RGBA")
            icon = _resize_image(source, (max(1, round(source.width * height / source.height)), height)).convert("RGBA")
        except Exception:
            icon = None
        _ENDORSE_ICON_CACHE[height] = icon
    return _ENDORSE_ICON_CACHE[height]


def _player_left_match(player: Dict[str, Any]) -> bool:
    """A 0/0/0 line means the player quit (or never loaded in)."""
    return all(_safe_int(player.get(key)) == 0 for key in ("kill", "assist", "death"))


def _endorser_names(player: Dict[str, Any], lobby_names: Dict[str, str]) -> list[str]:
    """Names of the lobby players who endorsed this player, in payload order."""
    endorsers = player.get("endorserBnetIds")
    if not isinstance(endorsers, list):
        return []
    own_id = str(player.get("bnetId") or "")
    ids = dict.fromkeys(str(item) for item in endorsers if item is not None)
    return [lobby_names[item] for item in ids if item in lobby_names and item != own_id]


def _shade_map_title(img: Any, left: int, height: int) -> None:
    """Darken the top of the map art so the white map name stays readable on bright maps."""
    from PIL import Image

    width = img.width - left
    if width <= 0 or height <= 0:
        return
    strip = Image.new("L", (1, height))
    strip.putdata([int(165 * (1 - index / max(1, height - 1)) ** 1.6) for index in range(height)])
    shade = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    shade.putalpha(strip.resize((width, height)))
    img.alpha_composite(shade, (left, 0))


def _extract_match_detail_data(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {}

    roots: list[Dict[str, Any]] = []
    data = payload.get("data")
    if isinstance(data, dict):
        roots.append(data)
    roots.append(payload)

    best = roots[0] if roots else {}
    best_score = _detail_dict_score(best)
    for root in roots:
        for candidate in _walk_detail_dicts(root):
            score = _detail_dict_score(candidate)
            if score > best_score:
                best = candidate
                best_score = score

    merged = {}
    for root in roots:
        if isinstance(root, dict):
            merged.update(root)
    if isinstance(best, dict):
        merged.update(best)

    teammate_list = _find_nested_value(merged, "teammateList", "teammate_list")
    enemy_list = _find_nested_value(merged, "enemyList", "enemy_list")
    round_count_list = _find_nested_value(merged, "roundCountList", "round_count_list")
    total_count = _find_nested_value(merged, "totalCount", "total_count")
    name_map = _find_nested_value(merged, "nameMap", "name_map")

    if isinstance(teammate_list, list):
        merged["teammateList"] = teammate_list
    if isinstance(enemy_list, list):
        merged["enemyList"] = enemy_list
    if isinstance(round_count_list, list):
        merged["roundCountList"] = round_count_list
    if isinstance(total_count, dict):
        merged["totalCount"] = total_count
    if isinstance(name_map, dict):
        merged["nameMap"] = name_map

    return merged


def _normalize_numeric_id(value: Any) -> int | None:
    try:
        text = str(value or "").strip()
        if not text:
            return None
        return int(text)
    except (TypeError, ValueError):
        return None


def _process_friend_list(player_list: Sequence[Dict[str, Any]]) -> list[list[int] | int]:
    friend_groups: list[set[int]] = []
    processed_ids: set[int] = set()
    for player in player_list:
        if not isinstance(player, dict):
            continue
        bnet_id = _normalize_numeric_id(player.get("bnetId"))
        if bnet_id is None or bnet_id in processed_ids:
            continue
        current_group = {
            friend_id
            for friend_id in (
                _normalize_numeric_id(friend)
                for friend in (player.get("friendBnetIds") or [])
            )
            if friend_id is not None
        }
        current_group.add(bnet_id)
        merged = False
        for group in friend_groups:
            if not group.isdisjoint(current_group):
                group.update(current_group)
                merged = True
                break
        if not merged:
            friend_groups.append(set(current_group))
        processed_ids.update(current_group)
    all_partied_ids = set().union(*friend_groups) if friend_groups else set()
    single_players = [
        player_id
        for player_id in (_normalize_numeric_id(player.get("bnetId")) for player in player_list if isinstance(player, dict))
        if player_id is not None and player_id not in all_partied_ids
    ]
    return [sorted(group) for group in friend_groups] + single_players


def _player_battletag(player: Dict[str, Any]) -> str:
    name = str(player.get("name") or player.get("battletag") or "").strip()
    return name.split("#", 1)[0]


def _is_query_player(
    player: Dict[str, Any],
    *,
    query_full_id: str,
    query_bnet_id: str,
    query_customer_token: str = "",
) -> bool:
    player_customer_token = str(player.get("customerToken") or player.get("customer_token") or "").strip()
    if query_customer_token and player_customer_token and player_customer_token == str(query_customer_token).strip():
        return True
    player_bnet_id = str(player.get("bnetId") or "").strip()
    if query_bnet_id and player_bnet_id and player_bnet_id == str(query_bnet_id).strip():
        return True
    query_name = str(query_full_id or "").strip()
    if not query_name:
        return False
    player_name = str(player.get("name") or player.get("battletag") or "").strip()
    if player_name and player_name.lower() == query_name.lower():
        return True
    query_tag = query_name.split("#", 1)[0].strip().lower()
    return bool(query_tag and _player_battletag(player).strip().lower() == query_tag)


def _resolve_query_party_index(
    players: Sequence[Dict[str, Any]],
    party_list: Sequence[Sequence[int] | int],
    *,
    query_full_id: str,
    query_bnet_id: str,
    query_customer_token: str = "",
) -> int:
    for player in players:
        if not isinstance(player, dict) or not _is_query_player(
            player,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=query_customer_token,
        ):
            continue
        return _party_index_for_player(player, party_list)
    return -1


def _party_index_for_player(player: Dict[str, Any], party_list: Sequence[Sequence[int] | int]) -> int:
    player_bnet_id = _normalize_numeric_id(player.get("bnetId"))
    if player_bnet_id is None:
        return -1
    for index, party in enumerate(party_list):
        if isinstance(party, Sequence) and not isinstance(party, (str, bytes)):
            normalized_party = {
                member_id
                for member_id in (_normalize_numeric_id(member) for member in party)
                if member_id is not None
            }
            if player_bnet_id in normalized_party:
                return index
            continue
        if _normalize_numeric_id(party) == player_bnet_id:
            return index
    return -1


def _party_color(party_index: int, *, is_enemy: bool) -> tuple[int, int, int, int]:
    team_colors = [
        (173, 255, 47, 255),
        (0, 255, 255, 255),
        (255, 215, 0, 255),
        (50, 205, 50, 255),
        (0, 191, 255, 255),
        (255, 165, 0, 255),
        (0, 255, 127, 255),
        (30, 144, 255, 255),
        (255, 255, 0, 255),
        (64, 224, 208, 255),
    ] if not is_enemy else [
        (255, 182, 193, 255),
        (255, 99, 71, 255),
        (221, 160, 221, 255),
        (220, 20, 60, 255),
        (153, 50, 204, 255),
        (255, 105, 180, 255),
        (255, 69, 0, 255),
        (255, 0, 255, 255),
        (238, 130, 238, 255),
        (250, 128, 114, 255),
    ]
    if party_index < 0:
        return team_colors[0 if not is_enemy else 1]
    return team_colors[party_index % len(team_colors)]


def _scoreboard_name_colors(*, is_me: bool, is_my_teammate: bool) -> tuple[str, str]:
    if is_me:
        return "#FFD700", "#DAA520"
    if is_my_teammate:
        return "#FFE4B5", "#DEB887"
    return "white", "white"


def _render_fight_match_detail(
    data: Dict[str, Any],
    config: Dict[str, Any],
    *,
    title: str,
    source_match: Dict[str, Any],
    query_full_id: str = "",
    query_bnet_id: str = "",
    query_customer_token: str = "",
    regions: list | None = None,
) -> RenderedImage:
    from PIL import Image, ImageDraw

    total_count = data.get("totalCount") or {}
    rounds = list(data.get("roundCountList") or [])
    if not rounds:
        rounds = [total_count] if total_count else []

    row_h = 58
    left_w = 230
    top_h = 96
    round_header_h = 38
    team_separator_h = 26
    round_gap = 16
    round_h = round_header_h + 10 * row_h + team_separator_h + 12
    image_w = 1900
    image_h = top_h + max(len(rounds), 1) * (round_h + round_gap) + 24
    img = Image.new("RGBA", (image_w, image_h), (22, 24, 32, 255))
    draw = ImageDraw.Draw(img)
    font_title = _font_en(46)
    font_en = _font_meta(22)
    font_sm = _font_chinese(17)
    font_tiny = _font_chinese(12)

    map_guid = total_count.get("mapGuid") or source_match.get("mapGuid")
    map_name = (_find_map(config, map_guid) or {}).get("name") or str(map_guid or "未知地图")
    score_text = f"{total_count.get('teamScore', source_match.get('teamScore', 0))} : {total_count.get('opponentScore', source_match.get('opponentScore', 0))}"
    draw.rectangle((0, 0, image_w, top_h), fill=(28, 31, 42, 255))
    draw.text((32, 20), "STADIUM MATCH", font=font_title, fill=(255, 190, 60, 255))
    draw_map_mode_icon(img, map_guid, 520, 25, 24)
    draw.text((552, 25), _fit_text(draw, map_name, font_sm, 388), font=font_sm, fill=(245, 247, 250, 255))
    draw.text((520, 58), f"FINAL {score_text}", font=font_en, fill=(178, 184, 198, 255))

    y = top_h
    for idx, round_data in enumerate(rounds or [{}], 1):
        round_map = (_find_map(config, round_data.get("mapGuid") or map_guid) or {}).get("name") or map_name
        draw.rectangle((24, y, left_w - 14, y + round_h - 4), fill=(32, 38, 53, 255), outline=(255, 190, 60, 120), width=2)
        draw_map_mode_icon(img, round_data.get("mapGuid") or map_guid, 44, y + 24, 22)
        draw.text((72, y + 24), _fit_text(draw, round_map, font_sm, 132), font=font_sm, fill=(245, 247, 250, 255))
        draw.text((44, y + 56), f"第 {idx} 回合", font=font_sm, fill=(255, 190, 60, 255))
        draw.text((44, y + 92), f"{round_data.get('teamScore', 0)} : {round_data.get('opponentScore', 0)}", font=font_title, fill=(245, 247, 250, 255))
        draw.text((44, y + 150), _format_duration(round_data.get("gameTimeSec")), font=font_en, fill=(178, 184, 198, 255))

        draw.rectangle((left_w, y, image_w - 24, y + round_header_h), fill=(40, 44, 58, 255))
        for label, x in [
            ("RANK", 246),
            ("英雄", 338),
            ("玩家", 386),
            ("KAD", 568),
            ("伤害", 660),
            ("治疗", 762),
            ("承伤", 864),
            ("资金", 966),
            ("异能", 1072),
            ("装备", 1266),
        ]:
            label_font = font_en if str(label).isascii() else font_sm
            if label in {"KAD", "伤害", "治疗", "承伤", "资金"}:
                draw_stat_icon(draw, x - 19, y + round_header_h // 2, 15, label)
            draw.text((x, y + round_header_h // 2), label, font=label_font, fill=(178, 184, 198, 255), anchor="lm")

        allies = list(round_data.get("teammateList") or [])
        enemies = list(round_data.get("enemyList") or [])
        row_y = y + round_header_h
        for player_index, player in enumerate(allies + enemies):
            if player_index == len(allies):
                sep_y = row_y + 2
                draw.rectangle((left_w, sep_y, image_w - 24, sep_y + team_separator_h - 4), fill=(18, 20, 27, 255))
                draw.text((left_w + 28, sep_y + (team_separator_h - 4) // 2), "ALLY  VS  ENEMY", font=font_en, fill=(245, 247, 250, 255), anchor="lm")
                row_y += team_separator_h
            team_color = (76, 211, 128, 255) if player_index < len(allies) else (225, 92, 96, 255)
            if regions is not None:
                side = "我方" if player_index < len(allies) else "对方"
                _player_region(regions, [left_w, row_y, image_w - left_w - 24, row_h],
                               player, config, f"第 {idx} 回合 · {side}", round_data.get("gameTimeSec"), allies + enemies)
            _draw_fight_player_row(
                draw,
                img,
                config,
                data,
                player,
                row_y,
                team_color,
                font_sm,
                font_tiny,
                query_full_id=query_full_id,
                query_bnet_id=query_bnet_id,
                query_customer_token=query_customer_token,
            )
            row_y += row_h
        y += round_h + round_gap

    output = BytesIO()
    img = append_dashen_promo(img)
    img.convert("RGB").save(output, format="PNG", optimize=True)
    return RenderedImage(content=output.getvalue())


MATCH_LIST_STAT_KEYS = ("kill", "death", "assist", "heroDamage", "cure", "resistDamage")
MATCH_LIST_MIN_SAMPLES = 3
LIST_BAR_NEUTRAL = (104, 120, 146, 255)
LIST_BAR_GOOD = (96, 216, 135, 255)
LIST_BAR_BAD = (236, 108, 98, 255)
LIST_BEST = (255, 215, 0)
# Flags in the match data: the player had the most of this stat in that game.
MATCH_LIST_MAX_FLAGS = {"kill": "killMax", "heroDamage": "heroDamageMax", "cure": "cureMax", "resistDamage": "resistDamageMax"}


def _match_list_baselines(matches: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Average and best of each stat over the listed matches, for the per-row comparison bars."""
    baselines = {}
    for key in MATCH_LIST_STAT_KEYS:
        values = [number for number in (_match_stat_number(match, key) for match in matches) if number is not None]
        if len(values) >= MATCH_LIST_MIN_SAMPLES and max(values) > 0:
            baselines[key] = {"avg": sum(values) / len(values), "max": max(values)}
    return baselines


def _match_stat_text(match: Dict[str, Any], key: str) -> str:
    value = match.get(key)
    if value is None or value == "":
        return "—"
    try:
        return f"{int(float(value)):,}"
    except (TypeError, ValueError, OverflowError):
        return "—"


def _draw_match_row(
    draw: Any,
    img: Any,
    config: Dict[str, Any],
    match: Dict[str, Any],
    index: int,
    y: int,
    font: Any,
    font_sm: Any,
    baselines: Dict[str, Dict[str, float]] | None = None,
) -> None:
    _rounded_rect(draw, [20, y + 3, 880, y + 75], radius=9, fill=(12, 17, 25, 255))
    _rounded_rect(draw, [20, y, 880, y + 72], radius=9, fill=(34, 43, 57, 255))
    map_info = _find_map(config, match.get("mapGuid") or match.get("mapId"))
    _draw_map_background(img, map_info, y)
    result_text, result_color = _result_label(match.get("matchRet"))
    draw.rounded_rectangle([20, y + 9, 24, y + 63], radius=2, fill=result_color)
    map_info = _find_map(config, match.get("mapGuid") or match.get("mapId"))
    hero_info = _resolve_player_hero(config, match)
    _rounded_rect(draw, [36, y + 12, 84, y + 60], radius=8, fill=(19, 28, 40, 255))
    if hero_info:
        _draw_hero_icon(img, hero_info, 36, y + 12, 48)
        _draw_player_role_icon(img, hero_info, match, 96, y + 41, 18)
    else:
        draw.text((51, y + 23), "?", font=font, fill=(137, 153, 173))
    map_name = map_info.get("name") or "未知地图"
    # The index takes the number face; the map name stays in the CJK face on the same baseline.
    title_baseline = y + 9 + font.getmetrics()[0]
    index_text = f"{index}."
    index_font = _font_num_display(18)
    draw.text((96, title_baseline), index_text, font=index_font, fill=(245, 248, 253), anchor="ls")
    name_x = 96 + _text_width(draw, index_text, index_font) + 8
    title_text = _fit_text(draw, map_name, font, 205 - (name_x - 96))
    draw.text((name_x, title_baseline), title_text, font=font, fill=(245, 248, 253), anchor="ls")
    title_box = draw.textbbox((name_x, title_baseline), title_text, font=font, anchor="ls")
    draw_map_mode_icon(img, map_info, title_box[2] + 8, (title_box[1] + title_box[3]) // 2 - 11, 22)
    draw.text((120, y + 40), _fit_text(draw, hero_info.get("name") or "未记录", _font(14), 72), font=_font(14), fill=(166, 191, 217))
    mode, mode_color = _mode_label(match)
    # Mode, date and result are the row's key facts, so they are drawn larger than the details.
    mode_font = _font(16)
    draw.text((198, y + 49), _fit_text(draw, mode, mode_font, 76), font=mode_font, fill=mode_color, anchor="lm")
    extra_heroes = []
    seen_heroes = {hero_info.get("name")}
    for raw_hero in match.get("heroList") or []:
        info = _resolve_player_hero(config, raw_hero) if isinstance(raw_hero, dict) else _find_hero(config, raw_hero)
        if info and info.get("name") not in seen_heroes:
            seen_heroes.add(info.get("name"))
            extra_heroes.append(info)
    for offset, info in enumerate(extra_heroes[:2]):
        _draw_hero_icon(img, info, 277 + offset * 23, y + 39, 20)
    if len(extra_heroes) > 2:
        draw.text((323, y + 41), f"+{len(extra_heroes)-2}", font=_font(10), fill=(166, 191, 217))
    stats = [
        (342, 146, (("K", "kill"), ("D", "death"), ("A", "assist"))),
        (496, 220, (("伤害", "heroDamage"), ("治疗", "cure"), ("抵挡", "resistDamage"))),
    ]
    baselines = baselines or {}
    label_font = _font(12)
    for x, width, columns in stats:
        _rounded_rect(draw, [x, y + 8, x + width, y + 63], radius=6, fill=(22, 31, 44, 255))
        col_w = width / len(columns)
        for col, (label, key) in enumerate(columns):
            center = x + col_w * (col + 0.5)
            if col:
                draw.line((x + col_w * col, y + 17, x + col_w * col, y + 54), fill=(44, 56, 74, 255), width=1)
            draw_stat_icon(draw, center - draw.textlength(label, font=label_font)/2 - 8, y + 19, 12, label)
            draw.text((center + 8, y + 19), label, font=label_font, fill=(154, 170, 191), anchor="mm")
            # One value per column, so the same stat lines up down the whole list.
            text = _match_stat_text(match, key)
            value_font = _fit_font(draw, text, _font_num_display, 17, 11, int(col_w) - 8)
            number = _match_stat_number(match, key)
            baseline = baselines.get(key)
            flag = MATCH_LIST_MAX_FLAGS.get(key)
            is_match_max = bool(flag and match.get(flag) is True and number is not None)
            draw.text((center, y + 38), text, font=value_font, fill=LIST_BEST if is_match_max else (231, 236, 247), anchor="mm")
            if not baseline or number is None:
                continue
            # Thin bar scaled to the best of the listed matches, with a tick at their average.
            bar_w = col_w - 16
            left = center - bar_w / 2
            above = number > baseline["avg"]
            color = (LIST_BAR_BAD if above else LIST_BAR_NEUTRAL) if key == "death" else (LIST_BAR_GOOD if above else LIST_BAR_NEUTRAL)
            draw.rounded_rectangle((left, y + 51, left + bar_w, y + 54), radius=1, fill=(40, 50, 66, 255))
            fill_w = bar_w * min(1.0, number / baseline["max"])
            if fill_w >= 2:
                draw.rounded_rectangle((left, y + 51, left + fill_w, y + 54), radius=1, fill=color)
            tick_x = left + bar_w * baseline["avg"] / baseline["max"]
            draw.line((tick_x, y + 49, tick_x, y + 56), fill=(226, 232, 242, 220), width=1)
    draw.text((728, y + 20), _format_begin_ts(match.get("beginTs")), font=_font_num_display(16), fill=(196, 206, 222), anchor="lm")
    rank_info = match.get("rankInfo") or match.get("rank_info")
    _draw_rank_badge(draw, img, rank_info, 730, y + 36, 76, 26,
                     mode="fight" if "fight" in str(match.get("gameMode") or "").lower() else "normal")
    draw.text((848, y + 49), result_text, font=_font(21), fill=result_color, anchor="mm")


def _draw_detail_map_background(img: Any, map_info: Dict[str, Any], width: int, height: int) -> None:
    icon_url = map_info.get("icon")
    if not icon_url:
        return
    local_path = get_cached_asset_path(str(icon_url), "maps")
    if not local_path or not local_path.exists():
        return
    try:
        from PIL import Image

        icon = Image.open(local_path).convert("RGBA")
        bg = _crop_center_to_size(icon, (width, height))
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 125))
        img.paste(bg, (0, 0))
        img.alpha_composite(overlay, (0, 0))
    except Exception:
        return


def _draw_detail_team(
    draw: Any,
    img: Any,
    config: Dict[str, Any],
    label: str,
    players: Sequence[Dict[str, Any]],
    y: int,
    accent: tuple[int, int, int],
    font: Any,
    font_md: Any,
    font_sm: Any,
) -> None:
    draw.text((34, y), label, fill=accent, font=font)
    header_y = y + 42
    draw.rectangle((34, header_y, 1146, header_y + 34), fill=(35, 38, 50, 255))
    headers = [
        ("英雄", 82),
        ("玩家", 166),
        ("K / A / D", 434),
        ("伤害", 560),
        ("治疗", 682),
        ("承伤", 804),
        ("段位", 930),
    ]
    for text, x in headers:
        header_font = _font_meta(max(15, int(getattr(font_sm, "size", 16)))) if str(text).isascii() else font_sm
        if text in {"K / A / D", "伤害", "治疗", "承伤"}:
            draw_stat_icon(draw, x - 21, header_y + 17, 16, text)
        draw.text((x, header_y + 8), text, fill=(178, 184, 198), font=header_font)

    row_y = header_y + 34
    if not players:
        draw.rectangle((34, row_y, 1146, row_y + 54), fill=(28, 31, 42, 255))
        draw.text((58, row_y + 16), "没有玩家数据", fill=(178, 184, 198), font=font_sm)
        return

    for player in players:
        _draw_detail_player_row(draw, img, config, player, row_y, accent, font_md, font_sm)
        row_y += 62


def _draw_detail_player_row(
    draw: Any,
    img: Any,
    config: Dict[str, Any],
    player: Dict[str, Any],
    y: int,
    accent: tuple[int, int, int],
    font: Any,
    font_sm: Any,
) -> None:
    name = _player_name(player)
    base_size = max(18, int(getattr(font, "size", 20)))
    name_is_ascii = bool(re.match(r"^[a-zA-Z0-9_\\-]+$", name))
    font_name = _fit_font(
        draw,
        name.upper() if name_is_ascii else name,
        _font_en_oblique if name_is_ascii else _font_chinese,
        base_size,
        max(12, int(base_size * 0.6)),
        230,
    )
    font_stat = _font_num_small(max(14, int(getattr(font_sm, "size", 16))))
    draw.rectangle((34, y, 1146, y + 56), fill=(28, 31, 42, 255))
    draw.rectangle((34, y, 40, y + 56), fill=accent)

    hero_info = _resolve_player_hero(config, player)
    _draw_player_role_icon(img, hero_info, player, 48, y + 12, 30)
    _draw_hero_icon(img, hero_info, 82, y + 8, 40)
    hero_name = hero_info.get("name") or _short_id(player.get("heroGuid"))
    draw.text((132, y + 8), _fit_text(draw, hero_name, font_sm, 120), fill=(245, 247, 250), font=font_sm)
    draw.text(
        (166, y + 8),
        _fit_text(draw, name.upper() if name_is_ascii else name, font_name, 230),
        fill=(245, 247, 250),
        font=font_name,
    )
    role_label = _role_label(player, hero_info)
    if role_label:
        draw.text((166, y + 34), role_label, fill=(178, 184, 198), font=font_sm)

    kad = f"{_fmt_num(player.get('kill'))} / {_fmt_num(player.get('assist'))} / {_fmt_num(player.get('death'))}"
    draw.text((434, y + 17), kad, fill=(245, 247, 250), font=font_stat)
    draw.text((560, y + 17), _fmt_num(player.get("heroDamage")), fill=(255, 138, 104), font=font_stat)
    draw.text((682, y + 17), _fmt_num(player.get("cure")), fill=(94, 221, 139), font=font_stat)
    draw.text((804, y + 17), _fmt_num(player.get("resistDamage")), fill=(104, 184, 255), font=font_stat)
    _draw_rank_badge(draw, img, player.get("rankInfo"), 930, y + 10, 120, 34, mode="normal")


def _draw_scoreboard_portrait(
    img: Any, hero: Dict[str, Any], player: Dict[str, Any], top: int, bottom: int
) -> None:
    """Fill the portrait column up to the separators without stretching the face."""
    from PIL import Image, ImageOps

    size = (SCOREBOARD_PORTRAIT_W, bottom - top)
    tile = Image.new("RGBA", size, (10, 24, 39, 54))
    url = _hero_icon_url(hero, player)
    path = _cached_path_for_url(url, ("heroes", "misc")) if url else None
    if path:
        try:
            with Image.open(path) as source:
                portrait = ImageOps.fit(source.convert("RGBA"), size, method=_resampling_lanczos())
            tile.alpha_composite(portrait)
        except OSError:
            pass
    img.alpha_composite(tile, (SCOREBOARD_ROLE_W, top))


def _draw_scoreboard_players(
    draw: Any,
    img: Any,
    players: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
    edges: Sequence[int],
    is_enemy: bool,
    *,
    perk_lookup: Dict[str, Dict[str, Any]],
    party_list: Sequence[Sequence[int] | int],
    query_full_id: str,
    query_bnet_id: str,
    query_customer_token: str = "",
    lobby_names: Dict[str, str] | None = None,
    regions: list | None = None,
) -> None:
    if not players:
        return
    # Keep type and icon sizes consistent even when a row receives a rounding pixel.
    row_h = (edges[-1] - edges[0]) / len(players)
    name_x = SCOREBOARD_NAME_X
    tag_h = max(int(18 * row_h / 82), 12)
    tag_font_size = max(int(12 * row_h / 82), 9)

    endorse_icon = _load_endorse_icon(max(tag_h - 6, 6))
    endorse_badge_w = (endorse_icon.width if endorse_icon is not None else tag_h) + 10

    compact_tag_h = max(int(16 * row_h / 82), 11)

    def draw_endorse_badge(x: int, center_y: int, h: int = tag_h) -> int:
        """Magenta badge with the endorsement glyph that leads the endorser tags."""
        top = round(center_y - h / 2)
        box = (int(x), top, int(x) + endorse_badge_w - 1, top + h - 1)
        draw.rounded_rectangle(box, radius=h // 2, fill=ENDORSE_ICON_FILL)
        if endorse_icon is not None:
            img.alpha_composite(endorse_icon, (box[0] + 5, box[1] + (h - endorse_icon.height) // 2))
        return x + endorse_badge_w + 4

    def wrap_endorse_tags(names: Sequence[str], first_x: float, right: float) -> list[list[str]]:
        """Split tags into lines: the first starts at `first_x`, later ones at the name column."""
        lines: list[list[str]] = []
        x = right
        for name in names:
            width = endorse_tag_width(name) + 4
            if not lines or (lines[-1] and x + width > right):
                lines.append([])
                x = first_x if len(lines) == 1 else name_x
            lines[-1].append(name)
            x += width
        return lines

    def endorse_tag_width(name: str) -> int:
        font = _font_meta(tag_font_size + 2) if name.isascii() else _font_chinese(tag_font_size)
        return min(_text_width(draw, name, font), ENDORSE_TAG_MAX_TEXT_W) + 12

    def draw_endorse_tags(names: Sequence[str], x: int, center_y: int, right: int, h: int = tag_h) -> None:
        """Keep even the last wrapped line clear of perks and stats."""
        limit = ENDORSE_TAG_MAX_TEXT_W
        if sum(endorse_tag_width(name) + 4 for name in names) > right - x + 4:
            limit = (right - x + 4) // len(names) - 16
            if limit < _text_width(draw, "...", _font_chinese(tag_font_size)):
                names = [f"+{len(names)}"]
                limit = ENDORSE_TAG_MAX_TEXT_W
        for name in names:
            font = _font_meta(tag_font_size + 2) if name.isascii() else _font_chinese(tag_font_size)
            text = _fit_text(draw, name, font, limit)
            tag_w = _text_width(draw, text, font) + 12
            top = round(center_y - h / 2)
            box = (int(x), top, int(x + tag_w) - 1, top + h - 1)
            draw.rounded_rectangle(box, radius=h // 2, fill=ENDORSE_TAG_FILL)
            draw.text((x + tag_w / 2, center_y), text, font=font, fill=ENDORSE_TAG_TEXT, anchor="mm")
            x += tag_w + 4

    font_num = _font_num(max(int(23 * row_h / 82), 10))
    font_num_small = _font_num_small(max(int(15 * row_h / 82), 10))
    team_final_hit = sum(_safe_int(player.get("finalHit")) for player in players)
    me_party_index = _resolve_query_party_index(
        players,
        party_list,
        query_full_id=query_full_id,
        query_bnet_id=query_bnet_id,
        query_customer_token=query_customer_token,
    )

    for player, y, bottom in zip(players, edges, edges[1:]):
        height = bottom - y
        # Each interior divider occupies one pixel of both neighboring rows.
        row_top = y if y == edges[0] else y + 1
        row_bottom = bottom if bottom == edges[-1] else bottom - 1
        hero_info = _resolve_player_hero(config, player)
        _draw_scoreboard_portrait(img, hero_info, player, row_top, row_bottom)

        party_index = _party_index_for_player(player, party_list)
        accent = _party_color(party_index, is_enemy=is_enemy)
        badge_x = SCOREBOARD_BADGE_X
        img.paste(accent, (badge_x - 2, y + 5, badge_x + 2, bottom - 5))
        if party_index >= 0:
            chip = 20 if row_h > 75 else 18
            chip_left = badge_x - chip // 2
            chip_box = (chip_left, y + 5, chip_left + chip - 1, y + 5 + chip - 1)
            draw.rounded_rectangle(chip_box, radius=max(3, chip // 4), fill=accent)
            draw.text(
                ((chip_box[0] + chip_box[2]) / 2, (chip_box[1] + chip_box[3]) / 2),
                f"{party_index + 1}",
                font=_font_num_small(max(10, int(chip * 0.72))),
                fill=(18, 22, 30, 255),
                anchor="mm",
            )

        # Put the subrole on the badge strip, leaving the portrait unobstructed.
        badge_size = 22 if row_h > 75 else 20
        draw_subrole_badge(img, hero_info, badge_x - badge_size // 2, bottom - 5 - badge_size, badge_size)

        rank_h = round(row_h * 0.25)
        has_rank = _draw_rank_badge(
            draw, img, player.get("rankInfo"), 0, bottom - rank_h - 4, rank_h * 3, rank_h, mode="normal"
        )
        role_icon_size = 30 if row_h > 75 else 26
        role_x = (SCOREBOARD_ROLE_W - role_icon_size) // 2
        role_y = y + (height - role_icon_size - (rank_h if has_rank else 0)) // 2
        _draw_player_role_icon(img, hero_info, player, role_x, role_y, role_icon_size, shadow=True)

        perks = _extract_player_perks(player)
        battletag, battlenum = _split_battletag(player)
        endorser_names = _endorser_names(player, lobby_names or {})
        # Tags stop short of the perk icons, or of the stat columns when there are none.
        tags_right = SCOREBOARD_PERKS_X - 4 if perks else SCOREBOARD_STATS_X - 7
        tag_text = f"#{battlenum}" if battlenum else ""
        inline_x = name_x + (_text_width(draw, tag_text, font_num_small) + 8 if tag_text else 0)
        inline = endorser_names[:ENDORSE_TAGS_INLINE]
        inline_fits = inline_x + endorse_badge_w + 4 + sum(endorse_tag_width(name) + 4 for name in inline) <= tags_right
        # Endorsers past the first two, or all of them when two don't fit beside the #tag,
        # wrap onto new lines below; the name and #tag move up to make room.
        if not inline_fits:
            inline = []
        extra_lines = wrap_endorse_tags(endorser_names[len(inline):], name_x + (0 if inline else endorse_badge_w + 4), tags_right)
        name_frac, num_frac, line_fracs, name_size = ENDORSE_ROW_LAYOUTS[min(len(extra_lines), 2)]
        _draw_perks(draw, img, perk_lookup, perks, y, height, regions)
        name_y = y + round(height * name_frac)
        num_y = y + round(height * num_frac)

        stat_y = y + round(height * 0.42)
        sub_y = y + round(height * 0.76)
        final_hit = _safe_int(player.get("finalHit"))
        fleta_pct = (final_hit / (team_final_hit * 0.5) * 100) if team_final_hit > 0 else 0
        extra = {
            "kill": f"F:{final_hit}",
            "assist": _format_duration(player.get("targetCompetingTime")),
            "heroDamage": f"DT:{_safe_int(player.get('damageTaken')):,}",
            "cure": f"HT:{_safe_int(player.get('healingTaken')):,}",
            "resistDamage": f"FLETA:{fleta_pct:.2f}%",
        }
        for key, _, x in SCOREBOARD_COLUMNS:
            value = _safe_int(player.get(key))
            is_max = key not in {"assist", "death"} and player.get(key + "Max")
            fill = "gold" if is_max else ("white" if value else "lightgrey")
            text = f"{value:,}" if key in {"heroDamage", "cure", "resistDamage"} else str(value)
            draw.text((x, stat_y), text, font=font_num, fill=fill, anchor="ms")
            if key in extra:
                draw.text((x, sub_y), extra[key], font=font_num_small, fill="lightgrey", anchor="ms")

        is_me = _is_query_player(
            player,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=query_customer_token,
        )
        is_my_teammate = bool(not is_me and me_party_index != -1 and party_index == me_party_index)
        name_color, num_color = _scoreboard_name_colors(is_me=is_me, is_my_teammate=is_my_teammate)
        name_is_ascii = bool(re.match(r"^[a-zA-Z0-9_\\-]+$", battletag))
        risk_status = player.get("riskStatus") or player.get("risk_status")
        risk_font = _font_chinese(max(int(11 * row_h / 82), 8))
        risk_width, risk_height, _ = measure_risk_status_badge(
            draw,
            risk_status,
            font=risk_font,
            compact=True,
            padding_x=5,
            padding_y=2,
            max_width=94,
        )
        name_width_limit = max(58, SCOREBOARD_PERKS_X - name_x - 5 - risk_width - (6 if risk_width else 0))
        font_name = _fit_font(
            draw,
            battletag.upper() if name_is_ascii else battletag,
            _font_en_oblique if name_is_ascii else _font_chinese,
            max(int(name_size * row_h / 82), 10),
            max(int(16 * row_h / 82), 8),
            name_width_limit,
        )
        rendered_name = _fit_text(
            draw,
            battletag.upper() if name_is_ascii else battletag,
            font_name,
            name_width_limit,
        )
        draw.text(
            (name_x, name_y),
            rendered_name,
            font=font_name,
            fill=name_color,
            anchor="lm",
        )
        if risk_width:
            rendered_name_width = _text_width(draw, rendered_name, font_name)
            draw_risk_status_badge(
                draw,
                name_x + rendered_name_width + 6,
                int(name_y - risk_height / 2),
                risk_status,
                font=risk_font,
                compact=True,
                padding_x=5,
                padding_y=2,
                max_width=94,
            )
        draw.text((name_x, num_y), tag_text, font=font_num_small, fill=num_color, anchor="lm")
        if inline:
            draw_endorse_tags(inline, draw_endorse_badge(inline_x, num_y), num_y, tags_right)
        if extra_lines:
            # Two wrapped lines need slimmer tags to share the bottom of the row.
            line_h = tag_h if len(extra_lines) < 2 else compact_tag_h
            if len(extra_lines) > len(line_fracs):
                # Fold overflow into the last line, where tags share the available width.
                extra_lines = extra_lines[: len(line_fracs) - 1] + [sum(extra_lines[len(line_fracs) - 1:], [])]
            for line_index, (names, frac) in enumerate(zip(extra_lines, line_fracs)):
                line_y = y + round(height * frac)
                # The badge leads whichever line the tags start on.
                tags_x = draw_endorse_badge(name_x, line_y, line_h) if not inline and line_index == 0 else name_x
                draw_endorse_tags(names, tags_x, line_y, tags_right, line_h)

        if _player_left_match(player):
            # Leavers fade back so the players who finished the match stand out.
            # Drawing an alpha fill onto RGBA replaces pixels, so composite the veil instead.
            from PIL import Image

            veil = Image.new("RGBA", (SCOREBOARD_LEFT_W, row_bottom - row_top), (14, 18, 26, 150))
            img.alpha_composite(veil, (0, row_top))


def _draw_fight_player_row(
    draw: Any,
    img: Any,
    config: Dict[str, Any],
    data: Dict[str, Any],
    player: Dict[str, Any],
    y: int,
    team_color: tuple[int, int, int, int],
    font: Any,
    font_tiny: Any,
    *,
    query_full_id: str = "",
    query_bnet_id: str = "",
    query_customer_token: str = "",
) -> None:
    font_stat = _font_num_small(max(15, int(getattr(font, "size", 16))))
    name_map = {str(k): v for k, v in (data.get("nameMap") or {}).items()}
    bnet_id = str(player.get("bnetId") or "")
    name = name_map.get(bnet_id) or _player_name(player)
    display_name = name.split("#", 1)[0]
    name_is_ascii = bool(re.match(r"^[a-zA-Z0-9_\\-]+$", display_name))
    risk_status = player.get("riskStatus") or player.get("risk_status")
    risk_font = _font_chinese(9)
    risk_width, _, _ = measure_risk_status_badge(
        draw,
        risk_status,
        font=risk_font,
        compact=True,
        padding_x=4,
        padding_y=2,
        max_width=76,
    )
    name_width_limit = max(64, 160 - risk_width - (5 if risk_width else 0))
    font_name = _fit_font(
        draw,
        display_name.upper() if name_is_ascii else display_name,
        _font_en_oblique if name_is_ascii else _font_chinese,
        max(15, int(getattr(font, "size", 16))),
        10,
        name_width_limit,
    )
    hero_info = _resolve_player_hero(config, player)
    draw.rectangle((230, y, 1876, y + 54), fill=(34, 37, 49, 255))
    draw.rectangle((230, y, 236, y + 54), fill=team_color)
    # Badge, role and hero sit side by side; the role icon used to be pasted over the badge.
    _draw_rank_badge(draw, img, player.get("rankInfo"), 244, y + 13, 68, 28, mode="fight")
    _draw_player_role_icon(img, hero_info, player, 316, y + 18, 18)
    _paste_icon_from_url(
        img,
        _hero_icon_url(hero_info, player),
        (338, y + 9),
        (36, 36),
        ("heroes", "misc"),
    )
    rendered_name = _fit_text(
        draw,
        display_name.upper() if name_is_ascii else display_name,
        font_name,
        name_width_limit,
    )
    is_me = _is_query_player(
        player,
        query_full_id=query_full_id,
        query_bnet_id=query_bnet_id,
        query_customer_token=query_customer_token,
    )
    name_fill = (255, 215, 0, 255) if is_me else (245, 247, 250, 255)
    draw.text(
        (386, y + 7),
        rendered_name,
        font=font_name,
        fill=name_fill,
    )
    if risk_width:
        rendered_name_width = _text_width(draw, rendered_name, font_name)
        draw_risk_status_badge(
            draw,
            386 + rendered_name_width + 5,
            y + 9,
            risk_status,
            font=risk_font,
            compact=True,
            padding_x=4,
            padding_y=2,
            max_width=76,
        )
    hero_name = hero_info.get("name") or ""
    if hero_name:
        draw.text((386, y + 30), _fit_text(draw, hero_name, font_tiny, 160), font=font_tiny, fill=(178, 184, 198, 255))
    draw.text((568, y + 18), f"{_fmt_num(player.get('kill'))}/{_fmt_num(player.get('assist'))}/{_fmt_num(player.get('death'))}", font=font_stat, fill=(245, 247, 250, 255))
    draw.text((660, y + 18), _fmt_num(player.get("heroDamage")), font=font_stat, fill=(255, 138, 104, 255))
    draw.text((762, y + 18), _fmt_num(player.get("cure")), font=font_stat, fill=(94, 221, 139, 255))
    draw.text((864, y + 18), _fmt_num(player.get("resistDamage")), font=font_stat, fill=(104, 184, 255, 255))
    draw.text((966, y + 18), _fmt_num(player.get("endWorth", player.get("worth", 0))), font=font_stat, fill=(255, 212, 96, 255))
    _draw_guid_slots(draw, img, config, player.get("traitGuids") or [], 1072, y + 11, 4, "mod_traits")
    _draw_guid_slots(draw, img, config, player.get("modGuids") or [], 1266, y + 11, 6, "mod_traits")


def _draw_hero_icon(img: Any, hero_info: Dict[str, Any], x: int, y: int, size: int) -> None:
    icon_url = _hero_icon_url(hero_info)
    _paste_icon_from_url(img, icon_url, (x, y), (size, size), ("heroes", "misc"))
    badge_size = max(14, min(24, size // 2))
    if size >= 28:
        draw_subrole_badge(img, hero_info, x+size-badge_size, y+size-badge_size, badge_size)


def _normalize_role_name(role: Any) -> str:
    normalized = str(role or "").strip().lower()
    if normalized == "support":
        return "healer"
    return normalized


def _load_role_icon_asset(role: Any, *, size: tuple[int, int]) -> Any:
    from PIL import Image

    role_type = _normalize_role_name(role)
    filename = ROLE_ICON_FILENAMES.get(role_type)
    if not filename:
        return None
    path = RESOURCE_DIR / filename
    if not path.exists():
        return None
    try:
        with Image.open(path) as raw_icon:
            return _resize_image(raw_icon.convert("RGBA"), size)
    except Exception:
        return None


def _draw_player_role_icon(
    img: Any, hero_info: Dict[str, Any], player: Dict[str, Any], x: int, y: int, size: int, *, shadow: bool = False
) -> None:
    from PIL import Image, ImageDraw

    role = _role_type(player, hero_info)
    if not role or size <= 0:
        return
    role_icon = _load_role_icon_asset(role, size=(size, size))
    if role_icon is not None:
        if shadow:
            mask = role_icon.getchannel("A").point(lambda a: a // 3)
            img.paste("#0a1725", (x, y + 1, x + size, y + size + 1), mask)
        img.paste(role_icon, (int(x), int(y)), role_icon)
        return
    bg_fill, border_fill, text_fill, label = _role_style(role)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon, "RGBA")
    try:
        draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=max(4, size // 4), fill=bg_fill, outline=border_fill, width=max(1, size // 10))
    except Exception:
        draw.rectangle((0, 0, size - 1, size - 1), fill=bg_fill, outline=border_fill)
    font = _font_chinese(max(10, int(size * 0.54)))
    tw, th = _text_size(draw, label, font)
    draw.text(((size - tw) / 2, (size - th) / 2 - 1), label, font=font, fill=text_fill)
    img.paste(icon, (int(x), int(y)), icon)


def _draw_rank_badge(
    draw: Any,
    img: Any,
    rank_info: Any,
    x: int,
    y: int,
    width: int,
    height: int,
    *,
    mode: str,
) -> bool:
    if not isinstance(rank_info, dict) or not rank_info:
        return False

    score = _safe_int(get_rank_score(rank_info))
    tier = str(get_rank_sub_tier(rank_info) or "").strip()
    if score <= 0 and not tier and not get_rank_name(rank_info):
        return False

    badge_image = _build_rank_badge_image(rank_info, width=width, height=height, mode=mode)
    if badge_image is not None:
        img.paste(badge_image, (x, y), badge_image)
        return True

    rank_label = _rank_label(rank_info, mode=mode)
    if not rank_label:
        return False

    fill, outline = _rank_colors(score, mode)
    try:
        draw.rounded_rectangle((x, y, x + width, y + height), radius=max(5, height // 3), fill=fill, outline=outline, width=2)
    except Exception:
        draw.rectangle((x, y, x + width, y + height), fill=fill, outline=outline)

    font = _font_chinese(max(10, int(height * 0.54)))
    small_font = _font_num_small(max(9, int(height * 0.42)))
    label = _fit_text(draw, rank_label, font, max(width - 8, 24))
    tw, th = _text_size(draw, label, font)
    draw.text((x + (width - tw) / 2, y + (height - th) / 2 - 1), label, font=font, fill=(255, 248, 220, 255))

    if score > 0 and width >= 72:
        score_text = str(score)
        sw, sh = _text_size(draw, score_text, small_font)
        draw.text((x + width - sw - 5, y + height - sh - 1), score_text, font=small_font, fill=(40, 26, 12, 220))
    return True


def _build_rank_badge_image(rank_info: Dict[str, Any], *, width: int, height: int, mode: str) -> Any:
    from PIL import Image, ImageDraw

    score = _safe_int(get_rank_score(rank_info))
    tier = str(get_rank_sub_tier(rank_info) or "").strip()
    asset_path = _rank_badge_asset_path(rank_info, mode=mode)
    if asset_path is None or not asset_path.exists():
        return None
    try:
        icon = Image.open(asset_path).convert("RGBA")
    except Exception:
        return None

    original_width, original_height = icon.size
    if tier:
        draw = ImageDraw.Draw(icon)
        font = _font_num(max(18, int(original_height * 0.56)))
        center_x = original_width * (332 / max(1, 460))
        center_y = original_height * (52 / max(1, 156))
        try:
            box = draw.textbbox((0, 0), tier, font=font)
            draw_x = center_x - (box[2] - box[0]) / 2 - box[0]
            draw_y = center_y - (box[3] - box[1]) / 2 - box[1]
            draw.text((draw_x, draw_y), tier, font=font, fill=(22, 25, 32, 255))
        except Exception:
            try:
                draw.text((center_x, center_y), tier, font=font, fill=(22, 25, 32, 255), anchor="mm")
            except TypeError:
                draw.text((original_width * 0.72, original_height * 0.33), tier, font=font, fill=(22, 25, 32, 255))

    return _resize_image(icon, (width, height))


def _rank_badge_asset_path(rank_info: Dict[str, Any], *, mode: str) -> Path | None:
    rank_flat_dir = RESOURCE_DIR / "rank_flat"
    score = _safe_int(get_rank_score(rank_info))
    if score <= 0:
        return None

    if mode == "fight":
        level = max(1, min(7, (_safe_int(score) // 100) + 1))
        fight_path = rank_flat_dir / f"c{level}.png"
        if fight_path.exists():
            return fight_path
        normal_path = rank_flat_dir / f"{level}.png"
        return normal_path if normal_path.exists() else None

    level = rank_info_to_icon_level(rank_info)
    if level <= 0:
        return None
    normal_path = rank_flat_dir / f"{level}.png"
    if normal_path.exists():
        return normal_path
    fallback_path = rank_flat_dir / f"c{min(level, 7)}.png"
    return fallback_path if fallback_path.exists() else None


def _draw_map_background(img: Any, map_info: Dict[str, Any], y: int) -> None:
    icon_url = map_info.get("icon")
    if not icon_url:
        return
    local_path = get_cached_asset_path(str(icon_url), "maps")
    if not local_path or not local_path.exists():
        return
    try:
        from PIL import Image, ImageDraw, ImageChops

        with Image.open(local_path) as source:
            bg = _crop_center_to_size(source.convert("RGBA"), (860, 72))
        shade = Image.new("RGBA", bg.size, (10, 17, 28, 125))
        bg = Image.alpha_composite(bg, shade)
        mask = Image.new("L", bg.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 859, 71), radius=9, fill=255)
        gradient = Image.new("L", (860, 1))
        gradient.putdata([int(255 * (1 - 0.75 * x / 859)) for x in range(860)])
        mask = ImageChops.multiply(mask, gradient.resize(bg.size))
        img.paste(bg, (20, y), mask)
    except Exception:
        return


def _paste_map_image(img: Any, map_info: Dict[str, Any], pos: tuple[int, int], size: tuple[int, int]) -> None:
    icon_url = map_info.get("icon")
    if not icon_url:
        return
    path = _cached_path_for_url(str(icon_url), ("maps", "misc"))
    if not path:
        return
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as icon:
            img.paste(ImageOps.fit(icon.convert("RGBA"), size, method=_resampling_lanczos()), pos)
    except Exception:
        return


def _paste_icon_from_url(
    img: Any,
    url: Any,
    pos: tuple[int, int],
    size: tuple[int, int],
    categories: Sequence[str],
) -> bool:
    if not url:
        return False
    path = _cached_path_for_url(str(url), categories)
    if not path:
        return False
    try:
        from PIL import Image

        icon = _resize_image(Image.open(path).convert("RGBA"), size)
        img.paste(icon, pos, icon)
        return True
    except Exception:
        return False


def _cached_path_for_url(url: str, categories: Sequence[str]) -> Path | None:
    normalized = str(url or "").strip()
    for category in categories:
        path = get_cached_asset_path(normalized, category)
        if path and path.exists():
            return path
    manifest_path = _manifest_asset_path(normalized, categories)
    if manifest_path:
        return manifest_path
    if "?" in normalized:
        clean_url = normalized.split("?", 1)[0]
        for category in categories:
            path = get_cached_asset_path(clean_url, category)
            if path and path.exists():
                return path
        manifest_path = _manifest_asset_path(clean_url, categories)
        if manifest_path:
            return manifest_path
    return None


def _walk_detail_dicts(value: Any) -> list[Dict[str, Any]]:
    found: list[Dict[str, Any]] = []
    stack = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        current_id = id(current)
        if current_id in seen:
            continue
        seen.add(current_id)
        if isinstance(current, dict):
            found.append(current)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _detail_dict_score(data: Any) -> int:
    if not isinstance(data, dict):
        return -1
    score = 0
    if isinstance(data.get("teammateList"), list):
        score += 50 + len(data.get("teammateList") or [])
    if isinstance(data.get("enemyList"), list):
        score += 50 + len(data.get("enemyList") or [])
    if isinstance(data.get("roundCountList"), list):
        score += 60 + len(data.get("roundCountList") or [])
    if isinstance(data.get("totalCount"), dict):
        score += 20
    if data.get("matchRet") is not None:
        score += 8
    if data.get("mapGuid") is not None:
        score += 6
    if data.get("teamScore") is not None:
        score += 4
    if data.get("heroList") is not None:
        score += 2
    return score


def _find_nested_value(value: Any, *keys: str) -> Any:
    if not keys:
        return None
    wanted = {str(key) for key in keys}
    for candidate in _walk_detail_dicts(value):
        for key in wanted:
            if key in candidate and candidate.get(key) not in (None, [], {}):
                return candidate.get(key)
    return None


def _manifest_asset_path(url: str, categories: Sequence[str]) -> Path | None:
    if not url:
        return None
    manifest = _asset_manifest()
    entry = manifest.get(url)
    path = _manifest_entry_path(entry, categories)
    if path:
        return path

    basename = Path(urlparse(url).path).name.lower()
    if not basename:
        return None
    for raw_url, item in manifest.items():
        if Path(urlparse(str(raw_url)).path).name.lower() != basename:
            continue
        path = _manifest_entry_path(item, categories)
        if path:
            return path
    return None


def _manifest_entry_path(entry: Any, categories: Sequence[str]) -> Path | None:
    if not isinstance(entry, dict):
        return None
    relative_path = str(entry.get("path") or "").strip()
    if not relative_path:
        return None
    category = str(entry.get("category") or "").strip().lower()
    if categories and category and category not in {str(item).lower() for item in categories}:
        folder_name = Path(relative_path).parts[0].lower() if Path(relative_path).parts else ""
        if folder_name not in {str(item).lower() for item in categories}:
            return None
    path = RESOURCE_DIR / "query_tool_assets" / Path(relative_path)
    return path if path.exists() else None


def _asset_manifest() -> Dict[str, Any]:
    global _ASSET_MANIFEST_CACHE
    if _ASSET_MANIFEST_CACHE is not None:
        return _ASSET_MANIFEST_CACHE
    if not ASSET_MANIFEST_PATH.exists():
        _ASSET_MANIFEST_CACHE = {}
        return _ASSET_MANIFEST_CACHE
    try:
        data = json.loads(ASSET_MANIFEST_PATH.read_text(encoding="utf-8"))
        _ASSET_MANIFEST_CACHE = data if isinstance(data, dict) else {}
    except Exception:
        _ASSET_MANIFEST_CACHE = {}
    return _ASSET_MANIFEST_CACHE


def _paste_perk_icon(img: Any, url: Any, pos: tuple[int, int], icon_width: int) -> bool:
    if not url:
        return False
    path = _cached_path_for_url(str(url), ("perk", "hero_perks", "misc"))
    if not path:
        return False
    from PIL import Image, ImageChops, ImageOps

    try:
        with Image.open(path) as source:
            icon = source.convert("RGBA")
    except OSError:
        return False

    # Preserve dark interior strokes as cutouts when reversing a white glyph.
    alpha = icon.getchannel("A")
    mask = ImageChops.multiply(alpha, icon.convert("L"))
    if mask.getextrema()[1] < 128:
        mask = alpha
    bounds = mask.point(lambda a: 255 if a >= 32 else 0).getbbox()
    if not bounds:
        return False
    mask = ImageOps.contain(mask.crop(bounds), (icon_width, icon_width), method=_resampling_lanczos())
    x = pos[0] + (icon_width - mask.width) // 2
    y = pos[1] + (icon_width - mask.height) // 2
    img.paste("#090d13", (x, y, x + mask.width, y + mask.height), mask)
    return True


def _perk_region(regions, box, lookup, perk):
    if regions is None:
        return
    info = next((lookup[k] for k in _perk_guid_candidates(perk) if k in lookup), {})
    if not info and isinstance(perk, dict):
        info = perk

    def plain(text):
        return html.unescape(re.sub(r"<[^>]*>", "", str(text))).strip()

    parts = re.split(r"<br\s*/?>|\n", str(info.get("name") or ""), flags=re.I)
    title = plain(parts[0]) or "未知威能"
    desc = info.get("description") or info.get("desc") or " ".join(parts[1:])
    level = _perk_level(perk)
    if level in (1, 2):
        title += " · 次级威能" if level == 1 else " · 主要威能"
    regions.append({"box": box, "title": title, "fields": {"效果": plain(desc) or "暂无描述"}, "perk": True})


@lru_cache(maxsize=4)
def _scoreboard_perk_frame(diameter: int) -> Any:
    """A round white disc with translucent side arcs that take on the team's color."""
    from PIL import Image, ImageDraw

    scale = 4
    margin = round(diameter * 0.135)
    width = diameter + margin * 2
    height = diameter + 2
    frame = Image.new("RGBA", (width * scale, height * scale))
    draw = ImageDraw.Draw(frame)
    ring = (0, (1 - margin) * scale, width * scale - 1, (height - 1 + margin) * scale - 1)
    for angle in (0, 180):
        draw.arc(ring, angle - 53, angle + 53, fill=(255, 255, 255, 124), width=round(diameter * scale * 0.065))
    draw.ellipse((margin * scale, scale, (width - margin) * scale - 1, (height - 1) * scale - 1), fill="white")
    return _resize_image(frame, (width, height))


def _perk_level(perk: Any) -> int:
    return _safe_int(perk.get("perkLevel") or perk.get("level")) if isinstance(perk, dict) else 0


def _scoreboard_perk_slots(perks: Sequence[Any]) -> list[tuple[int, Any]]:
    """Respect explicit minor/major levels, and preserve order for legacy ID lists."""
    slots = {}
    pending = []
    for perk in perks[:2]:
        if not perk or perk == "0":
            continue
        level = _perk_level(perk)
        if level in (1, 2) and level - 1 not in slots:
            slots[level - 1] = perk
        else:
            pending.append(perk)
    free = (i for i in range(2) if i not in slots)
    slots.update(zip(free, pending))
    return sorted(slots.items())


def _draw_perks(
    draw: Any, img: Any, perk_lookup: Dict[str, Dict[str, Any]], perks: Sequence[Any],
    y: int, row_h: int, regions=None,
) -> None:
    if not perks:
        return
    diameter = 52 if row_h > 75 else 48
    frame = _scoreboard_perk_frame(diameter)
    inner = round(diameter * 0.62)
    mid = (SCOREBOARD_PERKS_X + SCOREBOARD_STATS_X) // 2
    py = y + (row_h - frame.height) // 2
    for slot, perk in _scoreboard_perk_slots(perks):
        candidates = _perk_guid_candidates(perk)
        info = next((perk_lookup[key] for key in candidates if key in perk_lookup), {})
        inline = perk if isinstance(perk, dict) else {}
        x = mid - frame.width - 2 if slot == 0 else mid + 2
        _perk_region(regions, [x, py, frame.width, frame.height], perk_lookup, perk)
        img.alpha_composite(frame, (x, py))
        cx, cy = x + frame.width // 2, py + frame.height // 2
        icon_url = info.get("icon") or inline.get("icon")
        if not _paste_perk_icon(img, icon_url, (cx - inner // 2, cy - inner // 2), inner):
            name = str(info.get("name") or inline.get("name") or "").split("<", 1)[0]
            font = _font_chinese(10) if name else _font_meta(diameter // 3)
            label = _fit_text(draw, name or "?", font, diameter - 8)
            draw.text((cx, cy), label, font=font, fill="#1d253a", anchor="mm")


def _extract_player_perks(player: Dict[str, Any]) -> list[Any]:
    for key in ("perks", "perkList", "heroPerks", "perkGuids", "perkGuidList"):
        value = player.get(key)
        if isinstance(value, list) and value:
            return value
        if isinstance(value, str) and value.strip():
            parsed = _parse_listish_string(value)
            if parsed:
                return parsed

    hero_list = player.get("heroList")
    if isinstance(hero_list, list):
        for hero_item in hero_list:
            if not isinstance(hero_item, dict):
                continue
            nested = _extract_player_perks(hero_item)
            if nested:
                return nested
    return []


def _parse_listish_string(value: str) -> list[Any]:
    import ast
    import json

    text = str(value or "").strip()
    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(text)
        except Exception:
            continue
        if isinstance(parsed, list):
            return parsed
    if "," in text:
        return [item.strip() for item in text.split(",") if item.strip()]
    return [text]


def _draw_guid_slots(
    draw: Any,
    img: Any,
    config: Dict[str, Any],
    guids: Sequence[Any],
    x: int,
    y: int,
    max_slots: int,
    category: str,
) -> None:
    lookup = _mod_trait_lookup(config)
    slot_size = 32
    gap = 7
    for idx in range(max_slots):
        sx = x + idx * (slot_size + gap)
        draw.rounded_rectangle((sx, y, sx + slot_size, y + slot_size), radius=6, fill=(31, 34, 46), outline=(120, 180, 255))
        if idx >= len(guids):
            continue
        item = lookup.get(str(guids[idx])) or {}
        _paste_icon_from_url(img, item.get("icon"), (sx + 2, y + 2), (slot_size - 4, slot_size - 4), (category, "perk", "mod_traits", "misc"))


def _draw_ban_heroes(img: Any, draw: Any, data: Dict[str, Any], config: Dict[str, Any]) -> None:
    has_bans = any(key in data for key in ("enemyBanHeroGuids", "teamBanHeroGuids"))
    if data.get("gameMode") != "SportPreset" and not has_bans:
        return
    hero_lookup = {str(hero.get("heroGuid")): hero for hero in config.get("heroList", []) or [] if hero.get("heroGuid")}
    banned = []
    seen = set()
    for key in ("enemyBanHeroGuids", "teamBanHeroGuids"):
        for guid in data.get(key) or []:
            guid = str(guid)
            if not guid or guid == "0" or guid in seen:
                continue
            seen.add(guid)
            banned.append(hero_lookup.get(guid) or {"heroGuid": guid})
            if len(banned) >= 4:
                break
    if not banned:
        return
    font = _font(20)
    left = SCOREBOARD_PANEL_X + SCOREBOARD_PANEL_PAD
    draw.text((left, 742), "BAN HEROES", font=_font(24, prefer_en=True), fill=(245, 245, 245))
    spread = img.width - SCOREBOARD_PANEL_PAD - left - 104
    for idx, hero in enumerate(banned[:4]):
        x = left + round(idx * spread / 3)
        y = 786
        draw.rounded_rectangle((x, y, x + 103, y + 103), radius=8, outline=(225, 0, 18), width=4)
        _paste_icon_from_url(img, _hero_icon_url(hero), (x + 8, y + 8), (88, 88), ("heroes", "misc"))
        name = str(hero.get("name") or hero.get("heroGuid") or "")
        draw.text((x + 52, y + 120), _fit_text(draw, name, font, 104), font=font, fill=(245, 245, 245), anchor="ma")


def _crop_center_to_size(img: Any, target_size: tuple[int, int]) -> Any:
    tw, th = target_size
    sw, sh = img.size
    scale = max(tw / sw, th / sh)
    new_w, new_h = int(sw * scale), int(sh * scale)
    img = _resize_image(img, (new_w, new_h))
    left, top = (new_w - tw) / 2, (new_h - th) / 2
    return img.crop((left, top, left + tw, top + th))


def _left_fade_mask(size: tuple[int, int]) -> Any:
    from PIL import Image

    mask = Image.new("L", size, 0)
    for x in range(size[0]):
        alpha = int(180 * (1 - min(1, x / 450)))
        for y in range(size[1]):
            mask.putpixel((x, y), alpha)
    return mask


def _draw_row_accent(draw: Any, y: int, match: Dict[str, Any]) -> None:
    result = match.get("matchRet")
    color = (100, 255, 120, 255) if result == 1 else (255, 255, 150, 255) if result == 0 else (255, 100, 100, 255)
    draw.rectangle([20, y, 26, y + 50], fill=color)


def _mode_label(match: Dict[str, Any]) -> tuple[str, tuple[int, int, int]]:
    rank_info = match.get("rankInfo")
    game_mode = str(match.get("gameMode") or match.get("instanceType") or "")
    lower = game_mode.lower()
    if "sportfight" in lower:
        return "角斗竞技", (255, 190, 60)
    if "quickfight" in lower or "leisurefight" in lower or ("fight" in lower and not rank_info):
        return "角斗快速", (180, 255, 70)
    if "quick" in lower or "leisure" in lower:
        return "快速", (0, 200, 255)
    if rank_info or "sport" in lower or "rank" in lower:
        return "竞技", (255, 80, 80)
    return "快速", (0, 200, 255)


def _result_label(value: Any) -> tuple[str, tuple[int, int, int]]:
    if value == 1:
        return "胜利", (100, 255, 120)
    if value == 0:
        return "平局", (255, 255, 150)
    return "战败", (255, 100, 100)


def _format_begin_ts(value: Any) -> str:
    try:
        ts = int(value or 0) / 1000
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        return "--"
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def _format_duration(value: Any) -> str:
    try:
        sec = int(value or 0)
    except (TypeError, ValueError):
        sec = 0
    if sec <= 0:
        return "--:--"
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _find_map(config: Dict[str, Any], map_guid: Any) -> Dict[str, Any]:
    for item in config.get("mapList", []) or []:
        if str(item.get("guid")) == str(map_guid):
            return item
    return {}


def _find_hero(config: Dict[str, Any], hero_guid: Any) -> Dict[str, Any]:
    candidates = _hero_guid_candidates(hero_guid)
    for item in config.get("heroList", []) or []:
        for key in ("heroGuid", "heroId", "guid", "id"):
            value = item.get(key)
            if value is None:
                continue
            if str(value) in candidates:
                return item
    return {}


def _hero_guid_candidates(hero_guid: Any) -> list[str]:
    text = str(hero_guid or "").strip()
    if not text:
        return []
    candidates = [text]
    try:
        number = int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        return candidates
    candidates.append(str(number))
    candidates.append(f"0x{number:016X}")
    candidates.append(f"0x0{number:015X}")
    return list(dict.fromkeys(candidates))


def _resolve_player_hero(config: Dict[str, Any], player: Dict[str, Any]) -> Dict[str, Any]:
    for raw in (
        player.get("heroGuid"),
        player.get("heroId"),
        player.get("guid"),
        player.get("id"),
    ):
        hero = _find_hero(config, raw)
        if hero:
            return hero

    for hero_item in player.get("heroList") or []:
        if not isinstance(hero_item, dict):
            continue
        for raw in (
            hero_item.get("heroGuid"),
            hero_item.get("heroId"),
            hero_item.get("guid"),
            hero_item.get("id"),
        ):
            hero = _find_hero(config, raw)
            if hero:
                return hero
    return {}


def _first_cached_asset_url(candidates: Sequence[Any], categories: Sequence[str]) -> str:
    fallback = ""
    for value in candidates:
        text = str(value or "").strip()
        if not text:
            continue
        if not fallback:
            fallback = text
        if _cached_path_for_url(text, categories):
            return text
    return fallback


def _hero_icon_url(hero_info: Dict[str, Any], player: Dict[str, Any] | None = None) -> str:
    hero_candidates: list[Any] = []
    if isinstance(hero_info, dict):
        hero_candidates.extend(
            [
                hero_info.get("smallIconUrl"),
                hero_info.get("ddHeroIcon"),
                hero_info.get("icon"),
                hero_info.get("circleIcon"),
                hero_info.get("portrait"),
                hero_info.get("avatar"),
            ]
        )
    hero_url = _first_cached_asset_url(hero_candidates, ("heroes", "misc"))
    if hero_url:
        return hero_url

    player_candidates: list[Any] = []
    if isinstance(player, dict):
        player_candidates.extend(
            [
                player.get("heroIcon"),
                player.get("icon"),
                player.get("avatar"),
            ]
        )
        for hero_item in player.get("heroList") or []:
            if not isinstance(hero_item, dict):
                continue
            player_candidates.extend(
                [
                    hero_item.get("smallIconUrl"),
                    hero_item.get("ddHeroIcon"),
                    hero_item.get("icon"),
                    hero_item.get("circleIcon"),
                    hero_item.get("heroIcon"),
                ]
            )
    return _first_cached_asset_url(player_candidates, ("heroes", "misc"))


def _perk_lookup(config: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    lookup = {}
    groups = config.get("heroPerkList") or config.get("perk") or {}
    if isinstance(groups, dict):
        iterable = groups.values()
    else:
        iterable = groups if isinstance(groups, list) else []
    for group in iterable:
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or item.get("guid") or "")
            if item_id:
                lookup[item_id] = item
                try:
                    lookup[str(int(item_id, 16))] = item
                except Exception:
                    pass
    return lookup


def _perk_guid_candidates(perk: Any) -> list[str]:
    if isinstance(perk, dict):
        raw_values = [
            perk.get("guid"),
            perk.get("id"),
            perk.get("perkGuid"),
            perk.get("value"),
        ]
    else:
        raw_values = [perk]

    candidates = []
    for raw in raw_values:
        text = str(raw or "").strip()
        if not text:
            continue
        candidates.append(text)
        try:
            number = int(text, 16) if text.lower().startswith("0x") else int(text)
        except ValueError:
            continue
        candidates.append(str(number))
        candidates.append(f"0x{number:016X}")
        candidates.append(f"0x0{number:015X}")
    return list(dict.fromkeys(candidates))


def _mod_trait_lookup(config: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    lookup = {}
    groups = config.get("modTrait") or {}
    if isinstance(groups, dict):
        iterable = groups.values()
    else:
        iterable = groups if isinstance(groups, list) else []
    for group in iterable:
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or item.get("guid") or "")
            if item_id:
                lookup[item_id] = item
                try:
                    lookup[str(int(item_id, 16))] = item
                except Exception:
                    pass
    return lookup


def _sort_players(players: Sequence[Dict[str, Any]], config: Dict[str, Any]) -> list[Dict[str, Any]]:
    def weight(player: Dict[str, Any]) -> int:
        role = (_resolve_player_hero(config, player) or {}).get("roleType") or player.get("roleType")
        return {"tank": 1, "dps": 2, "healer": 3, "support": 3}.get(str(role), 99)

    return sorted([player for player in players if isinstance(player, dict)], key=weight)


def _player_name(player: Dict[str, Any]) -> str:
    name = str(player.get("name") or player.get("battletag") or player.get("bnetId") or "Unknown")
    return name.split("#", 1)[0]


def _split_battletag(player: Dict[str, Any]) -> tuple[str, str]:
    name = str(player.get("name") or player.get("battletag") or player.get("bnetId") or "Unknown")
    if "#" in name:
        tag, num = name.split("#", 1)
        return tag, num
    return name, ""


def _fmt_num(value: Any) -> str:
    try:
        return f"{int(round(float(value or 0))):,}"
    except (TypeError, ValueError):
        return str(value or "-")


def _rank_text(rank_info: Any) -> str:
    if not isinstance(rank_info, dict) or not rank_info:
        return "-"
    score = get_rank_score(rank_info)
    tier = get_rank_sub_tier(rank_info)
    if score:
        return f"{score}{tier}"
    return str(tier or "-")


def _role_type(player: Dict[str, Any], hero_info: Dict[str, Any]) -> str:
    return _normalize_role_name(
        player.get("roleType")
        or (player.get("rankInfo") or {}).get("roleType")
        or (player.get("rankInfo") or {}).get("role")
        or hero_info.get("roleType")
        or hero_info.get("role")
        or ""
    )


def _role_label(player: Dict[str, Any], hero_info: Dict[str, Any]) -> str:
    return {
        "tank": "重装",
        "dps": "输出",
        "healer": "支援",
        "open": "开放",
    }.get(_role_type(player, hero_info), "")


def _role_style(role: str) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int], str]:
    styles = {
        "tank": ((76, 157, 255, 220), (185, 225, 255, 255), (255, 255, 255, 255), "重"),
        "dps": ((255, 122, 94, 220), (255, 220, 197, 255), (255, 255, 255, 255), "输"),
        "healer": ((88, 199, 126, 220), (220, 255, 228, 255), (255, 255, 255, 255), "援"),
        "open": ((164, 123, 255, 220), (234, 223, 255, 255), (255, 255, 255, 255), "开"),
    }
    return styles.get(role, ((90, 96, 112, 220), (200, 205, 218, 255), (255, 255, 255, 255), "?"))


def _rank_label(rank_info: Dict[str, Any], *, mode: str) -> str:
    if is_unranked_placeholder(rank_info):
        return rank_name_cn("Unranked")
    score = _safe_int(get_rank_score(rank_info))
    tier = str(get_rank_sub_tier(rank_info) or "").strip()
    rank_name = str(get_rank_name(rank_info) or "").strip()
    if rank_name and mode != "fight":
        rank_name = rank_name_cn(rank_name)
    if rank_name and tier:
        return display_rank_label(f"{rank_name}{tier}")
    if rank_name:
        return display_rank_label(rank_name)
    if score > 0:
        rank_text = _score_to_rank_fight(score) if mode == "fight" else _score_to_rank(score)
        if rank_text != "未定义":
            return rank_text
    if tier:
        return tier
    return ""


def _rank_colors(score: int, mode: str) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    if mode != "fight":
        score = raw_rank_score_to_strength(score) or 0
    if score >= 4500:
        return (164, 45, 255, 230), (248, 219, 255, 255)
    if score >= 4000:
        return (255, 96, 145, 230) if mode == "fight" else (230, 126, 34, 230), (255, 239, 199, 255)
    if score >= 3500:
        return (175, 88, 255, 230), (230, 214, 255, 255)
    if score >= 3000:
        return (82, 178, 255, 230), (222, 241, 255, 255)
    if score >= 2500:
        return (34, 197, 94, 230), (215, 255, 228, 255)
    if score >= 2000:
        return (57, 205, 174, 230), (215, 255, 244, 255)
    if score >= 1500:
        return (255, 196, 70, 230), (255, 245, 207, 255)
    if score >= 1000:
        return (185, 191, 203, 230), (245, 247, 252, 255)
    return (156, 106, 73, 235), (235, 214, 196, 255)


def _score_to_rank(score: int) -> str:
    strength_score = raw_rank_score_to_strength(score)
    return strength_score_to_rank(strength_score, chinese=True) if strength_score is not None else "未定义"


def _score_to_rank_fight(score: int) -> str:
    if score < 0:
        return "未定义"
    if score < 1500:
        idx = int((score - 999) // 100)
        return f"菜鸟{5 - idx}"
    if score < 2000:
        idx = int((score - 1500) // 100)
        return f"新秀{5 - idx}"
    if score < 2500:
        idx = int((score - 2000) // 100)
        return f"斗士{5 - idx}"
    if score < 3000:
        idx = int((score - 2500) // 100)
        return f"精英{5 - idx}"
    if score < 3500:
        idx = int((score - 3000) // 100)
        return f"专家{5 - idx}"
    if score < 4000:
        idx = int((score - 3500) // 100)
        return f"全明星{5 - idx}"
    if score < 4500:
        idx = int((score - 4000) // 100)
        return f"传奇{5 - idx}"
    if score < 5000:
        idx = int((score - 4500) // 100)
        return f"巅峰{5 - idx}"
    return "未定义"


def _short_id(value: Any) -> str:
    text = str(value or "-")
    return text[-6:] if len(text) > 6 else text


def _safe_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _role_label(player: Dict[str, Any], hero_info: Dict[str, Any]) -> str:
    return {
        "tank": "重装",
        "dps": "输出",
        "healer": "支援",
        "open": "开放",
    }.get(_role_type(player, hero_info), "")


def _role_style(role: str) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int], str]:
    styles = {
        "tank": ((76, 157, 255, 220), (185, 225, 255, 255), (255, 255, 255, 255), "重"),
        "dps": ((255, 122, 94, 220), (255, 220, 197, 255), (255, 255, 255, 255), "输"),
        "healer": ((88, 199, 126, 220), (220, 255, 228, 255), (255, 255, 255, 255), "援"),
        "open": ((164, 123, 255, 220), (234, 223, 255, 255), (255, 255, 255, 255), "开"),
    }
    return styles.get(role, ((90, 96, 112, 220), (200, 205, 218, 255), (255, 255, 255, 255), "?"))


def _rank_label(rank_info: Dict[str, Any], *, mode: str) -> str:
    if is_unranked_placeholder(rank_info):
        return rank_name_cn("Unranked")
    score = _safe_int(get_rank_score(rank_info))
    tier = str(get_rank_sub_tier(rank_info) or "").strip()
    rank_name = str(get_rank_name(rank_info) or "").strip()
    if rank_name and mode != "fight":
        rank_name = rank_name_cn(rank_name)
    if rank_name and tier:
        return display_rank_label(f"{rank_name}{tier}")
    if rank_name:
        return display_rank_label(rank_name)
    if score > 0:
        rank_text = _score_to_rank_fight(score) if mode == "fight" else _score_to_rank(score)
        if rank_text != "未定级":
            return rank_text
    if tier:
        return tier
    return ""


def _score_to_rank(score: int) -> str:
    strength_score = raw_rank_score_to_strength(score)
    return strength_score_to_rank(strength_score, chinese=True) if strength_score is not None else "未定级"


def _score_to_rank_fight(score: int) -> str:
    if score < 0:
        return "未定级"
    if score < 1500:
        idx = int((score - 999) // 100)
        return f"菜鸟{5 - idx}"
    if score < 2000:
        idx = int((score - 1500) // 100)
        return f"新秀{5 - idx}"
    if score < 2500:
        idx = int((score - 2000) // 100)
        return f"斗士{5 - idx}"
    if score < 3000:
        idx = int((score - 2500) // 100)
        return f"精英{5 - idx}"
    if score < 3500:
        idx = int((score - 3000) // 100)
        return f"专家{5 - idx}"
    if score < 4000:
        idx = int((score - 3500) // 100)
        return f"全明星{5 - idx}"
    if score < 4500:
        idx = int((score - 4000) // 100)
        return f"传奇{5 - idx}"
    if score < 5000:
        idx = int((score - 4500) // 100)
        return f"巅峰{5 - idx}"
    return "未定级"


def _load_ow_config() -> Dict[str, Any]:
    try:
        return load_query_tool()
    except Exception as exc:
        logging.getLogger("overstats").error("failed to load query_tool config", exc_info=exc, extra={"file_only": True})
        return {}


def _font_resource(name: str, size: int, *, fallback: str | None = None) -> Any:
    return load_font(size, name=name, fallback=fallback)


def _font_chinese(size: int) -> Any:
    return load_font(
        size,
        name="simhei.ttf",
        fallback="GrotaRoundedExtraBold.otf",
        prefer_cjk=True,
    )


def _font(size: int, *, prefer_en: bool = False) -> Any:
    if prefer_en:
        return load_font(size, name="en.ttf", fallback="en2.ttf")
    return load_font(
        size,
        name="simhei.ttf",
        fallback="GrotaRoundedExtraBold.otf",
        prefer_cjk=True,
        extra=("en2.ttf", "en.ttf"),
    )


def _font_en(size: int) -> Any:
    return _font_resource("en.ttf", size, fallback="en2.ttf")


def _font_en_oblique(size: int) -> Any:
    return _font_resource("bignoodletoooblique.ttf", size, fallback="BigNoodleToo.ttf")


def _font_meta(size: int) -> Any:
    return _font_resource("en2.ttf", size, fallback="BigNoodleToo.ttf")


def _font_num(size: int) -> Any:
    return _font_resource("GrotaRoundedExtraBold.otf", size, fallback="en.ttf")


def _font_num_small(size: int) -> Any:
    return _font_resource("GrotaRoundedExtraBold.otf", size, fallback="en.ttf")


def _font_num_display(size: int) -> Any:
    return _font_resource("GrotaRoundedExtraBold.otf", size, fallback="en.ttf")


def _text_width(draw: Any, text: str, font: Any) -> int:
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return int(bbox[2] - bbox[0])
    except Exception:
        return int(draw.textlength(text, font=font))


def _text_size(draw: Any, text: str, font: Any) -> tuple[int, int]:
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])
    except Exception:
        width = _text_width(draw, text, font)
        try:
            _, _, _, height = font.getbbox(text)
            return width, int(height)
        except Exception:
            return width, int(getattr(font, "size", 16))


def _fit_font(
    draw: Any,
    text: str,
    font_factory: Any,
    base_size: int,
    min_size: int,
    max_width: int,
) -> Any:
    text = str(text or "")
    for size in range(max(base_size, min_size), max(min_size - 1, 0), -1):
        font = font_factory(size)
        if _text_width(draw, text, font) <= max_width:
            return font
    return font_factory(max(1, min_size))


def _draw_labeled_value(
    draw: Any,
    x: int,
    y: int,
    label: str,
    value: str,
    label_font: Any,
    value_font: Any,
    *,
    fill: Any,
) -> None:
    label = str(label or "")
    value = str(value or "")
    draw.text((x, y), label, font=label_font, fill=fill)
    draw.text((x + _text_width(draw, label, label_font), y), value, font=value_font, fill=fill)


def _fit_text(draw: Any, text: str, font: Any, max_width: int) -> str:
    text = str(text or "")
    if _text_width(draw, text, font) <= max_width:
        return text
    ellipsis = "..."
    while text and _text_width(draw, text + ellipsis, font) > max_width:
        text = text[:-1]
    return text + ellipsis if text else ellipsis


def _rounded_rect(draw: Any, box: Sequence[int], *, radius: int, fill: tuple[int, int, int, int]) -> None:
    try:
        draw.rounded_rectangle(box, radius=radius, fill=fill)
    except Exception:
        draw.rectangle(box, fill=fill)
