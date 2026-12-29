"""Standalone or appended breakdown of observed combat stats and hero choices."""
from __future__ import annotations

from PIL import Image

from .combat import MIN_HOURS
from .render import (INK, MUTED, NAVY, PALE, PALETTES, SCALE, WIDTH, _Surface,
                     _fmt, _pct, _polygon)

TEAL, RUST = "#06786C", "#AE5622"
WHITE = "#FFFFFF"
LEFT, RIGHT = 48, WIDTH - 48


def _delta(value):
    if value is None:
        return "—"
    if abs(value) < .05:
        return "0%"
    return f"{value:+.1f}%".replace("-", "−").replace(".0%", "%")


def _tint(value):
    return MUTED if value is None or abs(value) < .05 else TEAL if value > 0 else RUST


def _num(value):
    return _fmt(value, 2)


def _sample(mean):
    if not mean:
        return "—"
    return f'{_num(mean["value"])}  ({mean["sample_count"]})'


def _record(hero):
    record = hero["record"]
    parts = [_fmt(hero["hours"]) + " 小时"]
    if "games" in record:
        parts.append(f'{record["games"]:,} 场')
    if "win_rate" in record:
        parts.append("胜率 " + _pct(record["win_rate"], 2))
    if "kda" in record:
        parts.append("KDA " + _num(record["kda"]))
    return "   ·   ".join(parts)


def _section(s, y, label, caption, bar):
    s.box((LEFT, y + 6, LEFT + 9, y + 38), bar, 2)
    s.fit(LEFT + 24, y, label, 470, size=31, bold=True)
    s.fit(RIGHT, y + 9, caption, 523, size=20, color=MUTED, anchor="ra")
    return y + 62


def _header(s, data, hero, palette):
    light, deep, _ = palette
    s.box((0, 0, WIDTH, 248), NAVY, 0)
    _polygon(s, deep, (960, 0), (WIDTH, 0), (WIDTH, 248), (865, 248))
    _polygon(s, light, (940, 0), (950, 0), (855, 248), (845, 248))
    s.portrait(hero, 912, 43, 162)
    name = " ".join(str(data["display_name"]).split())
    prefix = "模拟数据   ·   " if data.get("is_demo") else ""
    s.fit(LEFT, 28, f'{prefix}{name}    /    {data["mode_label"]}    /    生涯实战档案', 785,
          size=21, color="#D5E2F2", bold=True)
    measured = hero.get("measured")
    if measured:
        title = hero["name"] + "   /   " + measured["title"]
        line = "     ".join(m["axis"] + " " + _delta(m["delta_pct"]) for m in measured["evidence"])
        note = "实战副称号    ·    该英雄满 5 小时，以上指标均比同英雄中位数高至少 10%"
    elif hero.get("skill_contrast"):
        contrast = hero["skill_contrast"]
        title = hero["name"] + "   /   技能对照"
        line = f'每10分钟{contrast["label"]}  {_num(contrast["personal"])}    ·    样本均值 {_num(contrast["sample_mean"])}'
        note = f'该英雄共 {_fmt(hero["hours"])} 小时    /    对照 {contrast["sample_count"]} 条匿名记录'
    else:
        title = hero["name"] + "   /   实战侧写"
        line = "主称号    ·    " + data["persona"]["title"]
        note = ("基础档案还未达到判定条件，先看看已记录的表现。" if data["persona"]["status"] != "ready"
                else "该英雄时长不到 5 小时，暂不判定副称号。" if hero["hours"] < MIN_HOURS
                else "实战副称号需至少两项相关指标超过同英雄中位数 10%。")
    s.fit(LEFT - 3, 64, title, 785, size=48, color=WHITE, bold=True)
    s.fit(LEFT, 141, line, 773, size=26, color=light, bold=True)
    s.fit(LEFT, 194, note, 777, size=20, color="#C0D1E8")
    return 282


