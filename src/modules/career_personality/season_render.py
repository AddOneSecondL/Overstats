"""Share card for the complete current-season hero pool."""
from __future__ import annotations

from math import fsum, isclose

from PIL import Image

from .render import (INK, MUTED, WIDTH, _Surface, _duration,
                     _header, _hero_mark, _pct, _reading_text)

COLORS = {
    "机动切入": "#2776D8", "控场保护": "#068472", "正面推进": "#BD5D16",
    "远程消耗": "#8054C2", "阵地封锁": "#BC4965", "团队增援": "#0687AD",
    "其他": "#8294AC", "未归类": "#8294AC",
}
ROWS_TOP = 680


def _percent(value):
    if isclose(value, 100, abs_tol=1e-10, rel_tol=0):
        return "100%"
    if 0 < value < .1:
        return "<0.1%"
    if 99.9 < value < 100:
        return ">99.9%"
    return _pct(value)


def _contributors(s, group, by_name, x, step):
    names = group["heroes"]
    visible = names[:4 if step >= 320 else 3]
    for i, name in enumerate(visible):
        s.portrait(by_name[name], x + i * 35, 611, 42)
    extra = len(names) - len(visible)
    label = (f"+{extra}   " if extra else "") + _duration(group["hours"])
    offset = 35 * len(visible) + 18
    s.fit(x + offset, 631, label, step - offset - 9, size=23, minimum=17, color=MUTED, anchor="lm")


def _plot_groups(groups, by_name):
    """Within a single style, show the heroes' own shares of play time."""
    if len(groups) != 1 or len(by_name) <= 1 or groups[0]["style"] == "未归类":
        return groups
    groups = [{"style": groups[0]["style"], "label": name, "hours": h["hours"], "heroes": [name]}
              for name, h in by_name.items()]
    if len(groups) <= 4:
        return groups
    tail = {n for g in groups[3:] for n in g["heroes"]}
    return [*groups[:3], {"style": "其他", "hours": fsum(g["hours"] for g in groups[3:]),
                          "heroes": [name for name in by_name if name in tail]}]


