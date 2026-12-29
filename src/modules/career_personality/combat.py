"""Career-level comparisons independent of player identity and network calls."""
from __future__ import annotations

from collections import defaultdict
from math import fsum

from .averages import MIN_COMPARE, SAMPLE_SCOPE
from .mechanics import load_f1
from .specialties import relative_delta

MIN_HOURS = 5
MIN_GAP = 10

# Group only tags that describe an actual property of the ability.
# "可净化" is a dispellable effect and cannot grant credit for cleansing.
TOOLS = {
    "位移与飞行": "位移 主动位移 强位移 飞行 强飞行",
    "限制与控制": "沉睡 定身 限制 弱效限制 击晕 击晕* 击倒 挪移 侵入",
    "屏障与拦截": "屏障 强效屏障 泡泡盾 拦截射弹 拦截射弹*",
    "增幅与强化": "增幅输出 强效增幅 增幅输入 治疗增幅上限 叠加增益",
    "净化与相移": "相移 弱效净化 弱效净化* 强效净化 完美净化",
    "视野与侦察": "显示位置 强显示位置 显示生命值",
}


def pool_depth(heroes, total):
    if not total:
        return {}
    # Number of equally played heroes that would give the same concentration.
    diversity = 1 / fsum((h["hours"] / total) ** 2 for h in heroes)
    top, hours = [], 0
    for h in heroes:
        hours += h["hours"]
        top.append(h["name"])
        if hours >= .8 * total:
            break
    return {"effective_heroes": round(diversity, 2), "core_80": top,
            "core_hours": hours, "core_share_pct": round(100 * hours / total, 2)}


def tool_coverage(heroes, total):
    table = load_f1()
    lead = heroes[0] if len(heroes) > 1 and heroes[0]["hours"] > heroes[1]["hours"] else None
    samples = []
    for hero in heroes:
        if hero["role_mismatch"]:
            continue
        sources = {}
        for row in table["heroes"].get(hero["style"].get("config_guid"), ()):
            for key in row["keys"]:
                sources.setdefault(table["keywords"][key], row["name"])
        if sources:
            samples.append((hero, sources))
    covered = sum(h["hours"] for h, _ in samples)
    groups = []
    for label, tags in TOOLS.items():
        entries = []
        for hero, sources in samples:
            tag = next((t for t in tags.split() if t in sources), None)
            if tag is not None:
                entries.append({"hero": hero["name"], "hours": hero["hours"],
                                "tag": tag, "source": sources[tag]})
        hours = sum(e["hours"] for e in entries)
        remaining = None
        lead_present = lead and any(e["hero"] == lead["name"] for e in entries)
        if lead and covered == total and total > lead["hours"]:
            rest = hours - (lead["hours"] if lead_present else 0)
            remaining = round(100 * rest / (total - lead["hours"]), 2)
        groups.append({"label": label, "hours": hours, "hits": entries,
                       "share_pct": round(100 * hours / covered, 2) if covered else None,
                       "without_lead_pct": remaining})
    decreases = [g for g in groups if g["without_lead_pct"] is not None and g["share_pct"] > g["without_lead_pct"]]
    dependence = None
    if decreases:
        gap = max(decreases, key=lambda g: g["share_pct"] - g["without_lead_pct"])
        dependence = {"label": gap["label"], "drop_pp": round(gap["share_pct"] - gap["without_lead_pct"], 2),
                      "remaining": [hit["hero"] for hit in gap["hits"] if hit["hero"] != lead["name"]]}
    return {"covered_hours": covered, "total_hours": total, "lead": lead["name"] if lead else None,
            "dependence": dependence,
            "groups": groups, "exclusive": [g["label"] for g in groups
                                          if g["hours"] and g["without_lead_pct"] == 0]}


def _other_heroes(heroes, statistics):
    """Compare only a player's own other same-role heroes, excluding the focus."""
    by_name = {h["name"]: h for h in heroes}
    pools = defaultdict(list)
    for row in statistics:
        hero = by_name[row["hero"]]
        if row["personal"] is not None and hero["role"]:
            pools[hero["role"], row["axis"]].append((hero, row["personal"]))
    for row in statistics:
        hero = by_name[row["hero"]]
        others = [(h, v) for h, v in pools[hero["role"], row["axis"]] if h["name"] != row["hero"]]
        hours = sum(h["hours"] for h, _ in others)
        if hours < MIN_HOURS or row["personal"] is None:
            continue
        mean = fsum(h["hours"] * v for h, v in others) / hours
        row["other_role_mean"] = {"value": round(mean, 4), "heroes": len(others), "hours": hours,
                                  "delta_pct": relative_delta(row["personal"], mean)}


