"""Career-level comparisons independent of player identity and network calls."""
from __future__ import annotations

from collections import defaultdict
from math import fsum, isclose

from .mechanics import load_f1
from .playstyle import MIN_HOURS, SEASON_MIN_HOURS, apply_playstyle
from .specialties import relative_delta
from .titles import EVENT_LINES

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
        if hours * 5 >= 4 * total or isclose(hours * 5, 4 * total):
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
        if lead and isclose(covered, total) and total > lead["hours"]:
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
        if row["personal"] is not None and hero["role"] and not hero["role_mismatch"]:
            pools[hero["role"], row["axis"]].append((hero, row["personal"]))
    for row in statistics:
        hero = by_name[row["hero"]]
        others = [(h, v) for h, v in pools[hero["role"], row["axis"]] if h["name"] != row["hero"]]
        hours = sum(h["hours"] for h, _ in others)
        if hours < MIN_HOURS or row["personal"] is None or hero["role_mismatch"]:
            continue
        mean = fsum(h["hours"] * v for h, v in others) / hours
        row["other_role_mean"] = {"value": round(mean, 4), "heroes": len(others), "hours": hours,
                                  "delta_pct": relative_delta(row["personal"], mean)}


def _win_rates(heroes):
    """Weight upstream hero win rates by games, never by rounded hours or wins."""
    pools = defaultdict(list)
    for h in heroes:
        record = h["record"]
        if h["role"] and not h["role_mismatch"] and record.get("games") and "win_rate" in record:
            pools[h["role"]].append(h)
    for pool in pools.values():
        for hero in pool:
            others = [h for h in pool if h is not hero]
            hours = sum(h["hours"] for h in others)
            if hours < MIN_HOURS or hero["hours"] < MIN_HOURS:
                continue
            games = sum(h["record"]["games"] for h in others)
            mean = fsum(h["record"]["games"] * h["record"]["win_rate"] for h in others) / games
            hero["record"]["other_role_win_rate"] = {
                "value": round(mean, 2), "heroes": len(others), "games": games, "hours": hours,
                "difference_pp": round(hero["record"]["win_rate"] - mean, 2)}


def _benchmark_split(hero, common):
    """Find a stat where the two comparisons point in opposite directions."""
    if hero["hours"] < MIN_HOURS:
        return None
    candidates = []
    for row in common:
        ref = row["relative_to_reference_pct"]
        own = (row.get("other_role_mean") or {}).get("delta_pct")
        if row["axis"] == "治疗" and hero["role"] != "支援":
            continue
        if ref is not None and own is not None and ref * own < 0 and min(abs(ref), abs(own)) >= 1:
            candidates.append({"axis": row["axis"], "vs_median_pct": ref, "vs_other_role_pct": own})
    return max(candidates, key=lambda r: abs(r["vs_median_pct"] - r["vs_other_role_pct"]), default=None)


def _measured(hero, common, allow):
    """An independent sub-title with two corroborating, same-hero comparisons."""
    if not allow or hero["hours"] < MIN_HOURS or hero["role_mismatch"]:
        return None
    valid = {r["axis"]: r for r in common if r.get("relative_to_reference_pct") is not None}
    high = {label for label, r in valid.items()
            if r["personal"] * 100 >= r["reference"] * (100 + MIN_GAP)}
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


def _influence(entries, hours, actual, base):
    """Which single removal changes the normalized comparison the most?"""
    if len(entries) < 2:
        return None
    weighted = fsum(w * r["personal"] for w, r in entries)
    expected = fsum(w * r["reference"] for w, r in entries)
    candidates = []
    for w, row in entries:
        if w < MIN_HOURS or hours - w < MIN_HOURS:
            continue
        remaining_base = expected - w * row["reference"]
        if remaining_base <= 0:
            continue
        remaining_ratio = (weighted - w * row["personal"]) / remaining_base
        shift = 100 * (remaining_ratio - actual / base)
        if abs(shift) >= .1:
            candidates.append((abs(shift), {"hero": row["hero"], "hours": w, "remaining_hours": hours - w,
                                            "change_pp": round(shift, 2),
                                            "without_hero_pct": round(100 * (remaining_ratio - 1), 2)}))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    if not candidates or (len(candidates) > 1 and isclose(candidates[0][0], candidates[1][0])):
        return None
    return candidates[0][1]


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
                       "above_median": sum(r["personal"] > r["reference"] for _, r in entries),
                       "below_median": sum(r["personal"] < r["reference"] for _, r in entries),
                       "impact": _influence(entries, hours, actual, base),
                       "scope": "支援" if axis == "治疗" else "全部职责"})
    return result