def _common(s, y, hero, rows, bar):
    common = [r for r in rows if r["hero"] == hero["name"] and r["personal"] is not None]
    if not common and not hero["radar_axes"]:
        return y
    y = _section(s, y, hero["name"] + "  /  每 10 分钟", _record(hero), bar)
    if common:
        has_role = any(r.get("other_role_mean") for r in common)
        has_sample = any((r.get("sample_mean") or {}).get("value") is not None for r in common)
        has_median = any(r.get("reference") is not None for r in common)
        has_top = any(r.get("top20") is not None for r in common)
        columns = [("个人", "personal", 0.9)]
        if has_role:
            columns.append(("同职均值", "other", 1))
        if has_sample:
            columns.append(("样本均值 (条)", "sample", 1.5))
        if has_median:
            columns.extend([("中位数", "reference", 1), ("较中位", "delta", 1)])
        if has_top:
            columns.append(("前 20% 线", "top20", 1))
        step = 765 / sum(c[2] for c in columns)
        x, positions = 278, {}
        s.box((LEFT, y, RIGHT, y + 65 + 46 * len(common)), WHITE, 17)
        s.text(77, y + 16, "指标", 20, MUTED)
        for label, key, weight in columns:
            x += weight * step
            positions[key] = x
            s.text(x, y + 16, label, 20, MUTED, anchor="ra")
        y += 55
        s.line(76, y, 1044, y)
        for r in common:
            s.text(77, y + 8, r["axis"], 22, INK, True)
            delta = r["relative_to_reference_pct"]
            for _, key, weight in columns:
                if key == "other":
                    text = _num((r.get("other_role_mean") or {}).get("value"))
                elif key == "sample":
                    text = _sample(r.get("sample_mean"))
                elif key == "delta":
                    text = _delta(delta)
                else:
                    text = _num(r.get(key))
                color = _tint(delta) if key == "delta" else INK if key == "personal" else MUTED
                s.fit(positions[key], y + 8, text, step * weight - 10, size=22, minimum=15,
                      color=color, bold=key in ("personal", "delta"), anchor="ra")
            y += 46
        y += 24
        split = hero.get("benchmark_split")
        if split:
            ref, own = split["vs_median_pct"], split["vs_other_role_pct"]
            comparison = (f'{hero["name"]}的{split["axis"]}比同英雄中位数{"高" if ref > 0 else "低"} {_pct(abs(ref))}，'
                          f'比你其他{hero["role"]}的均值{"高" if own > 0 else "低"} {_pct(abs(own))}。')
            s.fit(53, y, comparison, 1010, size=22, color=INK, bold=True)
            y += 38
        other = hero["record"].get("other_role_win_rate")
        if other:
            pp = other["difference_pp"]
            diff = f'{"高" if pp > 0 else "低"} {_num(abs(pp))} 个百分点' if pp else "持平"
            s.fit(53, y, f'你其他 {other["heroes"]} 位{hero["role"]}按场次加权的胜率为 {_pct(other["value"], 2)}，'
                  f'{hero["name"]}与之相比{diff}。', 1010, size=20, color=MUTED)
            y += 31
        if has_role:
            s.fit(53, y, f'同职均值取你其他{hero["role"]}英雄的时长加权平均，每项至少 5 小时。', 1010, size=19, color=MUTED)
            y += 30
        if has_median or has_top:
            s.fit(53, y, "中位数和前 20% 线来自小程序同英雄、同模式的生涯雷达，样本段位构成未知。", 1010, size=19, color=MUTED)
            y += 30
    if hero["radar_axes"]:
        texts = [f'{m["axis"]} {_num(m["personal"])}（中位 {_num(m["median"])}）' for m in hero["radar_axes"]]
        s.fit(53, y, "雷达原值    " + "     ".join(texts) + "    ·    单独计量", 1010, size=20, color=INK, bold=True)
        y += 34
    return y + 23


