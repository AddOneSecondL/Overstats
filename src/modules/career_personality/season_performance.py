"""Observed skills and complementary roles in a distributed season pool."""
from __future__ import annotations

from collections import defaultdict
from math import fsum

from .playstyle import MIN_SHARE, SEASON_MIN_HOURS
from .titles import SKILL_TITLES


# These are personality rules, not population benchmarks. Each role has its
# own units. Never add overlapping skill counters or average hero percentages.
MIXED_TITLES = {
    frozenset(("输出", "支援")): ("生死簿管理员", "红名我划掉，蓝名我捞回。"),
    frozenset(("重装", "输出")): ("开团一条龙", "前排接招，输出拆招。"),
    frozenset(("重装", "支援")): ("全队安全员", "前排负责拦人，后排负责捞人。"),
    frozenset(("重装", "输出", "支援")): ("三路值班长", "留人、打人、捞人，今天都排我班。"),
}
CONTROL = {
    ("路霸", "链钩钩中敌人"): 5, ("莱因哈特", "裂地猛击击晕"): 5,
    ("西格玛", "质量吸附命中"): 5, ("奥丽莎", "能量标枪命中"): 5,
    ("D.Va", "拦截终极技能次数"): 1, ("西格玛", "拦截终极技能次数"): 1,
}


def _reading(row):
    """Use the reported average for display when the two sources agree."""
    game = (row.get("per_game") or 0) > 0
    value = row.get("per_game" if game else "per_ten")
    if not value or row.get("rate_caution") or row.get("unit_caution"):
        return None
    key = row["key"]
    amount = key.endswith(("伤害", "伤害量", "治疗量", "护盾", "生命值", "生成量"))
    unit = ("点" if amount else "次") + ("/场" if game else "/10分钟")
    return {"key": key, "label": row["label"], "value": value, "unit": unit}


def season_metrics(hero, skill_id):
    """Prefer two distinct skills, keeping events ahead of incidental counters."""
    choices = []
    for row in hero["specialties"]:
        reading = _reading(row)
        skill = row["skill"]
        if not reading or not skill:
            continue
        key = row["key"]
        part = row.get("relative_to_hero")
        priority = (skill["id"] != skill_id, not bool(row.get("event")), not part,
                    -(part or {}).get("per_100", 0), key)
        choices.append((priority, skill["id"], reading))
    items = {}
    for _, source, reading in sorted(choices):
        items.setdefault(source, reading)
    return list(items.values())[:2]


def _signal(hero, row):
    """One qualifying observation per hero, with a checkable numerator or rate."""
    role, key = hero["role"], row["key"]
    source = (hero["name"], key)
    if role == "输出":
        part, skill = row.get("relative_to_hero"), row["skill"]
        if not part or part["axis"] != "消灭" or part["personal"] < 5 or not skill:
            return None
        if skill["category"] == "Weapon" and source not in SKILL_TITLES:
            return None
        value = row.get("per_ten", row.get("per_game"))
        if value < part["personal"] * .5:
            return None
        return {"key": "占总消灭", "label": "占总消灭", "value": part["per_100"], "unit": "%", "minimum": 50,
                "numerator": value, "denominator": part["personal"], "basis": part["unit"]}
    if role == "支援" and key == "拯救玩家":
        minimum = 6
    elif role == "重装" and row["skill"] and source in CONTROL:
        minimum = CONTROL[source]
    else:
        return None
    rate = row.get("per_ten", row.get("per_ten_from_games"))
    if rate and rate >= minimum:
        return {"label": row["label"], "value": rate, "unit": "次/10分钟", "minimum": minimum}
    return None


def mixed_playstyle(heroes, total):
    """Only personalize a mixed pool when multiple measured roles cover a majority."""
    votes = defaultdict(list)
    for h in heroes:
        if not h["season_style"] or h["hours"] < SEASON_MIN_HOURS:
            continue
        signals = []
        for row in h["specialties"]:
            metric = _reading(row)
            trigger = _signal(h, row) if metric else None
            if trigger:
                signals.append((trigger["value"] / trigger["minimum"], row["key"], metric, trigger))
        if signals:
            _, _, metric, trigger = max(signals)
            votes[h["role"]].append({"hero": h["name"], "hours": h["hours"],
                                     "metric": metric, "trigger": trigger})
    groups = {role: entries for role, entries in votes.items()
              if fsum(v["hours"] for v in entries) >= total * MIN_SHARE - 1e-9}
    line = MIXED_TITLES.get(frozenset(groups))
    hours = fsum(v["hours"] for entries in groups.values() for v in entries)
    if not line or hours <= total / 2 + 1e-9:
        return None
    # Cover both sides before adding another hero in the same role.
    examples = [entries[0]["hero"] for entries in groups.values()]
    chosen = {v["hero"]: v for entries in groups.values() for v in entries}
    reasons = []
    for h in heroes:
        name = h["name"]
        if name not in chosen:
            continue
        vote = chosen[name]
        metric, trigger = vote["metric"], vote["trigger"]
        info = h["season_style"]
        if trigger["unit"] == "%":
            extra = [trigger]
            text = f'的{metric["label"]}占总消灭 {trigger["value"]:g}%'
        else:
            extra = [m for m in info["metrics"] if m["key"] != metric["key"]]
            text = f'每 10 分钟{metric["label"]} {trigger["value"]:.2f} 次'
        info.update(metric=metric, metrics=[metric, *extra[:1]])
        if len(examples) < 3 and name not in examples:
            examples.append(name)
        if name in examples:
            reasons.append(name + text)
    return {"title": line[0], "quote": line[1], "votes": groups, "examples": examples,
            "hours": hours, "share_pct": round(100 * hours / total, 2),
            "reason": "，".join(reasons) + "。",
            "rule": "至少两种职责各有达标英雄占全季时长至少两成，合计过半。"
                    "输出看单项技能消灭占比，支援看拯救玩家，重装看控制或拦截。"}
