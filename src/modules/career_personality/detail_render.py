"""Optional, single-hero companion to the share card. Full records stay in JSON."""
from __future__ import annotations

from PIL import Image

from .render import (INK, MUTED, NAVY, PALETTES, SCALE, WIDTH, _Surface, _delta, _duration,
                     _fmt, _pct, _polygon)

LEFT, RIGHT = 52, WIDTH - 52
WHITE = "#FFFFFF"


def _common(data, hero):
    """Choose the deciding axes first. Never fill a missing median with a mean."""
    decision = data["persona"].get("playstyle", {})
    priority = []
    if hero["name"] == decision.get("hero") and decision.get("scope") == "hero":
        priority = [r["label"] for r in decision["evidence"] if r.get("basis") == "hero_median"]
    if (hero.get("season_style") or {}).get("evidence") and decision.get("key") in ("solo", "finish"):
        priority = ["消灭", "最后一击"]
        if decision["key"] == "solo":
            priority.append("单独消灭")
    defaults = ("治疗", "伤害", "助攻", "消灭") if hero["role"] == "支援" else ("伤害", "消灭", "助攻")
    rows = {r["axis"]: r for r in data["statistics"] if r["hero"] == hero["name"]
            and r["personal"] is not None}
    labels = dict.fromkeys([*priority, *defaults, "最后一击", "阵亡", "单独消灭"])
    options = [rows[k] for k in labels if k in rows]
    return sorted(options, key=lambda r: r["relative_to_reference_pct"] is None)[:3]


def _specialties(data, hero):
    """Select only rows with compatible units, with at most three per hero."""
    rows = [r for r in hero["specialties"] if not r.get("rate_caution") and not r.get("unit_caution")]
    chosen = [r for r in rows if r.get("per_ten") is not None and r["per_ten"] > 0]
    field = "per_ten"
    games = [r for r in rows if (r.get("per_game") or 0) > 0]
    if games and (not chosen or sum(bool(r["skill"]) for r in games) > sum(bool(r["skill"]) for r in chosen)):
        field = "per_game"
        chosen = games
    if not chosen:
        field = "total"
        chosen = [r for r in rows if (r.get("total") or 0) > 0]
    if not chosen:
        field = "peak"
        chosen = [r for r in rows if (r.get("peak") or 0) > 0 and not r.get("peak_caution")]
    evidence = data["persona"].get("playstyle", {}).get("evidence", ())
    linked = {m["skill_id"] for m in evidence if m.get("skill_id")}
    if field == "per_game":
        primary = (hero.get("season_style") or {}).get("metric") or {}
        favored = ("助攻", "治疗") if hero["role"] == "支援" else ("消灭",)
        chosen.sort(key=lambda r: (r["key"] != primary.get("key"),
                                   (r["skill"] or {}).get("id") not in linked, not r["skill"],
                                   r.get("relative_to_hero", {}).get("axis") not in favored,
                                   -r.get("relative_to_hero", {}).get("per_100", 0), not r.get("event"), r["key"]))
        # Avoid three variants of the same ability crowding out the rest of a kit.
        distinct = {}
        for r in chosen:
            distinct.setdefault((r["skill"] or {}).get("id"), r)
        return list(distinct.values())[:3], field
    contrast = (hero.get("skill_contrast") or {}).get("label")
    chosen.sort(key=lambda r: ((r.get("skill") or {}).get("id") not in linked, r["label"] != contrast,
                                (r.get("sample_mean") or {}).get("delta_pct") is None,
                                r["key"] != hero.get("spotlight_key")))
    return chosen[:3], field


def _line(hero, skills, decision=None):
    if decision and decision.get("key") == "skill" and decision["hero"] == hero["name"]:
        first, *extra = decision["evidence"]
        if first.get("minimum"):
            return f'{decision["title"]}  ·  每 10 分钟{first["label"]} {_fmt(first["value"], 2)} 次'
        if extra and extra[0]["unit"] == "%":
            return f'{decision["title"]}  ·  {first["label"]}{extra[0]["label"]} {_pct(extra[0]["value"])}'
    event = next((r["event"] for r in skills if r.get("event")), None)
    if event:
        seconds = event["seconds_per_event"]
        amount = f"{_fmt(seconds / 60)} 分钟" if seconds >= 60 else f"{_fmt(seconds)} 秒"
        return f'平均每 {amount}{event["line"]}'
    share = next((r for r in skills if r.get("relative_to_hero")), None)
    if skills and all(r.get("per_game") and r.get("relative_to_hero") for r in skills):
        share = None
    if share:
        ratio = share["relative_to_hero"]
        return f'{share["label"]}占总{ratio["axis"]}的 {_pct(ratio["per_100"])}'
    record = hero["record"]
    parts = []
    if record.get("games"):
        parts.append(f'{record["games"]:,} 场')
    if "win_rate" in record:
        parts.append("胜率 " + _pct(record["win_rate"]))
    if "kda" in record:
        parts.append("KDA " + _fmt(record["kda"], 2))
    return "    /    ".join(parts)