def _tempo(s, y, items, ink):
    if not items:
        return y
    width = (RIGHT - LEFT) / len(items)
    s.box((LEFT, y, RIGHT, y + 138), WHITE, 17)
    for i, item in enumerate(items):
        x = LEFT + width * i + 25
        if i:
            s.line(x - 25, y + 20, x - 25, y + 118)
        ratio = item["unit"] == "%"
        s.fit(x, y + 14, item["label"], width - 40, size=20, color=MUTED, bold=True)
        value = _pct(item["value"]) if ratio else _fmt(item["value"]) + " 秒"
        s.text(x, y + 44, value, 29, INK, True)
        delta = item["difference"]
        if delta is None:
            label = "同职时长不足"
        elif abs(delta) < .05:
            label = "与同职均值持平"
        else:
            change = ("高" if delta > 0 else "低") if ratio else ("多" if delta > 0 else "少")
            label = f'比同职{change} {_fmt(abs(delta))}' + (" 个百分点" if ratio else " 秒")
        s.fit(x, y + 92, label, width - 44, size=18, color=ink if delta is not None else MUTED)
    return y + 168


def _special_rows(hero, pinned):
    # Never promote a lifetime total, maximum or accuracy percentage to a rate.
    chosen = [r for r in hero["specialties"] if not r.get("unit_caution")
              and (r.get("per_ten") is not None or r.get("total") is not None
                   or r.get("ratio_pct") is not None or (r.get("peak") or r.get("peak_pct") or 0) > 0)]
    if pinned or len(chosen) <= 4:
        return chosen
    selected = chosen[:4]
    contrast = hero.get("skill_contrast")
    if contrast and not any(r["label"] == contrast["label"] for r in selected):
        selected[-1] = next(r for r in chosen if r["label"] == contrast["label"])
    return selected


def _skill_hint(row):
    source = row.get("skill")
    if not source:
        return row.get("skill_note", "")
    # Prefer a tag which actually contributed to the selected card.
    tags = row["persona_tags"] or source["tags"]
    return source["name"] + ("  /  " + tags[0] if tags else "")


