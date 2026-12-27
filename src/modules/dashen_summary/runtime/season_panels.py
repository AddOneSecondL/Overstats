"""Season panels derived only from already-fetched match summaries."""
from collections import Counter, defaultdict
import datetime
import math
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
from pypinyin import lazy_pinyin

if __package__:
    from ...stat_icons import draw_stat_icon
    from ....constants.rank_queues import ROLE_LABELS, normalize_rank_role, ranked_queue_guid
else:
    from src.modules.stat_icons import draw_stat_icon
    from src.constants.rank_queues import ROLE_LABELS, normalize_rank_role, ranked_queue_guid

try:
    from ...map_modes import draw_map_mode_icon
    from .summary_style import RADIUS_CHIP, RADIUS_TILE, mix, tinted, with_alpha
    from .summary_typography import smooth_mask
except ImportError:  # loaded as a bare file (tests of build_season_data); drawing is unavailable then
    draw_map_mode_icon = smooth_mask = mix = tinted = with_alpha = None
    RADIUS_CHIP, RADIUS_TILE = 6, 10


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


MATCH_MODE_LABELS = {
    "leisure": "快速", "leisurepreset": "快速", "leisureopen": "快速开放",
    "leisurev6": "快速6V6", "leisure6v6": "快速6V6",
    "sport": "竞技", "sportpreset": "竞技预设", "sportopen": "竞技开放",
    "sportv6": "竞技6V6", "sport6v6": "竞技6V6",
    "quickfight": "角斗快速", "leisurefight": "角斗快速", "sportfight": "角斗竞技",
    "sportopenv6": "竞技6V6开放", "sportv6open": "竞技6V6开放",
    "sportopen6v6": "竞技6V6开放", "sport6v6open": "竞技6V6开放",
    "leisureopenv6": "快速6V6开放", "leisurev6open": "快速6V6开放",
    "leisureopen6v6": "快速6V6开放", "leisure6v6open": "快速6V6开放",
}
UNSCOPED_OPEN_MODES = {"open", "openqueue", "开放", "开放职责"}
RANKED_MODE_LABELS = {"open": "竞技开放", "preset": "竞技预设", "stadium": "角斗竞技"}


def mode_label(match):
    raw = str(match.get("gameMode") or match.get("game_mode") or "").strip().casefold()
    scope = str(match.get("_seasonSummaryMode") or "").strip().casefold()
    queue = ranked_queue_guid(match.get("rulesetQueueGuid") or match.get("ruleset_queue_guid"))
    if raw in {"sportv6", "sport6v6"} and queue == "open":
        return "竞技6V6开放"
    if raw in MATCH_MODE_LABELS and raw not in {"sport", "leisure"}:
        return MATCH_MODE_LABELS[raw]
    if queue and (raw in {"", "sport"} or (queue == "open" and raw in UNSCOPED_OPEN_MODES)):
        return RANKED_MODE_LABELS[queue]
    if raw in UNSCOPED_OPEN_MODES:
        if str(match.get("instanceType") or "").strip().upper() == "IT_RANKED":
            return "竞技开放"
        return {"sport": "竞技开放", "leisure": "快速开放"}.get(scope, "开放职责")
    return MATCH_MODE_LABELS.get(raw or scope, "模式未识别")


def competitive(match):
    return mode_label(match) in {"竞技预设", "竞技开放"}