def _compact_group(s, i, group, share, by_name):
    """Two rows keep a fourth major style visible even in a wide pool."""
    x, y = 54 + 340 * (i % 3), 583 + 55 * (i // 3)
    color = COLORS[group["style"]]
    s.box((x, y - 7, x + 14, y + 7), color, 4)
    s.text(x + 24, y, group["style"], 24, INK, True, anchor="lm")
    s.fit(x + 204, y, share, 79, size=25, color=color, bold=True, anchor="rm")
    names = group["heroes"]
    shown = names[:2] if len(names) > 3 else names
    for offset, name in enumerate(shown):
        s.portrait(by_name[name], x + 215 + offset * 32, y - 19, 38)
    if len(shown) < len(names):
        s.fit(x + 291, y, f"+{len(names) - len(shown)}", 38, size=20, color=MUTED, anchor="lm")


def _breakdown(s, data, accent, by_name):
    groups = data["season_pool"]["groups"]
    total = data["total_hours"]
    roles = data["dimensions"]["roles"]
    roles_text = "     ".join(f'{role} {_percent(100 * roles["hours"][role] / total)}'
                              for role in ("重装", "输出", "支援") if roles["hours"].get(role))
    bottom = ROWS_TOP + (55 if len(groups) > 6 else 0)
    s.box((0, 440, WIDTH, bottom), "#FFFFFF", 0)
    s.box((54, 469, 63, 501), accent, 3)
    label = (groups[0]["style"] + " 100%" if len(groups) == 1 and len(by_name) > 1
             and groups[0]["style"] != "未归类" else "按出场时长")
    s.fit(80, 485, f'{data["hero_count"]} 位英雄  ·  {label}', 374, 30, color=INK, bold=True, anchor="lm")
    s.fit(1065, 485, roles_text, 606, size=24, color=MUTED, anchor="rm")

    groups = _plot_groups(groups, by_name)
    consumed = 0
    step = 1012 / len(groups)
    for i, group in enumerate(groups):
        style, hours = group["style"], group["hours"]
        x = 54 + round(1012 * consumed / total)
        consumed += hours
        end = 54 + round(1012 * consumed / total)
        if end > x:
            gap = 3 if i and "label" in group and end - x > 5 else 0
            s.box((x + gap, 527, end - 1, 546), COLORS[style], 0)
        share = _percent(100 * hours / total)
        if len(groups) > 4:
            _compact_group(s, i, group, share, by_name)
            continue
        x = 54 + round(i * step)
        s.box((x, 575, x + 14, 589), COLORS[style], 4)
        title = group.get("label", style)
        width = min(s.width(title, 25, True) + 2, step - 43 - s.width(share, 22, True))
        s.fit(x + 25, 582, title, width, size=25, color=INK, bold=True, anchor="lm")
        s.fit(x + 35 + width, 582, share, step - 42 - width, size=27, minimum=20,
              color=COLORS[style] if style != "其他" else MUTED, bold=True, anchor="lm")
        _contributors(s, group, by_name, x, step)
    if len(by_name) == 1:
        hero = data["heroes"][0]
        info = hero["season_style"]
        if info:
            for x, title, value in [(392, "职责", hero["subrole"] + hero["role"]),
                                    (724, "武器", info["weapon_caption"])]:
                s.text(x, 582, title, 25, INK, True, anchor="lm")
                s.fit(x, 631, value, 332, size=23, minimum=18, color=MUTED, anchor="lm")


def _lines(info):
    """Keep the trigger and its unit visible even on a card with mixed sources."""
    readings = info.get("evidence")
    if not readings:
        return info.get("metrics", [])
    first = readings[0]
    if first.get("minimum") is not None:
        return [first, {"label": "称号门槛", "value": first["minimum"], "unit": first["unit"]}]
    return readings[:2]


def _measurements(s, readings, y, ink, explicit):
    mids = (y,) if len(readings) == 1 else (y - 21, y + 21)
    for reading, mid in zip(readings, mids):
        label, value = _reading_text(reading)
        if explicit and "/" in reading["unit"]:
            value += "/场" if reading["unit"].endswith("/场") else "/10分"
        width = min(202, s.width(value, 24, True) + 4)
        s.fit(707, mid, label, 346 - width, size=23, minimum=18, color=MUTED, anchor="lm")
        s.fit(1065, mid, value, width, size=24, color=ink, bold=True, anchor="rm")


def _item(s, h, y, ink, explicit):
    info = h.get("season_style") or {}
    _hero_mark(s, h, y)
    s.line(308, y - 32, 308, y + 32, "#D7E1ED")
    style = info.get("style", "未归类")
    s.box((337, y - 26, 350, y - 13), COLORS[style], 3)
    s.text(362, y - 21, style, 26, INK, True, anchor="lm")
    if info:
        s.fit(336, y + 21, info["skill_caption"], 323,
              size=23, minimum=19, color=MUTED, anchor="lm")
    s.line(681, y - 32, 681, y + 32, "#D7E1ED")
    readings = _lines(info)
    if readings:
        _measurements(s, readings, y, ink, explicit)
    elif info:
        s.fit(707, y, info["weapon_caption"], 350, size=24, color=MUTED, anchor="lm")


def render_season_card(data, hero, palette):
    pool = data["season_pool"]
    by_name = {h["name"]: h for h in data["heroes"]}
    picks = [by_name[name] for name in pool["examples"]]
    top = ROWS_TOP + (55 if len(pool["groups"]) > 6 else 0)
    height = top + 72 + len(picks) * 104
    s = _Surface(height=height)
    _header(s, data, data["persona"], hero, palette)
    _breakdown(s, data, palette[1], by_name)
    s.box((0, top, WIDTH, height), "#EFF4FA", 0)
    s.text(54, top + 34, "代表英雄", 23, MUTED, anchor="lm")
    s.text(336, top + 34, "打法与技能", 23, MUTED, anchor="lm")
    rows = [_lines(h["season_style"] or {}) for h in picks]
    units = {m["unit"].split("/")[-1] for row in rows for m in row if "/" in m["unit"]}
    explicit = len(units) > 1 or not all(rows)
    heading = "实战数据" if any(rows) else "武器特点"
    if not explicit and units:
        heading = "场均实战" if "场" in units else "每 10 分钟"
    elif any(rows) and not all(rows):
        heading = "实战数据与武器"
    s.text(1065, top + 34, heading, 23, MUTED, anchor="rm")
    for i, pick in enumerate(picks):
        y = top + 59 + 104 * i
        s.line(54, y, 1065, y, "#D7E1ED")
        _item(s, pick, y + 52, palette[2], explicit)
    return s.image.resize((WIDTH, height), Image.Resampling.LANCZOS)