def _special_box(s, y, hero, rows, use_means):
    palette = PALETTES.get(hero.get("role"), PALETTES["重装"])
    contrast = hero.get("skill_contrast")
    ratios = [r for r in rows if r.get("relative_to_hero", {}).get("per_100", 0) > 0]
    example = max(ratios, key=lambda r: r["relative_to_hero"]["per_100"], default=None)
    height = 144 + len(rows) * 69 + (50 if contrast or example else 0)
    s.box((LEFT, y, RIGHT, y + height), WHITE, 18)
    s.portrait(hero, 73, y + 18, 58)
    s.fit(146, y + 27, hero["name"], 215, size=28, bold=True)
    s.fit(1043, y + 33, _record(hero), 660, size=20, color=MUTED, anchor="ra")
    lifetime_label = "生涯" if any(r.get("ratio_pct") is not None for r in rows) else "累计"
    headings = [(78, "特色数据"), (470, "每10分钟"), (619, lifetime_label), (759, "单场最佳"),
                (925, "样本均值 (条)"), (1044, "较均值")] if use_means else [
                    (78, "特色数据"), (640, "每10分钟"), (840, lifetime_label), (1044, "单场最佳")]
    for x, title in headings:
        s.text(x, y + 91, title, 19, MUTED, anchor="ra" if x != 78 else None)
    yy = y + 128
    for row in rows:
        s.line(76, yy, 1044, yy)
        hint = _skill_hint(row)
        s.fit(77, yy + (5 if hint else 18), row["label"], 286 if use_means else 422,
              size=22, minimum=16, bold=True)
        if hint:
            s.fit(77, yy + 36, hint, 290 if use_means else 422, size=17, minimum=14,
                  color=palette[2] if row["persona_tags"] else MUTED)
        ten = _num(row.get("per_ten")) + ("*" if row.get("rate_caution") else "")
        lifetime = _num(row.get("total"))
        if row.get("ratio_pct") is not None:
            lifetime = _pct(row["ratio_pct"], 2)
        peak = _num(row.get("peak") if not row.get("peak_caution") else None)
        if row.get("peak_pct") is not None:
            peak = _pct(row["peak_pct"], 2)
        cells = [(ten, INK, 105), (lifetime, MUTED, 130), (peak, MUTED, 123)]
        if use_means:
            ref = row.get("sample_mean") or {}
            delta = ref.get("delta_pct")
            cells.extend([(_sample(ref), MUTED, 152), (_delta(delta), _tint(delta), 110)])
        for i, (text, color, width) in enumerate(cells):
            s.fit(headings[i + 1][0], yy + 17, text, width, size=22, minimum=15,
                  color=color, bold=i in (0, 4), anchor="ra")
        yy += 69
    if contrast:
        delta = contrast["delta_pct"]
        amount = _num(abs(contrast["difference"]))
        gap = ("多" if delta > 0 else "少") + " " + amount if amount != "0" else "基本持平"
        context = "相对差距最大的是" if contrast["compared_count"] > 1 else "可对照的是"
        s.line(76, yy, 1044, yy)
        s.fit(77, yy + 13, f'{context}「{contrast["label"]}」，每10分钟与 {contrast["sample_count"]} 条同英雄记录的均值相比{gap}。',
              965, size=20, color=palette[2], bold=True)
    elif example:
        ratio = example["relative_to_hero"]
        s.line(76, yy, 1044, yy)
        s.fit(77, yy + 13, f'按每 10 分钟数据折算，「{example["label"]}」约为总{ratio["axis"]}的 '
              f'{_pct(ratio["per_100"])}（{_num(example["per_ten"])} ÷ {_num(ratio["personal"])}）。',
              965, size=20, color=palette[2], bold=True)
    return y + height + 14


def _examples(s, y, examples):
    if not examples:
        return y
    s.box((LEFT, y, RIGHT, y + 117 + 53 * len(examples)), WHITE, 18)
    s.text(76, y + 15, "其他英雄的技能对照", 24, INK, True)
    s.text(1043, y + 19, "各取一项记录数最多的指标", 19, MUTED, anchor="ra")
    s.text(76, y + 63, "英雄", 19, MUTED)
    s.text(326, y + 63, "特色数据", 19, MUTED)
    for x, label in ((690, "每10分钟"), (893, "样本均值 (条)"), (1043, "较均值")):
        s.text(x, y + 63, label, 19, MUTED, anchor="ra")
    y += 100
    for example in examples:
        s.line(76, y, 1044, y)
        mean = example["sample_mean"]
        s.fit(76, y + 10, f'{example["hero"]}  ·  {_fmt(example["hours"])} h', 232, size=21, bold=True)
        s.fit(326, y + 10, example["label"], 251, size=21, bold=True)
        s.fit(690, y + 10, _num(example["per_ten"]), 105, size=22, bold=True, anchor="ra")
        s.fit(893, y + 10, _sample(mean), 189, size=22, color=MUTED, anchor="ra")
        s.fit(1043, y + 10, _delta(mean["delta_pct"]), 137, size=22,
              color=_tint(mean["delta_pct"]), bold=True, anchor="ra")
        y += 53
    return y + 31