def build_season_data(matches, period, map_mode, rank_score, canonical=lambda x: str(x or ""), *,
                      hero_catalog=(), used_heroes=()):
    unique = {}
    for m in matches:
        key = str(m.get("matchId") or "")
        if key:
            unique.setdefault(key, m)
    rows = list(unique.values())
    period_ids = {str(m.get("matchId") or "") for m in period}
    current = [m for m in rows if str(m.get("matchId")) in period_ids]
    modes = Counter(mode_label(m) for m in rows)
    maps = Counter(str(m["mapGuid"]) for m in rows if m.get("mapGuid"))
    heroes = Counter(canonical(m["heroGuid"]) for m in rows if m.get("heroGuid"))
    catalog = {canonical(hero) for hero in hero_catalog if hero}
    observed_heroes = set(heroes)
    observed_heroes.update(canonical(hero) for hero in used_heroes if hero)
    played_heroes = catalog & observed_heroes
    map_modes = Counter(map_mode(m.get("mapGuid")) or "未知地图" for m in rows)
    metrics = []
    for label, field in [("击杀", "kill"), ("伤害", "heroDamage"), ("治疗", "cure"), ("阻挡", "resistDamage")]:
        values = [number(m.get(field)) for m in rows]
        recent = [number(m.get(field)) for m in current]
        total = sum(v for v in values if v is not None) if any(v is not None for v in values) else None
        delta = total - sum(v for v in recent if v is not None) if total is not None and all(v is not None for v in recent) else None
        metrics.append((label, total, delta, sum(v is not None for v in values), len(rows)))
    def kda(items):
        valid = [m for m in items if all(number(m.get(f)) is not None for f in ("kill", "assist", "death"))]
        if not valid:
            return None, 0
        return (sum(float(m["kill"])+float(m["assist"]) for m in valid) / max(1, sum(float(m["death"]) for m in valid))), len(valid)
    full_kda, covered = kda(rows)
    recent_kda, _ = kda(current)
    metrics.insert(1, ("KDA", full_kda, full_kda-recent_kda if full_kda is not None and recent_kda is not None else None, covered, len(rows)))
    trends = defaultdict(list)
    rank_results = defaultdict(list)
    for m in sorted(rows, key=lambda m: number(m.get("beginTs")) or 0):
        if not competitive(m):
            continue
        score = rank_score(m.get("rankInfo"))
        ts = number(m.get("beginTs"))
        if score is None or not ts or ts <= 0:
            continue
        role = normalize_rank_role(m.get("roleType"))
        queue = "开放" if mode_label(m) == "竞技开放" else ROLE_LABELS.get(role, "未分类")
        trends[queue].append((ts, score))
        rank_results[queue].append(m.get("matchRet"))
    period_ts = [ts for ts in (number(m.get("beginTs")) for m in period) if ts and ts > 0]
    return {"total":len(rows), "modes":modes.most_common(), "map_modes":map_modes.most_common(),
            "map_count":len(maps), "used_hero_count":len(played_heroes), "hero_catalog_count":len(catalog),
            "played_heroes":played_heroes,
            "maps":maps.most_common(3), "heroes":heroes.most_common(3), "metrics":metrics,
            "show_trend":any(competitive(m) for m in period), "trends":dict(trends),
            "estimated_trends":{q: estimate_rank_progress(v, rank_results[q]) for q, v in trends.items()},
            "period_start":min(period_ts) if period_ts else None, "period_end":max(period_ts) if period_ts else None}


def season_chart_matches(matches):
    """Keep the match-list fields used by the season weather and activity charts."""
    rows = {}
    for match in matches:
        key = str(match.get("matchId") or "")
        timestamp = number(match.get("beginTs"))
        if not key or key in rows or not timestamp or timestamp < 10**11:
            continue
        try:
            datetime.datetime.fromtimestamp(timestamp / 1000)
        except (OverflowError, OSError, ValueError):
            continue
        result = number(match.get("matchRet"))
        rows[key] = {
            "matchId": key,
            "beginTs": timestamp,
            "matchRet": result if result in {-1, 0, 1} else None,
            "gameTimeSec": number(match.get("gameTimeSec")),
        }
    return list(rows.values())


# ---------------------------------------------------------------- highlights