def _measured(hero, common, allow):
    """An independent sub-title with two corroborating, same-hero comparisons."""
    if not allow or hero["hours"] < MIN_HOURS or hero["role_mismatch"]:
        return None
    valid = {r["axis"]: r for r in common if r.get("relative_to_reference_pct") is not None}
    high = {label for label, r in valid.items() if r["relative_to_reference_pct"] >= MIN_GAP}
    offense = {"伤害", "消灭"} <= high
    support = hero["role"] == "支援" and {"治疗", "助攻"} <= high
    if offense and support:
        title, labels = "红蓝血条都管", ["伤害", "消灭", "治疗", "助攻"]
    elif offense:
        title, labels = "火力全勤奖", ["伤害", "消灭"]
    elif support:
        title, labels = "团战续费员", ["治疗", "助攻"]
    elif {"消灭", "助攻"} <= high:
        title, labels = "集火合伙人", ["消灭", "助攻"]
    elif hero["role"] == "支援" and {"伤害", "治疗"} <= high:
        title, labels = "两头都在忙", ["伤害", "治疗"]
    else:
        return None
    evidence = [{"axis": label, "delta_pct": valid[label]["relative_to_reference_pct"],
                 "personal": valid[label]["personal"], "median": valid[label]["reference"]} for label in labels]
    return {"hero": hero["name"], "title": title, "evidence": evidence,
            "rule": f"该英雄至少 {MIN_HOURS} 小时，所列每10分钟数据均比同英雄同模式中位数高至少 {MIN_GAP}%。"}


def comparison_rollup(heroes, statistics):
    """Compare to a time-weighted basket of medians with exactly the same hero mix."""
    by_name = {h["name"]: h for h in heroes}
    groups = defaultdict(list)
    for row in statistics:
        h = by_name[row["hero"]]
        if row["relative_to_reference_pct"] is None or h["role_mismatch"]:
            continue
        if row["axis"] == "治疗" and h["role"] != "支援":
            continue
        groups[row["axis"]].append((h["hours"], row))
    result = []
    for axis, entries in groups.items():
        hours = sum(w for w, _ in entries)
        actual = fsum(w * r["personal"] for w, r in entries) / hours
        base = fsum(w * r["reference"] for w, r in entries) / hours
        result.append({"axis": axis, "hours": hours, "hero_count": len(entries),
                       "personal_mean": round(actual, 2), "weighted_median_reference": round(base, 2),
                       "delta_pct": relative_delta(actual, base),
                       "scope": "支援" if axis == "治疗" else "全部职责"})
    return result


def analyze_combat(heroes, statistics, persona, total, focus=None):
    _other_heroes(heroes, statistics)
    groups = defaultdict(list)
    for r in statistics:
        groups[r["hero"]].append(r)
    for h in heroes:
        h["measured"] = _measured(h, groups[h["name"]], persona["status"] == "ready")
    primary = focus or (persona.get("anchors") or [h["name"] for h in heroes[:1]] or [None])[0]
    # List all heroes in JSON. The image uses a pinned hero or three most relevant ones.
    featured = [primary] if focus else list(dict.fromkeys([primary] + [h["name"] for h in heroes]))[:3]
    featured = [name for name in featured if name]
    main = next((h for h in heroes if h["name"] == primary), None)
    return {
        "focus": primary, "featured": featured, "pinned": bool(focus),
        "measured": main["measured"] if main else None,
        "rollup": comparison_rollup(heroes, statistics),
        "sample": {"status": "not_requested", "scope": SAMPLE_SCOPE, "min_compare": MIN_COMPARE},
        "coverage": {
            "specialty_hours": sum(h["hours"] for h in heroes if h["specialties"]),
            "per_ten_hours": sum(h["hours"] for h in heroes if any(
                r.get("per_ten") is not None and not r.get("rate_caution") for r in h["specialties"])),
            "total_hours": total,
        },
    }