def _specials(s, y, data, panels, bar):
    info = data["combat"]["sample"]
    examples = info.get("examples", [])
    selected = [r for _, rows in panels for r in rows]
    visible = selected + [r for r in data["statistics"] if r["hero"] == data["combat"]["focus"]]
    has_means = bool(examples) or any((r.get("sample_mean") or {}).get("value") is not None for r in visible)
    short = any((r.get("sample_mean") or {}).get("status") == "short_duration" for r in visible)
    y = _section(s, y, "英雄特色数据", "浅色小字标出技能及 F1 标签", bar)
    if not panels:
        s.text(53, y, "暂未取得该英雄的特色数据，保留已核对的其他指标。", 22, MUTED)
        y += 48
    for hero, rows in panels:
        y = _special_box(s, y, hero, rows, any((r.get("sample_mean") or {}).get("value") is not None for r in rows))
    if any(r.get("rate_caution") for r in selected):
        s.text(52, y, "*  每10分钟显示为零，但有正值记录，可能受取整或统计口径影响。", 19, MUTED)
        y += 31
    y = _examples(s, y, examples)
    if has_means:
        s.fit(53, y, "样本均值取本地同英雄每10分钟记录的算术平均，混合模式、赛季和段位。括号内为记录条数。", 1014,
              size=19, color=MUTED)
        s.fit(53, y + 31, "英雄出场时长中位数须满 3 分钟。至少 2 条显示均值，至少 5 条且均值大于零才计算差异。", 1014,
              size=19, color=MUTED)
        y += 62
    elif short:
        s.fit(53, y, "同英雄样本的出场时长中位数不足 3 分钟，折算误差可能很大，已隐藏对应均值。", 1014,
              size=19, color=MUTED)
        y += 31
    elif panels:
        message = {"disabled": "本地统计已关闭", "different_mode": "角斗领域不使用常规对局样本",
                   "unavailable": "匿名样本库暂时不可用"}.get(info["status"], "当前指标没有足够的同英雄匿名样本")
        if data.get("is_demo"):
            message = "模拟数据不与本地真实样本比较"
        s.fit(53, y, message + "，特色数据仅列个人记录。", 1014, size=19, color=MUTED)
        y += 31
    return y + 21


def _rollup(s, y, data, bar):
    items = data["combat"]["rollup"]
    if not items:
        return y
    y = _section(s, y, "整个英雄池的表现", "每 10 分钟   /   按你的英雄时长加权", bar)
    s.box((LEFT, y, RIGHT, y + 75 + 49 * len(items)), WHITE, 18)
    s.text(76, y + 18, "指标", 20, MUTED)
    for x, label in ((380, "覆盖时长"), (526, "高于中位"), (700, "个人均值"), (875, "中位数加权"), (1042, "差距")):
        s.text(x, y + 18, label, 20, MUTED, anchor="ra")
    s.line(75, y + 55, 1044, y + 55)
    y += 59
    for item in items:
        label = item["axis"] + ("（支援）" if item["scope"] == "支援" else "")
        s.text(77, y + 6, label, 22, INK, True)
        s.fit(380, y + 6, f'{_fmt(item["hours"])} h', 140, size=20, color=MUTED, anchor="ra")
        s.fit(526, y + 6, f'{item["above_median"]} / {item["hero_count"]} 位', 136, size=20, color=MUTED, anchor="ra")
        s.fit(700, y + 6, _num(item["personal_mean"]), 160, size=22, color=INK, bold=True, anchor="ra")
        s.fit(875, y + 6, _num(item["weighted_median_reference"]), 158, size=22, color=MUTED, anchor="ra")
        s.fit(1042, y + 6, _delta(item["delta_pct"]), 162, size=22, color=_tint(item["delta_pct"]), bold=True, anchor="ra")
        y += 49
    leaders = [r for r in items if r.get("impact")]
    if leaders:
        highlight = max(leaders, key=lambda r: abs(r["impact"]["change_pp"]))
        lead = highlight["impact"]
        axis = highlight["axis"] + ("（支援）" if highlight["scope"] == "支援" else "")
        s.fit(53, y + 31, f'逐一排除满 5 小时的英雄，{lead["hero"]}对{axis}影响最大。去掉后，差距从 '
              f'{_delta(highlight["delta_pct"])} 变为 {_delta(lead["without_hero_pct"])}。', 1014,
              size=22, color=INK, bold=True)
        y += 40
    s.fit(53, y + 30, "每项只对照双方都有数据的英雄，按相同的时长比例加权。治疗只统计支援。", 1014,
          size=19, color=MUTED)
    return y + 87