def season_glow(canvas, box, colors, radius, spread=9, strength=150):
    """Soft blue halo behind a portrait or tile marking a season favourite."""
    x1, y1, x2, y2 = [int(v) for v in box]
    width, height = x2 - x1, y2 - y1
    size = (width + spread * 2, height + spread * 2)
    mask = Image.new("L", size, 0)
    mask.paste(smooth_mask(width, height, radius), (spread, spread))
    mask = mask.filter(ImageFilter.GaussianBlur(spread / 2)).point(lambda v: v * strength // 255)
    canvas.paste(Image.new("RGBA", size, (*colors.INFO[:3], 255)), (x1 - spread, y1 - spread), mask)


def season_map_wash(canvas, box, colors, radius):
    """Diffused blue light rising from the left of a map row, fading out before the numbers."""
    x1, y1, x2, y2 = [int(v) for v in box]
    width, height = x2 - x1, y2 - y1
    if width <= 0 or height <= 0:
        return
    peak = 120 if colors.NAME == "night" else 84
    fade = Image.new("L", (width, 1))
    reach = max(1, int(width * .62))
    fade.putdata([int(peak * max(0.0, 1 - x / reach) ** 1.6) for x in range(width)])
    fade = fade.resize((width, height))
    # Brighter through the middle of the row, so it reads as light rather than a fill.
    rows = Image.new("L", (1, height))
    rows.putdata([int(255 * (0.55 + 0.45 * math.sin(math.pi * y / max(1, height - 1)))) for y in range(height)])
    alpha = Image.composite(fade, Image.new("L", (width, height), 0), rows.resize((width, height)))
    rounded = smooth_mask(width, height, radius)
    alpha = Image.composite(alpha, Image.new("L", (width, height), 0), rounded)
    canvas.paste(Image.new("RGBA", (width, height), (*colors.INFO[:3], 255)), (x1, y1), alpha)
    ImageDraw.Draw(canvas).rounded_rectangle((x1, y1 + 8, x1 + 3, y2 - 8), radius=2, fill=(*colors.INFO[:3], 255))


def season_chip(draw, x, center_y, place, font, colors, size=13):
    """Pill in the style of the medal chips: 赛季#1. Returns its right edge."""
    label = f"赛季#{place}"
    chip_font = font(size, bold=True)
    text_w = draw.textlength(label, font=chip_font)
    height = size + 7
    draw.rounded_rectangle((x, center_y - height / 2, x + text_w + 14, center_y + height / 2),
                           radius=RADIUS_CHIP, fill=tinted(colors.INFO, .3))
    draw.text((x + 7, center_y), label, font=chip_font, fill=colors.INFO, anchor="lm")
    return x + text_w + 14


# ---------------------------------------------------------------- season statistics

MODE_COLOR_KEYS = {
    "快速": "INFO", "快速开放": "INFO", "快速6V6": "INFO",
    "竞技": "ACCENT", "竞技预设": "ACCENT", "竞技开放": "DRAW", "竞技6V6": "ACCENT",
    "角斗快速": "WIN", "角斗竞技": "LOSS",
}


def _mode_colors(modes, colors):
    """Fixed hue per queue family; repeats within a family step lighter."""
    seen = Counter()
    result = []
    for label, _ in modes:
        key = MODE_COLOR_KEYS.get(label, "MUTED")
        base = getattr(colors, key)
        result.append(mix(base, colors.SURFACE[:3], max(.3, 1 - .25 * seen[key])) if seen[key] else base)
        seen[key] += 1
    return result


def _donut(canvas, center, outer, inner, parts, colors, gap_deg=1.6, scale=4):
    """Anti-aliased donut: each slice is cut at 4x and reduced."""
    cx, cy = center
    size = outer * 2 * scale
    total = sum(count for count, _ in parts)
    if total <= 0:
        parts = [(1, colors.HAIRLINE)]
        total = 1
    start = -90.0
    for count, color in parts:
        sweep = 360.0 * count / total
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        gap = gap_deg if len(parts) > 1 and sweep > gap_deg * 2 else 0
        md.pieslice((0, 0, size - 1, size - 1), start + gap / 2, start + sweep - gap / 2, fill=255)
        hole = (outer - inner) * scale
        md.ellipse((hole, hole, size - 1 - hole, size - 1 - hole), fill=0)
        mask = mask.resize((outer * 2, outer * 2), Image.LANCZOS)
        canvas.paste(Image.new("RGBA", mask.size, (*color[:3], 255)), (cx - outer, cy - outer), mask)
        start += sweep


def compact(value, signed=False, kda=False):
    if value is None:return "—"
    sign="+" if signed and value>0 else ""
    if kda:return f"{value:+.2f}" if signed else f"{value:.2f}"
    return sign+(f"{value/10000:.1f}万" if abs(value)>=10000 else f"{value:,.0f}")


def season_panel_height():
    return 212


def draw_season_panel(canvas, draw, data, box, font, colors, map_name, fit, *, compare_period=True):
    x, y, right, bottom = [int(v) for v in box]
    total = data["total"]
    divider_top, divider_bottom = y + 2, bottom - 4

    # --- game modes: donut with the season total inside, legend beside it
    modes = data["modes"]
    mode_colors = _mode_colors(modes, colors)
    radius, ring = 78, 22
    cx, cy = x + radius + 2, y + 4 + radius
    _donut(canvas, (cx, cy), radius, radius - ring, [(count, color) for (_, count), color in zip(modes, mode_colors)], colors)
    draw.text((cx, cy - 6), f"{total:,}", font=font(30, bold=True), fill=colors.INK, anchor="mm")
    draw.text((cx, cy + 20), "赛季场次", font=font(13), fill=colors.MUTED, anchor="mm")
    legend_x, legend_right = x + radius * 2 + 26, x + 384
    pitch = min(25, 184 / max(1, len(modes)))
    legend_top = cy - pitch * len(modes) / 2 + pitch / 2
    for idx, ((label, count), color) in enumerate(zip(modes, mode_colors)):
        row_y = legend_top + idx * pitch
        draw.rounded_rectangle((legend_x, row_y - 5, legend_x + 10, row_y + 5), radius=3, fill=color)
        draw.text((legend_x + 18, row_y), label, font=font(14), fill=colors.TEXT, anchor="lm")
        draw.text((legend_right - 52, row_y), f"{count}", font=font(14, bold=True), fill=colors.INK, anchor="rm")
        draw.text((legend_right, row_y), f"{count / max(1, total):.0%}", font=font(13), fill=colors.MUTED, anchor="rm")
    zone_b = x + 414
    draw.line((zone_b - 16, divider_top, zone_b - 16, divider_bottom), fill=colors.HAIRLINE, width=1)

    # --- maps: gameplay-mode split as one stacked bar, then the three season favourites
    zone_b_right = x + 858
    width_b = zone_b_right - zone_b
    draw.text((zone_b, y + 8), "地图玩法", font=font(14, bold=True), fill=colors.MUTED, anchor="lm")
    map_modes = [(label, count) for label, count in data["map_modes"] if count > 0]
    bar_y = y + 26
    bar_total = sum(count for _, count in map_modes) or 1
    shades = [mix(colors.INFO, colors.SURFACE[:3], max(.3, 1 - step * .17)) for step in range(len(map_modes))]
    cursor = zone_b
    for idx, ((label, count), shade) in enumerate(zip(map_modes, shades)):
        seg_w = width_b * count / bar_total
        end = zone_b + width_b if idx == len(map_modes) - 1 else cursor + seg_w
        if end - cursor >= 2:
            draw.rounded_rectangle((cursor, bar_y, end - 2, bar_y + 9), radius=3, fill=shade)
        cursor = end
    if not map_modes:
        draw.rounded_rectangle((zone_b, bar_y, zone_b_right, bar_y + 9), radius=3, fill=colors.HAIRLINE)
    # Eight known/unknown map modes fit without dropping a third legend row.
    for idx, ((label, count), shade) in enumerate(zip(map_modes, shades)):
        col, row = idx % 4, idx // 4
        lx = zone_b + col * width_b / 4
        legend_y = bar_y + 24 + row * 21
        draw.rounded_rectangle((lx, legend_y - 4, lx + 6, legend_y + 4), radius=2, fill=shade)
        text = f"{label} {count}"
        draw.text((lx + 11, legend_y), fit(draw, text, font(11), width_b/4-15),
                  font=font(11), fill=colors.MUTED, anchor="lm")
    favourites_y = y + 104
    draw.text((zone_b, favourites_y - 14), "赛季常用地图", font=font(14, bold=True), fill=colors.MUTED, anchor="lm")
    draw.text((zone_b_right, favourites_y - 14), f'本赛季共游玩了 {data["map_count"]} 张地图',
              font=font(13), fill=colors.TEXT, anchor="rm")
    for idx, (guid, count) in enumerate(data["maps"]):
        row_y = favourites_y + 6 + idx * 32
        share = count / max(1, total)
        draw.rounded_rectangle((zone_b, row_y, zone_b_right, row_y + 26), radius=RADIUS_TILE - 2, fill=with_alpha(colors.INFO, 22))
        draw.rounded_rectangle((zone_b, row_y, zone_b + max(10, (width_b) * share), row_y + 26), radius=RADIUS_TILE - 2, fill=with_alpha(colors.INFO, 46))
        mid = row_y + 13
        draw.text((zone_b + 12, mid), f"{idx + 1}", font=font(14, bold=True), fill=colors.INFO, anchor="mm")
        name_x = zone_b + 26
        if draw_map_mode_icon(canvas, guid, name_x, mid - 9, 18, color=colors.TEXT):
            name_x += 24
        draw.text((name_x, mid), fit(draw, map_name(guid), font(14, bold=True), zone_b_right - name_x - 130), font=font(14, bold=True), fill=colors.INK, anchor="lm")
        draw.text((zone_b_right - 66, mid), f"{count}场", font=font(13), fill=colors.TEXT, anchor="rm")
        draw.text((zone_b_right - 10, mid), f"{share:.1%}", font=font(14, bold=True), fill=colors.INFO, anchor="rm")
    if not data["maps"]:
        draw.text((zone_b, favourites_y + 18), "暂无地图数据", font=font(14), fill=colors.FAINT, anchor="lm")
    zone_c = zone_b_right + 32
    draw.line((zone_c - 16, divider_top, zone_c - 16, divider_bottom), fill=colors.HAIRLINE, width=1)

    # --- season totals, laid out like the 总体数据 tiles
    draw.text((zone_c, y + 8), "赛季累计", font=font(14, bold=True), fill=colors.MUTED, anchor="lm")
    if compare_period:
        draw.text((right, y + 8), "括号内为赛季减本期", font=font(12), fill=colors.FAINT, anchor="rm")
    metrics = data["metrics"]
    cell_w = (right - zone_c) / 3
    partial = False
    for idx, (label, value, delta, covered, count) in enumerate(metrics[:6]):
        col, row = idx % 3, idx // 3
        cell_x = zone_c + col * cell_w
        cell_y = y + 30 + row * 86
        is_kda = label == "KDA"
        partial |= covered < count
        draw_stat_icon(draw, cell_x, cell_y+8, 16, label)
        draw.text((cell_x+21, cell_y), label + ("*" if covered < count else ""), font=font(14), fill=colors.MUTED)
        value_text = compact(value, kda=is_kda)
        draw.text((cell_x, cell_y + 22), value_text, font=fit_font(draw, value_text, font, cell_w - 12, 26, 17), fill=colors.INK)
        if compare_period:
            delta_text = "(" + compact(delta, signed=is_kda, kda=is_kda) + ")"
            delta_color = colors.FAINT
            if is_kda and delta is not None and abs(delta) >= .005:
                delta_color = colors.WIN if delta > 0 else colors.LOSS
            draw.text((cell_x, cell_y + 56), delta_text, font=font(12, bold=is_kda), fill=delta_color)
    if data["hero_catalog_count"]:
        cell_x, cell_y = zone_c + 2 * cell_w, y + 116
        coverage = f'{data["used_hero_count"]}/{data["hero_catalog_count"]}'
        draw.text((cell_x, cell_y), "使用英雄数", font=font(14), fill=colors.MUTED)
        draw.text((cell_x, cell_y + 22), coverage,
                  font=fit_font(draw, coverage, font, cell_w - 12, 26, 17), fill=colors.INK)
    if partial:
        draw.text((right, bottom - 2), "* 部分对局缺少该项数据", font=font(11), fill=colors.FAINT, anchor="rd")


HERO_ROSTER_ROLES = (("Tank", "重装"), ("Damage", "输出"), ("Support", "支援"))
HERO_ROSTER_TILE = 30
HERO_ROSTER_GAP = 4
HERO_ROSTER_COLUMN_GAP = 18
HERO_ROSTER_TOP = 30


def season_hero_columns(hero_catalog, role_for_hero, width):
    groups = {role: [] for role, _ in HERO_ROSTER_ROLES}
    for hero, meta in hero_catalog.items():
        role = role_for_hero(hero)
        if role in groups:
            name = meta.get("name") or "?"
            groups[role].append((hero, name))

    def pinyin_key(item):
        name = item[1].casefold()
        letters = "".join(lazy_pinyin(name))
        return "".join(character for character in letters if character.isalnum()), name

    column_width = (width - 2 * HERO_ROSTER_COLUMN_GAP) // 3
    pitch = HERO_ROSTER_TILE + HERO_ROSTER_GAP
    capacity = max(1, (column_width + HERO_ROSTER_GAP) // pitch)
    columns = []
    for role, label in HERO_ROSTER_ROLES:
        ordered = sorted(groups[role], key=pinyin_key)
        row_count = max(1, math.ceil(len(ordered) / capacity))
        per_row = max(1, math.ceil(len(ordered) / row_count))
        rows = [ordered[index:index + per_row] for index in range(0, len(ordered), per_row)]
        columns.append((label, rows))
    return columns


def season_hero_height(columns):
    rows = max((len(rows) for _, rows in columns), default=0)
    return HERO_ROSTER_TOP + (HERO_ROSTER_TILE + HERO_ROSTER_GAP) * rows - HERO_ROSTER_GAP if rows else 0


def draw_season_hero_tile(canvas, draw, x, y, size, name, image, font, colors, *, active=True, border=None):
    box = (x, y, x + size - 1, y + size - 1)
    if border is None:
        border = colors.ROSTER_PLAYED if active else (138, 138, 138)
    draw.rounded_rectangle(box, radius=RADIUS_CHIP, fill=colors.SURFACE_RAISED)
    if image is None:
        draw.text((x + size / 2, y + size / 2), name[:1],
                  font=font(13, bold=True), fill=colors.MUTED, anchor="mm")
    else:
        portrait = ImageOps.fit(image.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
        alpha = portrait.getchannel("A")
        if not active:
            gray = ImageOps.grayscale(portrait)
            portrait = Image.merge("RGBA", (gray, gray, gray, alpha))
        canvas.paste(portrait, (x, y), ImageChops.multiply(alpha, smooth_mask(size, size, RADIUS_CHIP)))
    draw.rounded_rectangle(box, radius=RADIUS_CHIP, outline=border, width=2 if active else 1)


def draw_season_heroes(canvas, draw, columns, portraits, played, x, y, width, font, colors):
    size = HERO_ROSTER_TILE
    pitch = size + HERO_ROSTER_GAP
    column_width = (width - 2 * HERO_ROSTER_COLUMN_GAP) // 3
    height = season_hero_height(columns)
    draw.line((x, y, x + width, y), fill=colors.HAIRLINE, width=1)
    for column, (label, rows) in enumerate(columns):
        column_x = x + column * (column_width + HERO_ROSTER_COLUMN_GAP)
        if column:
            divider = column_x - HERO_ROSTER_COLUMN_GAP // 2
            draw.line((divider, y + 10, divider, y + height - 1), fill=colors.HAIRLINE, width=1)
        draw.text((column_x, y + 15), label, font=font(14, bold=True), fill=colors.MUTED, anchor="lm")
        for row, heroes in enumerate(rows):
            for index, (hero, name) in enumerate(heroes):
                left = column_x + index * pitch
                top = y + HERO_ROSTER_TOP + row * pitch
                draw_season_hero_tile(
                    canvas, draw, left, top, size, name, portraits.get(hero), font, colors, active=hero in played,
                )


def fit_font(draw, text, font, width, largest, smallest):
    for size in range(largest, smallest - 1, -1):
        candidate = font(size, bold=True)
        if draw.textlength(text, font=candidate) <= width:
            return candidate
    return font(smallest, bold=True)


# ---------------------------------------------------------------- competitive rank trend

QUEUE_ORDER = ("重装", "输出", "支援", "开放", "未分类")
RANK_STEP = 500
RANK_BASE = 500


def estimate_rank_progress(rows, results):
    """Infer post-match progress on a 5-point grid, anchored to observed divisions.

    Minimize departure from +/-20 per match across the whole history. A hidden
    negative balance is allowed for one loss before demotion; the next win
    repays it and the next loss carries it into the lower division. Actual
    division observations take priority when calibration/omitted games conflict.
    Unknown results start a new inference segment, never count as losses.
    """
    if not rows:
        return []
    segments, start = [], 0
    for i in range(1, len(rows)):
        if number(results[i]) not in (-1, 0, 1, 2):
            segments.append((start, i))
            start = i
    segments.append((start, len(rows)))
    output = []
    for start, stop in segments:
        states, costs, parents = [], [], []
        for i in range(start, stop):
            base = rows[i][1]
            result = number(results[i])
            # Preserve supplied fractional/continuous scores exactly.
            candidates = [base] if base % 100 else [base + n for n in range(0, 100, 5)]
            if i > start and result in (-1, 0, 2) and base == rows[i-1][1] and base > RANK_BASE:
                candidates = [base + n for n in range(-20, 0, 5)] + candidates
            if i == start:
                states = candidates
                costs = [((v-base-50)/100)**2 for v in states]
                parents.append((states, [-1]*len(states)))
                continue
            expected = 20 if result == 1 else -20 if result in (-1, 2) else 0
            next_costs, links = [], []
            previous_base = rows[i-1][1]
            for value in candidates:
                options = []
                for j, previous in enumerate(states):
                    if value < base:
                        # Only a first boundary-crossing loss can use protection.
                        if result == 0:
                            if previous >= previous_base or value != previous:
                                continue
                        elif previous < previous_base or value != previous - 20:
                            continue
                    if previous < previous_base and result in (-1, 2) and base >= previous_base:
                        continue
                    error = (value - previous - expected) / 20
                    # A normal demotion must consume existing protection debt.
                    # Keep exceptional observed jumps possible, with a correction cost.
                    correction = 25 if base < previous_base and previous >= previous_base else 0
                    options.append((costs[j] + error*error + correction, j))
                cost, parent = min(options, default=(float("inf"), 0))
                next_costs.append(cost)
                links.append(parent)
            states, costs = candidates, next_costs
            parents.append((states, links))
        index = min(range(len(costs)), key=costs.__getitem__)
        values = []
        for candidates, links in reversed(parents):
            values.append(candidates[index])
            index = links[index]
        output.extend((rows[i][0], value) for i, value in zip(range(start, stop), reversed(values)))
    return output


def rank_panel_height():
    return 236


def _queue_color(queue, colors):
    roles = colors.ROLE_COLORS
    return {"重装": roles.get("Tank"), "输出": roles.get("Damage"), "支援": roles.get("Support"), "开放": colors.ACCENT}.get(queue) or colors.MUTED


def draw_rank_panel(draw, data, box, font, colors, rank_label):
    x, y, right, bottom = [int(v) for v in box]
    series = {queue: rows for queue, rows in data["trends"].items() if rows}
    if not series:
        draw.text((x, y + 40), "本期有竞技比赛，但赛季内暂无可用的段位记录。", font=font(15), fill=colors.MUTED)
        return
    queues = sorted(series, key=lambda q: QUEUE_ORDER.index(q) if q in QUEUE_ORDER else len(QUEUE_ORDER))

    # Legend: queue, current rank and the season change, one chip each.
    lx = x
    legend_row = 0
    for queue in queues:
        rows = series[queue]
        color = _queue_color(queue, colors)
        first, last = rows[0][1], rows[-1][1]
        change = last - first
        current = rank_label(last, chinese=True)
        change_text = f"{change:+.0f}" if change else "±0"
        required = (20 + draw.textlength(queue, font=font(14, bold=True)) + 8
                    + draw.textlength(current, font=font(14)) + 6
                    + draw.textlength(change_text, font=font(13, bold=True)) + 30)
        if lx > x and lx + required > right - 175:
            lx = x
            legend_row += 1
        ly = y + legend_row * 24
        draw.rounded_rectangle((lx, ly + 2, lx + 12, ly + 14), radius=3, fill=color)
        lx += 20
        draw.text((lx, ly + 8), queue, font=font(14, bold=True), fill=colors.INK, anchor="lm")
        lx += draw.textlength(queue, font=font(14, bold=True)) + 8
        current = rank_label(last, chinese=True)
        draw.text((lx, ly + 8), current, font=font(14), fill=colors.TEXT, anchor="lm")
        lx += draw.textlength(current, font=font(14)) + 6
        change_text = f"{change:+.0f}" if change else "±0"
        change_color = colors.WIN if change > 0 else colors.LOSS if change < 0 else colors.MUTED
        draw.text((lx, ly + 8), change_text, font=font(13, bold=True), fill=change_color, anchor="lm")
        lx += draw.textlength(change_text, font=font(13, bold=True)) + 30
    draw.text((right, y + 8), f"{sum(len(rows) for rows in series.values())} 场有段位记录", font=font(12), fill=colors.FAINT, anchor="rm")

    plotted = {q: data.get("estimated_trends", {}).get(q) or rows for q, rows in series.items()}
    matches = [(ts, queue, score) for queue in queues for ts, score in plotted[queue]]
    matches.sort(key=lambda match: match[0])
    low = min(score for _, _, score in matches)
    high = max(score for _, _, score in matches)
    # Pad to whole divisions and show at least one tier, so small swings are not exaggerated.
    low = max(RANK_BASE, (low - 60) // 100 * 100)
    high = -(-(high + 60) // 100) * 100
    if high - low < 400:
        mid = (high + low) / 2
        low, high = max(RANK_BASE, int(mid - 200) // 100 * 100), int(mid + 200 + 99) // 100 * 100
    left, plot_right = x + 64, right - 8
    top, end = y + 38 + legend_row * 24, bottom - 24
    last_index = len(matches) - 1
    match_width = (plot_right - left) / max(1, last_index)

    def px(index):
        return left + index * match_width

    def py(score):
        return end - (score - low) / max(1, high - low) * (end - top)

    # The reporting period, as a quiet band.
    p0, p1 = data.get("period_start"), data.get("period_end")
    period_indices = []
    if p0 is not None and p1 is not None:
        period_indices = [index for index, (ts, _, _) in enumerate(matches) if p0 <= ts <= p1]
    if period_indices:
        band_left = max(left, px(period_indices[0]) - 4)
        band_right = min(plot_right, px(period_indices[-1]) + 4)
        if band_right - band_left < 10:
            band_left = max(left, band_right - 10)
            band_right = min(plot_right, max(band_right, band_left + 10))
        draw.rounded_rectangle((band_left, top - 4, band_right, end), radius=RADIUS_CHIP, fill=with_alpha(colors.INFO, 26))
        draw.text(((band_left + band_right) / 2, top - 4), "本期", font=font(11, bold=True), fill=colors.INFO, anchor="md")

    # Tier boundaries carry the rank colours; divisions stay as faint guides.
    for score in range(int(low // 100 * 100), int(high) + 1, 100):
        if score < low:
            continue
        yy = py(score)
        if (score - RANK_BASE) % RANK_STEP == 0:
            tier = max(0, min(len(colors.RANK_COLORS) - 1, (score - RANK_BASE) // RANK_STEP))
            tier_color = colors.RANK_COLORS[tier]
            draw.line((left, yy, plot_right, yy), fill=with_alpha(tier_color, 120), width=2)
            draw.text((left - 10, yy), rank_label(score, chinese=True), font=font(12, bold=True), fill=tier_color, anchor="rm")
        else:
            draw.line((left, yy, plot_right, yy), fill=colors.HAIRLINE, width=1)
            if high - low <= 600:
                draw.text((left - 10, yy), rank_label(score, chinese=True), font=font(11), fill=colors.FAINT, anchor="rm")

    idle_gap_ms = 3 * 24 * 60 * 60 * 1000
    lines = defaultdict(list)
    last_played = {}
    for index, (ts, queue, score) in enumerate(matches):
        line = lines[queue]
        match_x = px(index)
        if line and ts - last_played[queue] >= idle_gap_ms:
            # Keep the last rank through the pause, then leave half a slot for the return match.
            line.append((match_x - match_width / 2, line[-1][1]))
        line.append((match_x, py(score)))
        last_played[queue] = ts

    for queue in queues:
        color = _queue_color(queue, colors)
        line = lines[queue]
        if len(line) > 1:
            draw.line(line, fill=with_alpha(colors.SCRIM, 200), width=6, joint="curve")
            draw.line(line, fill=color, width=3, joint="curve")
        sx, sy = line[0]
        draw.ellipse((sx - 4, sy - 4, sx + 4, sy + 4), fill=colors.SURFACE_RAISED, outline=color, width=2)
        ex, ey = line[-1]
        draw.ellipse((ex - 6, ey - 6, ex + 6, ey + 6), fill=colors.SCRIM)
        draw.ellipse((ex - 4, ey - 4, ex + 4, ey + 4), fill=color)

    tick_count = min(5, len(matches))
    date_ticks = {}
    for tick in range(tick_count):
        index = round(last_index * tick / max(1, tick_count - 1))
        date = datetime.datetime.fromtimestamp(matches[index][0] / 1000).strftime("%m/%d")
        # Keep the final date at the right edge unless the full chart is one day.
        if index == last_index and date_ticks.get(date) != 0:
            date_ticks[date] = index
        else:
            date_ticks.setdefault(date, index)
    for date, index in date_ticks.items():
        anchor = "lm" if index == 0 else "rm" if index == last_index else "mm"
        draw.text((px(index), bottom - 8), date, font=font(12), fill=colors.AXIS_TEXT, anchor=anchor)