def _tempo(hero, heroes, groups):
    """Durations and final-blow share compared with the same player's other picks."""
    if not hero or not hero["role"] or hero["role_mismatch"]:
        return []
    peers = [h for h in heroes if h is not hero and h["role"] == hero["role"] and not h["role_mismatch"]]
    output = []
    for label, value in hero["objective_seconds"].items():
        available = [h for h in peers if label in h["objective_seconds"]]
        hours = sum(h["hours"] for h in available)
        mean = (fsum(h["objective_seconds"][label] * h["hours"] for h in available) / hours
                if hours >= MIN_HOURS else None)
        output.append({"label": label, "unit": "秒/10分钟", "value": value,
                       "other_role_mean": round(mean, 2) if mean is not None else None, "hours": hours,
                       "difference": round(value - mean, 2) if mean is not None else None})

    def finals(h):
        values = {r["axis"]: r["personal"] for r in groups[h["name"]]}
        elims, final = values.get("消灭"), values.get("最后一击")
        if elims and final is not None and final <= elims:
            return final, elims
        return None

    own = finals(hero)
    if own:
        value = 100 * own[0] / own[1]
        others = [(h["hours"], pair) for h in peers if (pair := finals(h))]
        hours = sum(w for w, _ in others)
        # Divide the two weighted totals, never average percentages.
        mean = (100 * fsum(w * r[0] for w, r in others) / fsum(w * r[1] for w, r in others)
                if hours >= MIN_HOURS else None)
        output.append({"label": "最后一击占消灭", "unit": "%", "value": round(value, 2),
                       "other_role_mean": round(mean, 2) if mean is not None else None, "hours": hours,
                       "difference": round(value - mean, 2) if mean is not None else None})
    return output


def _specialty_context(hero, common, seasonal):
    """Compare each ability with the same hero's total in the same unit."""
    if hero["role_mismatch"]:
        return None
    personal = {r["axis"]: r["personal"] for r in common}
    min_hours = SEASON_MIN_HOURS if seasonal else MIN_HOURS
    choices = []
    for row in hero["specialties"]:
        per_game = "per_ten" not in row and "per_game" in row
        rate = row.get("per_game" if per_game else "per_ten")
        totals = hero.get("per_game_totals", {}) if per_game else personal
        if rate is None or row.get("rate_caution") or row.get("unit_caution") or not row["skill"]:
            continue
        # Independent skill counters may register the same elimination. Compare
        # each one to the matching overall counter and never add these ratios.
        for axis, suffix in (("消灭", "消灭"), ("助攻", "助攻"), ("治疗", "治疗量")):
            base = totals.get(axis)
            if not row["key"].endswith(suffix) or base is None:
                continue
            if seasonal and rate > base:
                row["rate_caution"] = "该项高于同单位的英雄总量，不作为实战依据。"
            elif base and rate <= base:
                row["relative_to_hero"] = {"axis": axis, "personal": base,
                                           "unit": "场均" if per_game else "每10分钟",
                                           "per_100": round(rate / base * 100, 2)}
            break
        if rate > 0 and not row.get("rate_caution"):
            line = EVENT_LINES.get((hero["name"], row["key"]))
            per_ten = row.get("per_ten_from_games") if per_game else rate
            if line and hero["hours"] >= min_hours and per_ten and per_ten >= .01:
                row["event"] = {"seconds_per_event": round(600 / per_ten, 2), "line": line}
            choices.append(row)
    if not choices:
        return None
    return max(choices, key=lambda r: (bool(r["persona_tags"]), "event" in r))["key"]


def analyze_combat(heroes, statistics, persona, total, focus=None, *, seasonal=False):
    _other_heroes(heroes, statistics)
    _win_rates(heroes)
    groups = defaultdict(list)
    for r in statistics:
        groups[r["hero"]].append(r)
    for h in heroes:
        h["measured"] = _measured(h, groups[h["name"]], persona["status"] == "ready")
        h["spotlight_key"] = _specialty_context(h, groups[h["name"]], seasonal)
        h["benchmark_split"] = _benchmark_split(h, groups[h["name"]])
    return {
        "focus": focus, "pinned": bool(focus), "rollup": comparison_rollup(heroes, statistics),
        "coverage": {
            "specialty_hours": sum(h["hours"] for h in heroes if h["specialties"]),
            "per_ten_hours": sum(h["hours"] for h in heroes if any(
                r.get("per_ten") is not None and not r.get("rate_caution") for r in h["specialties"])),
            "total_hours": total,
        },
    }


def finalize_persona(data):
    """The selected hero may change the drill-down, never the main decision."""
    apply_playstyle(data)
    if data.get("scope") == "season":
        from .season_pool import apply_season_pool
        apply_season_pool(data)
    combat, heroes = data["combat"], data["heroes"]
    primary = combat["focus"] if combat["pinned"] else data["persona"].get("cover_hero")
    if not primary and heroes:
        primary = heroes[0]["name"]
    main = next((h for h in heroes if h["name"] == primary), None)
    names = [primary] if primary else []
    if not combat["pinned"] and data.get("season_pool"):
        names = data["season_pool"]["examples"]
    elif not combat["pinned"]:
        names.extend(h["name"] for h in heroes if h["name"] != primary)
    groups = defaultdict(list)
    for row in data["statistics"]:
        groups[row["hero"]].append(row)
    combat.update(focus=primary, featured=names[:3], measured=main["measured"] if main else None,
                  tempo=_tempo(main, heroes, groups))