def _roles(s, y, data, palette):
    roles = data["combat"].get("role_radar", [])
    if not roles:
        return y
    _, bar, ink = palette
    y = _section(s, y, "同职责雷达对照", "小程序原值    /    同模式、同职责中位数", bar)
    columns = ("消灭", "助攻", "伤害", "治疗", "存活", "协防")
    s.box((LEFT, y, RIGHT, y + 74 + 118 * len(roles)), WHITE, 18)
    s.text(77, y + 16, "职责", 21, MUTED)
    for i, label in enumerate(columns):
        s.text(332 + 142 * i, y + 16, label, 20, MUTED, anchor="ra")
    y += 56
    for entry in roles:
        s.line(76, y, 1044, y)
        s.text(77, y + 11, entry["role"], 24, INK, True)
        if entry["games"] is not None:
            s.fit(77, y + 47, f'{entry["games"]:,} 场', 125, size=18, color=MUTED)
        if entry["win_rate"] is not None:
            s.fit(77, y + 77, "胜率 " + _pct(entry["win_rate"]), 130, size=17, color=MUTED)
        values = {r["axis"]: r for r in entry["axes"]}
        for i, label in enumerate(columns):
            x = 332 + 142 * i
            r = values.get(label)
            if not r:
                s.text(x, y + 44, "—", 20, MUTED, anchor="ra")
                continue
            s.fit(x, y + 11, _num(r["personal"]), 125, size=22, bold=True, anchor="ra")
            s.fit(x, y + 46, "中位 " + _num(r["median"]), 126, size=17, color=MUTED, anchor="ra")
            marker = "◆ " if r["reaches_top20"] else ""
            delta = r["delta_pct"]
            s.fit(x, y + 76, marker + _delta(delta), 126, size=19, color=_tint(delta), bold=True, anchor="ra")
        y += 118
    s.fit(53, y + 35, "◆ 达到该职责的前 20% 参考线。存活和协防沿用雷达原值，各职责独立比较。", 1015,
          size=19, color=ink)
    return y + 94