def _header(s, data, hero, skills, palette):
    light, deep, _ = palette
    s.box((0, 0, WIDTH, 235), NAVY, 0)
    _polygon(s, deep, (950, 0), (WIDTH, 0), (WIDTH, 235), (859, 235))
    _polygon(s, light, (923, 0), (937, 0), (846, 235), (832, 235))
    s.portrait(hero, 901, 34, 167)
    prefix = "模拟数据    /    " if data.get("is_demo") else ""
    name = " ".join(str(data["display_name"]).split())
    decision = data["persona"].get("playstyle") if data.get("scope") == "season" else None
    line = _line(hero, skills, decision)
    top = 27 if line else 51
    s.fit(LEFT, top, f'{prefix}{name}    /    {data["mode_label"]}', 770,
          size=23, color="#D6E3F4", bold=True)
    s.fit(LEFT - 2, top + 45, hero["name"] + "    /    " + _duration(hero["hours"]), 765,
          size=48, color=WHITE, bold=True)
    if line:
        s.fit(LEFT, 163, line, 758, size=26, color=light, bold=True)
    return 264


def _block(s, y, title, caption, headers, rows, bar):
    s.box((LEFT, y + 9, LEFT + 10, y + 42), bar, 3)
    s.text(LEFT + 26, y + 1, title, 32, INK, True)
    if caption:
        s.fit(RIGHT, y + 10, caption, 610, size=23, color=MUTED, anchor="ra")
    y += 67
    s.box((LEFT, y, RIGHT, y + 79 + 65 * len(rows)), WHITE, 20)
    s.text(80, y + 16, "指标", 22, MUTED)
    step = 630 / len(headers)
    for index, label in enumerate(headers):
        s.fit(410 + step * (index + 1), y + 16, label, step - 10, size=22, color=MUTED, anchor="ra")
    y += 60
    for label, values in rows:
        s.line(79, y, 1040, y)
        s.fit(80, y + 13, label, 327, size=25, bold=True)
        for i, (text, color) in enumerate(values):
            s.fit(410 + step * (i + 1), y + 12, text, step - 12, size=26, minimum=17,
                  color=color, bold=color != MUTED, anchor="ra")
        y += 65
    return y + 44


def _gap(value):
    if value is None:
        return "—", MUTED
    return _delta(value), "#06786C" if value > 0 else "#AE5622" if value < 0 else MUTED


def _metrics(s, y, common, bar):
    has_median = any(r.get("reference") is not None for r in common)
    use_other = not has_median and any(r.get("other_role_mean") for r in common)
    columns = ["个人"]
    if has_median or use_other:
        columns.extend(["本人其他同职均值" if use_other else "同英雄中位数", "差距"])
    rows = []
    for r in common:
        values = [(_fmt(r["personal"], 2), INK)]
        if has_median:
            values += [(_fmt(r.get("reference"), 2), MUTED), _gap(r["relative_to_reference_pct"])]
        elif use_other:
            other = r.get("other_role_mean") or {}
            values += [(_fmt(other.get("value"), 2), MUTED), _gap(other.get("delta_pct"))]
        rows.append((r["axis"], values))
    return _block(s, y, "实战表现", "每 10 分钟", columns, rows, bar)


def _skills(s, y, skills, field, bar):
    comparable = field == "per_ten" and any(
        (r.get("sample_mean") or {}).get("delta_pct") is not None for r in skills)
    columns = [{"per_ten": "每 10 分钟", "per_game": "场均", "total": "累计", "peak": "单场最多"}[field]]
    has_best = field != "peak" and any(r.get("peak") and not r.get("peak_caution") for r in skills)
    parts = {r.get("relative_to_hero", {}).get("axis") for r in skills}
    shares = field == "per_game" and len(parts) == 1 and None not in parts
    if comparable:
        columns += ["样本均值（条）", "差距"]
    elif shares:
        axis = next(iter(parts))
        note = "（可重叠）" if axis in ("消灭", "助攻") and len(skills) > 1 else ""
        columns += ["占总" + axis + note]
    elif has_best:
        columns += ["单场最多"]
    rows = []
    for r in skills:
        values = [(_fmt(r[field], 2), INK)]
        if comparable:
            sample = r.get("sample_mean") or {}
            delta = sample.get("delta_pct")
            label = f'{_fmt(sample["value"], 2)}（{sample["sample_count"]}）' if delta is not None else "—"
            values += [(label, MUTED), _gap(delta)]
        elif shares:
            values.append((_pct(r["relative_to_hero"]["per_100"]), INK))
        elif has_best:
            peak = None if r.get("peak_caution") else r.get("peak")
            values.append((_fmt(peak, 2), MUTED))
        rows.append((r["label"], values))
    caption = "同英雄 · 本地混合样本" if comparable else ""
    return _block(s, y, "英雄特色", caption, columns, rows, bar)


def render_detail(data):
    combat = data["combat"]
    hero = next((h for h in data["heroes"] if h["name"] == combat["focus"]), None)
    if not hero:
        return None
    common = _common(data, hero)
    skills, field = _specialties(data, hero)
    if not common and not skills and not combat["pinned"]:
        return None
    palette = PALETTES.get(hero["role"], PALETTES["重装"])
    s = _Surface(height=1180)
    y = _header(s, data, hero, skills, palette)
    if not common and not skills:
        s.text(LEFT, y + 5, "暂无实战明细", 26, MUTED)
        y += 71
    if common:
        y = _metrics(s, y, common, palette[1])
    if skills:
        y = _skills(s, y, skills, field, palette[1])
    y += 8
    return s.image.resize((WIDTH, y), Image.Resampling.LANCZOS, box=(0, 0, WIDTH * SCALE, y * SCALE))
