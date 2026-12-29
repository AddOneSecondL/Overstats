"""Render an explainable career profile without assuming any particular player."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..font_resolver import load_font, resolve_resource_dir
from ..stat_icons import draw_stat_icon

WIDTH, SCALE = 1120, 2
BG, NAVY, INK = "#F5F6F8", "#14223A", "#17273E"
MUTED = "#55657B"
PALE = "#E7EDF5"
# light accent, deep accent, dark text accent
PALETTES = {"输出": ("#FFB343", "#FF7829", "#A54E0C"),
            "支援": ("#6EE9CB", "#16BFA7", "#06786C"),
            "重装": ("#88CDFF", "#428EED", "#245EAD")}
MODE_NAMES = {"quick": "快速比赛", "competitive": "竞技比赛",
              "stadium_quick": "角斗领域 · 快速", "stadium_competitive": "角斗领域 · 竞技"}


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _fmt(value, places=1):
    value = _number(value)
    if value is None:
        return "—"
    if places == 0:
        return f"{value:,.0f}"
    return f"{value:,.{places}f}".rstrip("0").rstrip(".")


def _pct(value, places=1):
    return "—" if _number(value) is None else _fmt(value, places) + "%"


def _duration(hours):
    if 0 < hours < 1:
        minutes = int(hours * 60 + 1e-9)
        return f"{minutes} 分钟" if minutes else "不足 1 分钟"
    # Do not round up across the individual and whole-pool eligibility thresholds.
    if 1.95 <= hours < 2 or 4.95 <= hours < 5 or 9.95 <= hours < 10:
        return f"{int(hours)} 小时 {int(hours * 60 + 1e-9) % 60} 分"
    return _fmt(hours) + " 小时"


@lru_cache(maxsize=64)
def _font(size, bold=False):
    # Preserve the prototype's typeface on Windows; the shared resolver supports Linux.
    windows = Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc")
    if windows.exists():
        try:
            return ImageFont.truetype(str(windows), round(size * SCALE))
        except OSError:
            pass
    return load_font(round(size * SCALE), prefer_cjk=True, bold=bold)


@lru_cache(maxsize=1)
def _hero_index():
    try:
        config = json.loads((resolve_resource_dir() / "query_tool.json").read_text("utf-8-sig"))
        return {h["name"]: h for h in config.get("heroList", []) if h.get("name")}
    except (OSError, ValueError, TypeError):
        return {}


def _portrait_image(hero, *, large=False):
    entry = _hero_index().get(str(hero.get("name", "")), {})
    if large:
        return _read_asset(entry.get("ddHeroIcon"))
    urls = [entry.get(key) for key in ("smallIconUrl", "icon", "ddHeroIcon")]
    urls.append(hero.get("icon_url"))
    return _read_asset(*urls)


def _read_asset(*urls):
    resource = resolve_resource_dir()
    for url in urls:
        if not isinstance(url, str) or not url:
            continue
        digest = hashlib.sha256(url.encode()).hexdigest()
        for path in (resource / "query_tool_assets" / "heroes" / (digest[:24] + ".png"),
                     resource / "cache_img" / (digest + ".png")):
            try:
                with Image.open(path) as source:
                    return source.convert("RGBA")
            except (OSError, ValueError):
                continue
    return None


class _Surface:
    def __init__(self, height=1700):
        self.image = Image.new("RGB", (WIDTH * SCALE, height * SCALE), BG)
        self.draw = ImageDraw.Draw(self.image)

    def box(self, rect, color="#FFFFFF", radius=22, outline=None):
        self.draw.rounded_rectangle(tuple(round(v * SCALE) for v in rect), radius=round(radius * SCALE),
                                    fill=color, outline=outline, width=SCALE)

    def text(self, x, y, text, size=24, color=INK, bold=False, anchor=None):
        self.draw.text((round(x * SCALE), round(y * SCALE)), str(text), font=_font(size, bold),
                       fill=color, anchor=anchor)

    def width(self, text, size=24, bold=False):
        return self.draw.textlength(str(text), font=_font(size, bold)) / SCALE

    def fit(self, x, y, text, available, size=24, minimum=15, **kwargs):
        text = " ".join(str(text).splitlines())
        bold = kwargs.get("bold", False)
        if len(text) > 256:
            text = text[:255] + "…"
        while size > minimum and self.width(text, size, bold) > available:
            size -= 1
        if self.width(text, size, bold) > available:
            lo, hi = 0, len(text)
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if self.width(text[:mid] + "…", size, bold) <= available:
                    lo = mid
                else:
                    hi = mid
            text = text[:lo] + "…"
        self.text(x, y, text, size=size, **kwargs)

    def line(self, x1, y1, x2, y2, color=PALE):
        self.draw.line(tuple(round(v * SCALE) for v in (x1, y1, x2, y2)), fill=color, width=SCALE)

    def portrait(self, hero, x, y, size=74):
        part = Image.new("RGBA", (size * SCALE, size * SCALE), "#EDF1F8")
        source = _portrait_image(hero)
        if source is not None:
            source = ImageOps.contain(source, part.size)
            part.alpha_composite(source, ((part.width - source.width) // 2, part.height - source.height))
        mask = Image.new("L", part.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, part.width, part.height), radius=16 * SCALE, fill=255)
        self.image.paste(part, (x * SCALE, y * SCALE), mask)
        if source is None:
            self.fit(x + size / 2, y + size / 2, str(hero.get("name") or "?")[:2], size - 8,
                     size=24, bold=True, anchor="mm")


def _polygon(s, color, *points):
    s.draw.polygon([(round(x * SCALE), round(y * SCALE)) for x, y in points], fill=color)


def _hero_art(s, hero, light, deep):
    # A diagonal field for the cached transparent cutout. Keep the face clear of text.
    _polygon(s, deep, (767, 0), (1120, 0), (1120, 440), (597, 440))
    _polygon(s, light, (780, 0), (1110, 0), (930, 440), (610, 440))
    _polygon(s, light, (744, 0), (752, 0), (582, 440), (574, 440))
    for i in range(6):
        x = 1075 + i * 20
        _polygon(s, light, (x, 0), (x + 6, 0), (x - 170, 440), (x - 176, 440))
    for radius in (181, 195):
        s.draw.ellipse(tuple(c * SCALE for c in (888 - radius, 213 - radius, 888 + radius, 213 + radius)),
                       outline="#F3F6EB", width=SCALE)
    full = _portrait_image(hero, large=True)
    source = full if full is not None else _portrait_image(hero)
    if source is None:
        s.fit(888, 210, hero.get("name", "？"), 310, size=72, bold=True, anchor="mm")
        return
    source = source.crop(source.getbbox())
    limits = (604, 625) if full is not None else (403, 393)
    cut = ImageOps.contain(source, tuple(n * SCALE for n in limits), Image.Resampling.LANCZOS)
    x = max(582 * SCALE, 874 * SCALE - cut.width // 2)
    y = max(16 * SCALE, 440 * SCALE - cut.height)
    cut = cut.crop((0, 0, cut.width, min(cut.height, 440 * SCALE - y)))
    s.image.paste(cut, (x, y), cut)


def _header(s, data, p, hero, palette):
    light, deep, _ = palette
    s.box((0, 0, WIDTH, 440), NAVY, 0)
    _hero_art(s, hero, light, deep)
    for i in range(3):
        x = 54 + i * 14
        _polygon(s, light, (x + 10, 43), (x + 19, 43), (x + 9, 68), (x, 68))
    s.text(107, 36, "OVERSTATS", 27, "#FFFFFF", True)
    pool = data.get("season_pool")
    s.text(300, 40, "赛季人格卡" if pool else "守望人格卡", 22, "#D2DFEE", True)
    if data.get("is_demo"):
        s.text(444, 42, "模拟数据", 18, "#AABCD1")
    name = str(data.get("display_name") or "玩家")
    s.fit(54, 108, " ".join(name.split()), 525, size=31, color=light, bold=True)
    s.fit(49, 152, p["title"], 560, size=83, color="#FFFFFF", minimum=43, bold=True)
    s.fit(55, 274, p["quote"], 525, size=29, color="#EBF1F8", minimum=20)
    if p["status"] != "ready" and not pool:
        if p["status"] == "incomplete_tags":
            s.fit(54, 359, p.get("rule", ""), 507, size=22, color=light)
        return
    role_only = (p.get("playstyle") or {}).get("scope") == "role"
    subtitle = (hero.get("subrole") or "") + (hero.get("role") or "")
    tag = f'{hero["role"]}  /  职责整体' if role_only else f'{hero["name"]}  /  {subtitle}'
    if pool:
        tag = pool["direction"] or "赛季记录"
        if len(pool.get("leading_styles", ())) == 2:
            tag = " + ".join(pool["leading_styles"])
    width = min(302, s.width(tag, 24, True) + 42)
    s.box((54, 351, 54 + width, 401), "#283B54", 8)
    s.fit(74, 358, tag, width - 39, size=24, color=light, bold=True)
    scope = f'{data["mode_label"]}  ·  {_duration(data["total_hours"])}'
    s.fit(80 + width, 360, scope, 500 - width, size=23, color="#D2DFEE")


def _delta(value):
    if abs(value) < .05:
        return "0%"
    return ("+" if value > 0 else "−") + _pct(abs(value))


def _reading_text(reading):
    if reading.get("basis") in ("hero_median", "role_median", "hero_radar_median"):
        return reading["label"], _delta(reading["delta_pct"])
    unit = reading["unit"]
    if unit == "%":
        return reading["label"], _pct(reading["value"])
    value = _fmt(reading["value"], 2)
    return reading["label"], value + " " + unit.split("/")[0]


def _scope(decision):
    first = decision["evidence"][0]
    basis = first.get("basis")
    if decision["scope"] == "role":
        return "较同职责中位数"
    if basis == "hero_median":
        return "较同英雄中位数"
    if basis == "hero_radar_median":
        return "每 10 分钟 · 存活较同英雄中位数"
    if basis == "local_mean":
        return f'本地混合样本 {first["sample_count"]} 条 · 每 10 分钟'
    if decision["key"] == "solo":
        return "每 10 分钟 · 占总消灭"
    if decision["key"] == "finish":
        return "占总消灭 · 每 10 分钟"
    return "每 10 分钟"


def _hero_mark(s, hero, y):
    s.portrait(hero, 54, y - 34, 68)
    s.fit(142, y - 40, hero["name"], 150, size=28, color=INK, bold=True)
    s.fit(143, y + 3, _duration(hero["hours"]), 150, size=22, color=MUTED)


def _personal(value, amount):
    return _fmt(value, 0 if amount and value >= 100 else 2)


def _extra_stat(s, hero, row, left, right, y, ink):
    draw_stat_icon(s.draw, left * SCALE, y * SCALE, 29 * SCALE, row["key"],
                   hero=hero["name"], fill=ink)
    unit = row["unit"].split("/")[0]
    value = _personal(row["value"], unit == "点") + " " + unit
    size = min(s.width(value, 26, True) + 2, (right - left) * .45)
    s.fit(left + 39, y, row["label"], right - left - size - 46, size=25,
          minimum=18, color=MUTED, anchor="lm")
    s.fit(right, y, value, size, size=26, bold=True, anchor="rm")


def _proof_row(s, hero, readings, ink, y, role_only=False, details=()):
    if role_only:
        s.fit(55, y - 22, f'{hero["role"]}  ·  {_fmt(hero["hours"])} 小时', 248, size=26, bold=True)
    else:
        _hero_mark(s, hero, y)
    if readings[0].get("minimum") is not None:
        # The title comes from an observed rate. A lifetime total or a best
        # match next to it would suggest that those were part of the rule.
        r = readings[0]
        readings = [r, {"label": "称号门槛", "value": r["minimum"], "unit": r["unit"]}]
    # Only the solo pattern has two shares. Finishing cards already show
    # their numerator in the neighbouring cell.
    shares = all(r["unit"] == "%" and r.get("numerator") is not None for r in readings)
    width = 784 / len(readings)
    half = 39 if details else 24
    for i, r in enumerate(readings):
        x = 308 + width * i
        left, right = x + 27, x + width - 27
        mid = y - 23 if i < len(details) else y
        s.line(x, y - half, x, y + half, "#D7E1ED")
        label, value = _reading_text(r)
        color = MUTED if r["label"] == "称号门槛" else "#A94F22" if r.get("delta_pct", 0) < 0 else ink
        if shares or r.get("basis") in ("hero_median", "role_median"):
            if shares:
                label = label.removesuffix("占比")
                actual = _fmt(r["numerator"], 2) + " 次"
            else:
                actual = _personal(r["value"], label in ("伤害", "治疗"))
            label_width = 102 if shares else 64
            pct_width = 106 if shares else 129
            s.fit(left, mid, label, label_width, size=27, bold=True, anchor="lm")
            s.fit(right - pct_width - 12, mid - 1, actual, right - left - label_width - pct_width - 24,
                  size=30 if shares else 35, bold=True, anchor="rm")
            s.fit(right, mid - 1, value, pct_width, size=32, color=color, bold=True, anchor="rm")
        else:
            text_width = min(s.width(value, 39, True) + 4, (right - left) * .53)
            s.fit(left, mid, label, right - left - text_width - 8, size=27, minimum=18,
                  color=INK, bold=True, anchor="lm")
            s.fit(right, mid - 1, value, text_width, size=37, color=color, bold=True, anchor="rm")
        if i < len(details):
            _extra_stat(s, hero, details[i], left, right, y + 24, ink)


def _kit_row(s, hero, p, ink, y):
    from .mechanics import display_tag
    _hero_mark(s, hero, y)
    used = set()
    for i, axis in enumerate(p["evidence"][2:4]):
        hit = next(h for h in axis["hits"] if h["hero"] == hero["name"])
        example = hit["matches"][0]
        x = 324 + i * 385
        s.line(x, y - 24, x, y + 24, "#D7E1ED")
        s.fit(x + 34, y - 38, example["source"], 318, size=26, bold=True)
        tag = display_tag(hero, example, exclude=used, alternatives=hit["matches"][1:])
        used.add(tag)
        caption = axis["label"] + ("  /  " + tag if tag else "")
        s.fit(x + 34, y + 2, caption, 318, size=22, color=ink)


def _explanation(s, data, p, palette, y):
    from .explanation import card_line, explain_persona
    story = p.get("explanation") or explain_persona(data)
    decision = p.get("playstyle") or {}
    _, accent, ink = palette
    pool = story["basis"] == "pool"
    scope = "" if pool else _scope(decision)
    basis = None if pool else decision["evidence"][0].get("basis")
    prefix = {"hero_median": "每 10 分钟  ·  ", "role_median": "职责雷达  ·  "}.get(basis, "")
    s.box((0, y, WIDTH, y + 88), "#FFFFFF", 0)
    s.box((55, y + 28, 64, y + 60), accent, 3)
    s.fit(81, y + 43, card_line(story, decision), 950 - s.width(prefix + scope, 23),
          size=31, bold=True, anchor="lm")
    if prefix:
        s.text(1065 - s.width(scope, 23), y + 44, prefix, 23, MUTED, anchor="rm")
    if scope:
        s.text(1065, y + 44, scope, 23, MUTED, anchor="rm")
    y += 88
    by_name = {h["name"]: h for h in data["heroes"]}
    count = max(1, len(story["examples"]))
    end = y + 144 + 102 * (count - 1)
    s.box((0, y, WIDTH, end), "#EFF4FA", 0)
    if pool:
        _kit_row(s, by_name[story["examples"][0]], p, ink, y + 72)
    elif story["basis"] == "role":
        _proof_row(s, decision, decision["evidence"], ink, y + 72, role_only=True)
    else:
        votes = {v["hero"]: v for v in decision["votes"]}
        for i, name in enumerate(story["examples"]):
            if i:
                s.line(54, y + 123, 1065, y + 123, "#D7E1ED")
            readings = decision["evidence"] if name == decision["hero"] else votes[name]["evidence"]
            hero = by_name[name]
            details = story.get("details", {}).get(name, ())
            center = y + (72 if count == 1 else 66 + 114 * i)
            _proof_row(s, hero, readings, ink, center, details=details)
    return end


def _footer(s, data, y):
    s.box((0, y, WIDTH, y + 114), "#EEF2F7", 0)
    picks = data["heroes"][:3]
    for i, hero in enumerate(picks):
        s.portrait(hero, 54 + 66 * i, y + 28, 59)
    if picks:
        s.fit(67 + 66 * len(picks), y + 40, "、".join(h["name"] for h in picks),
              428, size=25, bold=True)
    else:
        s.text(55, y + 40, "暂无英雄记录", 24, MUTED)
    mode = data.get("mode_label") or MODE_NAMES.get(data.get("mode"), "生涯累计")
    s.fit(1065, y + 40, f"{mode}    /    {_fmt(data['total_hours'])} 小时", 348,
          size=24, color=MUTED, bold=True, anchor="ra")
    return y + 114


def _render_card(data):
    """Connect the title to its most informative one or two examples."""
    p, heroes = data["persona"], data["heroes"]
    cover = p.get("cover_hero") or (p.get("anchors") or [None])[0]
    hero = next((h for h in heroes if h["name"] == cover), heroes[0] if heroes else {"name": "？"})
    palette = PALETTES.get(hero.get("role"), PALETTES["重装"])
    if data.get("season_pool") and heroes:
        from .season_render import render_season_card
        return render_season_card(data, hero, palette)
    s = _Surface(height=774)
    _header(s, data, p, hero, palette)
    y = 440
    if p["status"] == "ready":
        y = _explanation(s, data, p, palette, y)
    else:
        y = _footer(s, data, y)
    return s.image.resize((WIDTH, y), Image.Resampling.LANCZOS, box=(0, 0, WIDTH * SCALE, y * SCALE))


def render_career_personality(data, *, view=None):
    """The concise card is the default. Drill-downs must be explicitly requested."""
    view = view or data.get("view") or ("detail" if data.get("combat", {}).get("pinned") else "card")
    if view == "card" or not data.get("combat") or not data.get("heroes"):
        return _render_card(data)
    from .detail_render import render_detail
    detail = render_detail(data)
    if detail is None:
        return _render_card(data)
    if view == "detail":
        return detail
    card = _render_card(data)
    combined = Image.new("RGB", (WIDTH, card.height + detail.height), BG)
    combined.paste(card)
    combined.paste(detail, (0, card.height))
    return combined