def _depth(s, y, data, palette):
    _, bar, ink = palette
    d = data["dimensions"]
    pool, tools = d["concentration"], d["mechanics"]
    if not pool.get("core_80") or data["persona"]["status"] != "ready":
        return y
    y = _section(s, y, "英雄池有多宽？", f'前 {len(pool["core_80"])} 位英雄占 {_pct(pool["core_share_pct"])} 的时长', bar)
    s.box((LEFT, y, RIGHT, y + 166), WHITE, 18)
    s.text(77, y + 24, f'玩过 {data["hero_count"]} 位', 22, MUTED, True)
    s.text(76, y + 64, f'相当于均玩 {_num(pool["effective_heroes"])} 位', 31, INK, True)
    s.text(77, y + 116, "时长越集中，折算后的人数越少", 18, MUTED)
    s.line(503, y + 26, 503, y + 140)
    tactics = d["tactics"]["value"]
    cursor = 541
    for key, color in (("放狗", "#4080D9"), ("地推", "#EB944A"), ("消耗", "#6B66BE")):
        length = (tactics[key] or 0) * 5
        if length > 2:
            s.box((cursor, y + 67, cursor + length - 2, y + 86), color, 3)
        cursor += length
    s.text(541, y + 23, "阵容偏好  /  英雄标签加权", 21, MUTED, True)
    s.fit(541, y + 106, "   ".join(f"{k} {_pct(tactics[k])}" for k in ("放狗", "地推", "消耗")),
          500, size=22, bold=True)
    y += 186
    lead = tools["lead"]
    compare = lead and all(g["without_lead_pct"] is not None for g in tools["groups"])
    caption = f"去掉{lead}后" if compare else "代表英雄"
    s.box((LEFT, y, RIGHT, y + 382), WHITE, 18)
    s.text(76, y + 18, "F1 机制覆盖", 22, INK, True)
    s.text(364, y + 19, "技能示例", 19, MUTED, anchor="ra")
    s.text(793, y + 19, "时长占比", 19, MUTED, anchor="ra")
    s.fit(1043, y + 19, caption, 226, size=19, color=MUTED, anchor="ra")
    s.line(74, y + 58, 1044, y + 58)
    yy = y + 69
    for g in tools["groups"]:
        ex = (g["hits"] or [{}])[0]
        s.text(77, yy + 5, g["label"], 21, INK, True)
        s.fit(364, yy + 6, ex.get("source", "—"), 162, size=19, color=MUTED, anchor="ra")
        s.box((399, yy + 15, 674, yy + 27), PALE, 5)
        width = 2.75 * (g["share_pct"] or 0)
        if width > 0:
            s.box((399, yy + 15, 399 + width, yy + 27), bar, 5)
        s.text(793, yy + 3, _pct(g["share_pct"]), 22, ink, True, "ra")
        alt = _pct(g["without_lead_pct"]) if compare else ex.get("hero", "—")
        s.fit(1043, yy + 4, alt, 230, size=21, color=MUTED, anchor="ra")
        yy += 50
    y += 396
    dep = tools["dependence"]
    if dep:
        backup = ("另有" + "、".join(dep["remaining"][:2]) + "等英雄覆盖。" if len(dep["remaining"]) > 2 else
                  "还有" + "、".join(dep["remaining"]) + "能覆盖。" if dep["remaining"] else "其余英雄均未覆盖。")
        s.fit(53, y, f'去掉{lead}，「{dep["label"]}」占比下降 {_fmt(dep["drop_pp"])} 个百分点。{backup}', 1010,
              size=22, color=ink, bold=True)
        y += 39
    s.fit(53, y, "机制按带有对应标签的英雄时长计算，可以重叠。移除英雄后，按剩余时长重新计算。", 1010,
          size=19, color=MUTED)
    return y + 58


def render_detail(data):
    combat = data["combat"]
    by_name = {h["name"]: h for h in data["heroes"]}
    focus = by_name.get(combat["focus"])
    if not focus:
        return None
    panels = []
    for name in combat["featured"]:
        hero = by_name[name]
        rows = _special_rows(hero, combat["pinned"])
        if rows:
            panels.append((hero, rows))
    palette = PALETTES.get(focus["role"], PALETTES["重装"])
    height = 2750 + sum(210 + 69 * len(rows) for _, rows in panels)
    if combat["sample"].get("examples"):
        height += 135 + 53 * len(combat["sample"]["examples"])
    if combat.get("role_radar"):
        height += 220 + 118 * len(combat["role_radar"])
    s = _Surface(height=height)
    y = _header(s, data, focus, palette)
    y = _common(s, y, focus, data["statistics"], palette[1])
    y = _tempo(s, y, combat["tempo"], palette[2])
    y = _specials(s, y, data, panels, palette[1])
    y = _rollup(s, y, data, palette[1])
    y = _roles(s, y, data, palette)
    y = _depth(s, y, data, palette)
    s.line(LEFT, y, RIGHT, y, "#CCD6E2")
    s.text(LEFT, y + 20, "OVERSTATS    /    CAREER", 18, MUTED, True)
    s.text(RIGHT, y + 20, "按取整小时统计    ·    数据仅描述所选模式的生涯记录", 18, MUTED, anchor="ra")
    y += 68
    if y > height:
        raise ValueError("Combat panel exceeds its layout canvas")
    return s.image.resize((WIDTH, y), Image.Resampling.LANCZOS, box=(0, 0, WIDTH * SCALE, y * SCALE))
