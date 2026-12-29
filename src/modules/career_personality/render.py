"""Render an explainable career profile without assuming any particular player."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..font_resolver import load_font, resolve_resource_dir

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
            self.fit(x + 10, y + 23, str(hero.get("name") or "?")[:2], size - 20, size=24, bold=True)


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
    s.text(300, 40, "守望人格卡", 22, "#D2DFEE", True)
    if data.get("is_demo"):
        s.text(444, 42, "模拟数据", 18, "#AABCD1")
    name = str((data.get("player") or {}).get("display_name") or data.get("display_name") or "玩家")
    s.fit(54, 110, " ".join(name.split()), 500, size=29, color=light, bold=True)
    s.fit(49, 153, p["title"], 536, size=79, color="#FFFFFF", minimum=45, bold=True)
    s.fit(55, 272, p["quote"], 513, size=27, color="#EBF1F8", minimum=19)
    x = 54
    for chip in p.get("chips", []):
        w = round(s.width(chip, 20, True)) + 34
        s.box((x, 350, x + w, 392), "#2B3B54", 8)
        s.text(x + 17, 356, chip, 20, light, True)
        x += w + 12
    if not p.get("chips"):
        s.fit(54, 356, p.get("rule", ""), 505, size=21, color=light)


def _roster(s, data, heroes, y):
    s.box((0, y, WIDTH, y + 157), "#FFFFFF", 0)
    mode = data.get("mode_label") or MODE_NAMES.get(data.get("mode"), "生涯累计")
    s.text(52, y + 24, mode + "  /  生涯累计", 21, MUTED, True)
    s.text(1067, y + 24, f"{_fmt(data['total_hours'])} 小时   ·   {len(heroes)} 位英雄", 21, MUTED, True, "ra")
    for i, hero in enumerate(heroes[:4]):
        x = 52 + 261 * i
        s.portrait(hero, x, y + 62, 70)
        s.fit(x + 84, y + 60, hero["name"], 159, size=24, bold=True)
        s.fit(x + 84, y + 97, _fmt(hero["hours"]) + " h   " + _pct(hero["percent_of_total"]),
              159, size=20, color=MUTED)
    if not heroes:
        s.text(52, y + 77, "所选模式没有有效的正时长记录。", 24, INK)
    return y + 157


def _example(axis, anchor):
    hits = axis["hits"]
    if axis["key"] in ("role", "subrole"):
        names = "、".join(h["hero"] for h in hits[:3])
        return names + (f"等 {len(hits)} 位英雄" if len(hits) > 3 else "") + "  ·  " + _fmt(axis["hours"]) + " 小时"
    main = next(h for h in hits if h["hero"] == anchor)["matches"][0]
    example = f'{anchor} · {main["source"]} → {main["tag"]}'
    for hit in hits:
        for m in hit["matches"]:
            if m["tag"] != main["tag"] and hit["hero"] != anchor:
                other = f'{hit["hero"]} · {m["source"]} → {m["tag"]}'
                if len(example + other) <= 32:
                    return example + "    " + other
    return example + f'    共 {len(hits)} 位英雄匹配' if len(hits) > 1 else example


def _scorecard(s, p, palette, y):
    _, bar, ink = palette
    s.text(52, y + 30, "为什么是这个称号？", 33, INK, True)
    s.text(947, y + 47, "匹配分", 21, MUTED, True, "ra")
    s.text(1067, y + 23, _fmt(p["score"]), 42, ink, True, "ra")
    anchor = p["anchors"][0]
    s.fit(53, y + 86, f"{anchor}四项全中。按英雄时长计算，每位英雄在同一项只计一次。", 1010, size=22, color=MUTED)
    y += 135
    s.box((47, y, 1073, y + 400), "#FFFFFF", 19)
    for i, axis in enumerate(p["evidence"]):
        yy = y + 100 * i
        if i:
            s.line(73, yy, 1046, yy, "#E3E8EF")
        s.text(77, yy + 32, axis["label"], 22, ink, True)
        s.fit(193, yy + 15, " / ".join(axis["matched_tags"]), 535, size=25, bold=True)
        s.fit(193, yy + 55, _example(axis, anchor), 543, size=20, color=MUTED)
        ratio = axis["share_pct"] / 100
        s.box((765, yy + 64, 928, yy + 73), PALE, 4)
        if ratio > 0:
            s.box((765, yy + 64, 765 + 163 * ratio, yy + 73), bar, 4)
        s.text(929, yy + 23, f'{_pct(axis["share_pct"])} × {axis["weight"]}', 22, MUTED, True, "ra")
        s.text(1042, yy + 29, "+" + _fmt(axis["points"]), 26, INK, True, "ra")
    y += 415
    rival = p.get("runner_up")
    if rival:
        label = "同分称号" if rival["tied"] else "第二名"
        s.text(53, y, f'{label}   {rival["title"]}   {_fmt(rival["score"])} 分', 20, MUTED)
    else:
        s.text(53, y, "只有这一种称号满足入选条件", 20, MUTED)
    s.text(1067, y, "命中时长占比 × 权重  ·  同行标签满足其一即可", 19, MUTED, anchor="ra")
    return y + 55


def _extras(s, persona, palette, y):
    bonus, alt = persona.get("bonus"), persona.get("alternate")
    if not bonus and not alt:
        return y
    blocks = []
    if bonus:
        blocks.append((bonus["label"], bonus["title"], bonus["quote"], bonus["summary"], bonus["rule"]))
    if alt:
        hero = alt["excluded_hero"]
        title = ("仍是" if alt["title"] == persona["title"] else "") + alt["title"]
        blocks.append((f"假如不玩{hero}", title, alt["quote"] if title == alt["title"] else "换了英雄，你的偏好依然很鲜明。",
                       f'按剩余 {_fmt(alt["total_hours"])} 小时重算，匹配分 {_fmt(alt["score"])}。',
                       "四项全中  /  " + "、".join(alt["anchors"][:3])))
    width = 503 if len(blocks) > 1 else 1026
    for i, (label, title, quote, summary, rule) in enumerate(blocks):
        x = 47 + i * 523
        dark = bool(bonus) and i == 0
        primary, secondary = ("#FFFFFF", "#C3D0E5") if dark else (INK, MUTED)
        s.box((x, y, x + width, y + 222), NAVY if dark else "#FFFFFF", 19)
        s.fit(x + 27, y + 20, label, width - 54, size=20, bold=True, color=palette[0] if dark else palette[2])
        s.fit(x + 26, y + 54, title, width - 54, size=34, color=primary, bold=True)
        s.fit(x + 27, y + 105, quote, width - 54, size=22, color=primary)
        s.fit(x + 27, y + 149, summary, width - 54, size=18, color=secondary)
        s.fit(x + 27, y + 178, rule, width - 54, size=18, color=secondary)
    return y + 244


def _spotlight(s, hero, palette, y):
    """Show one skill record from the anchor without including it in the score."""
    stat = next((r for r in hero.get("specialties", ()) if r["key"] == hero.get("spotlight_key")), None)
    if not stat:
        return y
    skill = stat["skill"]["name"]
    title = f'{hero["name"]}  /  {skill}'
    evidence = "命中标签  ·  " + "、".join(stat["persona_tags"]) if stat["persona_tags"] else "英雄特色数据"
    if stat.get("event"):
        if stat["persona_tags"]:
            title += "  /  " + stat["persona_tags"][0]
        seconds = stat["event"]["seconds_per_event"]
        duration = f"{_fmt(seconds / 60)} 分钟" if seconds >= 60 else f"{_fmt(seconds)} 秒"
        evidence = f'平均约每 {duration}{stat["event"]["line"]}'
    s.box((47, y, 1073, y + 107), "#FFFFFF", 19)
    s.fit(75, y + 15, title, 319, size=24, bold=True, color=palette[2])
    s.fit(75, y + 56, evidence, 319, size=20, color=MUTED)
    s.line(417, y + 21, 417, y + 86)
    parts = []
    if stat.get("total") is not None:
        parts.append("累计 " + _fmt(stat["total"], 2))
    if stat.get("peak") is not None and not stat.get("peak_caution"):
        parts.append("单场最多 " + _fmt(stat["peak"], 2))
    parts.append("英雄时长 " + _fmt(hero["hours"]) + " 小时")
    s.fit(450, y + 15, f'每 10 分钟{stat["label"]}  {_fmt(stat["per_ten"], 2)}', 593, size=25, bold=True)
    s.fit(450, y + 56, "    ·    ".join(parts), 593, size=20, color=MUTED)
    return y + 128


def _render_card(data):
    """Render an offline PNG from analyze_career output, including pending states."""
    s = _Surface()
    p, heroes = data["persona"], data["heroes"]
    anchor = (p.get("anchors") or [None])[0]
    hero = next((h for h in heroes if h["name"] == anchor), heroes[0] if heroes else {"name": "？"})
    palette = PALETTES.get(hero.get("role"), PALETTES["重装"])
    _header(s, data, p, hero, palette)
    y = _roster(s, data, heroes, 440)
    if p["status"] == "ready":
        y = _scorecard(s, p, palette, y)
        y = _spotlight(s, hero, palette, y)
        y = _extras(s, p, palette, y)
    else:
        y += 24
    f1 = p.get("f1")
    if f1:
        s.text(52, y, f'F1  /  {f1["build"]}    标签覆盖 {_pct(f1["coverage_pct"])} 时长', 18, MUTED)
    s.text(1067, y, "时长按整小时统计  ·  角色偏好不代表实战操作或实力", 18, MUTED, anchor="ra")
    height = y + 56
    return s.image.crop((0, 0, WIDTH * SCALE, height * SCALE)).resize((WIDTH, height), Image.Resampling.LANCZOS)


def render_career_personality(data, *, view=None):
    """Return a compact card, a standalone breakdown or both as one PNG."""
    view = view or data.get("view") or "full"
    if view == "card" or not data.get("combat") or not data.get("heroes"):
        return _render_card(data)
    if (view == "full" and data["persona"]["status"] != "ready" and not data["statistics"]
            and not data["combat"].get("role_radar")
            and not any(h["specialties"] or h["radar_axes"] or h["objective_seconds"] for h in data["heroes"])):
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
