"""Deterministic main-title selection. One vote per sufficiently played hero.

Use same-hero comparisons for the shape of play. A hero's kit supplies context;
an ability tag alone never counts as an observed event.
"""
from __future__ import annotations

from collections import defaultdict
from math import fsum, isclose, isfinite

from .explanation import explain_persona
from .mechanics import match_styles
from .titles import EVENT_TITLES, HERO_LINES, KIT_LINES, PLAY_TITLES, SKILL_TITLES

MIN_HOURS = 5
SEASON_MIN_HOURS = 2
MIN_SHARE = .20
MIN_LOCAL_RECORDS = 10
# Dampen large percentages from nearly-zero baselines before comparing axes.
FLOORS = {"伤害": 1000, "消灭": 5, "助攻": 4, "治疗": 2000, "存活": 1}


def _metric(label, value, unit, *, reference=None, **details):
    reading = {"label": label, "value": value, "unit": unit, **details}
    if reference is not None and reference > 0:
        reading.update(reference=reference, delta_pct=round((value / reference - 1) * 100, 2))
    return reading


def _compared(label, value, median, scope="hero"):
    return _metric(label, value, "每10分钟" if scope == "hero" else "雷达原值",
                   reference=median, basis=scope + "_median")


def _signal(reading):
    """Bound relative influence, not the actual values shown to the player."""
    diff = reading["value"] - reading["reference"]
    scale = max(FLOORS[reading["label"]], reading["reference"])
    return round(max(-.75, min(.75, diff / scale)), 8)


def _pick(key, weight, evidence, rule, *, custom=None):
    return {"key": key, "strength": min(weight, 1.0), "evidence": evidence,
            "rule": rule, "custom": custom}


def _pattern(role, metrics):
    """Within-hero or within-role contrasts. Never substitute a missing axis."""
    values = {k: _signal(v) for k, v in metrics.items() if k in FLOORS}
    dmg, elims, aids, heal = (values.get(k) for k in ("伤害", "消灭", "助攻", "治疗"))

    def choose(key, weight, labels, rule):
        return _pick(key, weight, [metrics[k] for k in labels], rule)

    if role == "支援" and dmg is not None and heal is not None:
        # Compare the two jobs directly, with eliminations/assists as corroboration.
        attack = dmg if elims is None else .65 * dmg + .35 * elims
        care = heal if aids is None else .65 * heal + .35 * aids
        separation = round(attack - care, 8)
        if abs(separation) >= .15 and (max(attack, care) >= .05 or abs(separation) >= .30):
            if separation > 0:
                pair = ("伤害", "消灭") if elims is not None and min(dmg, elims) >= .1 else ("伤害", "治疗")
                key = "assault"
            else:
                pair = ("治疗", "助攻") if aids is not None and min(heal, aids) >= .1 else ("治疗", "伤害")
                key = "sustain"
            if abs(dmg - heal) < .10 and elims is not None and aids is not None:
                pair = ("消灭", "助攻") if separation > 0 else ("助攻", "消灭")
            return choose(key, .64 + .3 * abs(separation), pair,
                          "伤害、消灭与治疗、助攻分别对照中位数，两组相对偏移相差至少 15 个百分点。")
        if min(dmg, heal) >= .1:
            return choose("balance", .67 + .22 * min(dmg, heal), ("伤害", "治疗"),
                          "伤害和治疗均高于中位数至少 10%，两组表现接近。")

    if aids is not None and aids >= .15:
        other = "消灭" if elims is not None else "伤害" if dmg is not None else None
        if other and round(aids - values[other], 8) >= .2:
            return choose("assist", .62 + .25 * (aids - values[other]), ("助攻", other),
                          "助攻的相对偏移比消灭或伤害高至少 20 个百分点。")
    if role == "支援" and heal is not None and aids is not None and min(heal, aids) >= .1:
        return choose("sustain", .63 + .23 * min(heal, aids), ("治疗", "助攻"),
                      "治疗和助攻均高于中位数至少 10%。")
    if dmg is not None and elims is not None:
        # Credited eliminations include assists by damage. Only an actual
        # final-blow count in _tempo can justify a finishing title.
        gap = round(elims - dmg, 8)
        if elims >= .15 and gap >= .20:
            return choose("participation", min(.81, .63 + .23 * gap), ("消灭", "伤害"),
                          "消灭的相对偏移比伤害高至少 20 个百分点。")
        if dmg >= .15 and gap <= -.20:
            return choose("pressure", min(.81, .63 - .23 * gap), ("伤害", "消灭"),
                          "伤害高于中位数至少 15%，相对偏移比消灭高至少 20 个百分点。")
        if min(dmg, elims) >= .10:
            return choose("assault", .62 + .25 * max(dmg, elims), ("伤害", "消灭"),
                          "伤害和消灭均高于中位数至少 10%。")
    return None


def _tempo(hero, rows):
    times = hero["objective_seconds"]
    point, contest = times.get("目标攻防时间"), times.get("目标争夺时间")
    if point is not None and contest is not None and point >= 75 and contest >= 35:
        yield _pick("objective", .86 + min(.10, (point - 75) / 600), [
            _metric("目标攻防", point, "秒/10分钟"), _metric("目标争夺", contest, "秒/10分钟")],
            "每 10 分钟目标攻防至少 75 秒，目标争夺至少 35 秒，两项单独计算。")

    values = {k: r["personal"] for k, r in rows.items()}
    elims, final, solo = (values.get(k) for k in ("消灭", "最后一击", "单独消灭"))
    if elims and elims >= 5 and final is not None and final <= elims:
        finish = _metric("最后一击占比", round(100 * final / elims, 2), "%",
                         numerator=final, denominator=elims)
        if solo is not None and solo <= final and solo / elims >= .13 and final / elims >= .50:
            yield _pick("solo", .91, [
                _metric("单独消灭占比", round(100 * solo / elims, 2), "%", numerator=solo, denominator=elims),
                finish], "每 10 分钟至少 5 次消灭，单独消灭占比至少 13%，最后一击占比至少 50%。")
        elif final / elims >= .58:
            yield _pick("finish", .84, [finish, _metric("最后一击", final, "次/10分钟")],
                        "每 10 分钟至少 5 次消灭，最后一击占消灭至少 58%。")

    deaths = values.get("阵亡")
    survival = next((r for r in hero["radar_axes"] if r["axis"] == "存活" and r["median"]
                     and isfinite(r["personal"] / r["median"] * 100)), None)
    if survival and deaths is not None and deaths <= 4:
        reading = _compared("存活", survival["personal"], survival["median"], "hero_radar")
        if _signal(reading) >= .25:
            yield _pick("survive", .82, [reading, _metric("阵亡", deaths, "次/10分钟")],
                        "存活雷达比同英雄中位数高至少 25%，且每 10 分钟阵亡不超过 4 次。")


def _skill_fraction(hero, row):
    """Use the original F1 category for counters without authored exceptions."""
    specific = SKILL_TITLES.get((hero["name"], row["key"]))
    if specific:
        return specific
    part, skill = row.get("relative_to_hero"), row["skill"]
    if not part or (part["axis"] == "治疗" and hero["role"] != "支援"):
        return None
    if skill["category"] == "UltimateAbility":
        return .35, "大招承包商", f'每到「{skill["name"]}」登场，就轮到我加戏了。'
    if skill["category"] == "Ability":
        if part["axis"] == "治疗":
            return .55, "专科急诊室", f'挂号请找「{skill["name"]}」，今天它值班。'
        return .55, "一招鲜掌柜", f'「{skill["name"]}」这道招牌菜，趁热上。'
    # An ordinary weapon naturally accounts for most of some heroes' output.
    # Such a fraction alone says little about the player's decisions.
    return None


def _skills(hero):
    """Link one F1 skill to a measured event rate or a same-unit fraction."""
    for r in hero["specialties"]:
        per_game = "per_ten" not in r and "per_game" in r
        rate = r.get("per_game" if per_game else "per_ten")
        if not rate or not r.get("skill") or r.get("rate_caution") or r.get("unit_caution"):
            continue
        key = (hero["name"], r["key"])
        event, fraction = EVENT_TITLES.get(key), _skill_fraction(hero, r)
        if not event and not fraction:
            continue
        label = r["label"]
        unit = ("点" if label.endswith("治疗量") else "次") + ("/场" if per_game else "/10分钟")
        metric = _metric(label, rate, unit, skill=r["skill"]["name"], skill_id=r["skill"]["id"])
        sample = {} if per_game else r.get("sample_mean") or {}
        # Mixed records may corroborate a substantial personal share. A large
        # percentage against a small base cannot create a specialty on its own.
        reliable = (sample.get("status") == "comparable" and sample["sample_count"] >= MIN_LOCAL_RECORDS
                    and sample["value"] >= 1 and sample["delta_pct"] >= 25)
        event_rate = r.get("per_ten_from_games") if per_game else rate
        if event and event_rate and event_rate >= event[0]:
            trigger = {**metric, "counter": r["key"], "minimum": event[0]}
            if per_game:
                trigger.update(unit="次/10分钟", value=event_rate, basis="statAveCount", per_game=rate)
            evidence = [trigger]
            if r.get("total") and "total" not in r["conflicts"]:
                evidence.append(_metric("生涯累计", r["total"], "次"))
            elif r.get("peak") and not r.get("peak_caution"):
                evidence.append(_metric("单场最多", r["peak"], "次"))
            yield _pick("skill", .97 + .03 * min(1, event_rate / event[0] - 1), evidence,
                        f"每 10 分钟{label}至少 {event[0]} 次。", custom=event[1:])
        part = r.get("relative_to_hero")
        if not fraction or not part or part["personal"] < (1000 if part["axis"] == "治疗" else 5):
            continue
        ratio = rate / part["personal"]
        minimum = fraction[0]
        if ratio < minimum and not (reliable and ratio >= minimum * .8):
            continue
        share = _metric(f'占总{part["axis"]}', round(ratio * 100, 2), "%",
                        numerator=rate, denominator=part["personal"])
        if ratio >= minimum:
            rule = f'{label}占该英雄总{part["axis"]}至少 {minimum:.0%}。'
        else:
            rule = (f'{label}占该英雄总{part["axis"]}至少 {minimum * .8:.0%}，'
                    f'且比至少 {MIN_LOCAL_RECORDS} 条本地同英雄记录的均值高至少 25%。')
            metric.update(reference=sample["value"], delta_pct=sample["delta_pct"],
                          sample_count=sample["sample_count"], basis="local_mean")
        yield _pick("skill", .94 + .06 * ratio, [metric, share], rule, custom=fraction[1:])


def _hero_vote(hero, rows):
    verified = {name: _compared(name, r["personal"], r["reference"])
                for name, r in rows.items() if r.get("status") == "comparable" and r.get("reference")}
    choices = [*_skills(hero), *_tempo(hero, rows)]
    pattern = _pattern(hero["role"], verified)
    if pattern:
        choices.append(pattern)
    # Equal strength must not depend on the upstream ordering of specialty rows.
    return max(choices, key=lambda v: (v["strength"], v["evidence"][0]["label"]), default=None)


def _kit_fits(axes):
    fits = defaultdict(int)
    for axis in axes:
        for hit in axis["hits"]:
            fits[hit["hero"]] += axis["weight"]
    return fits


def _wording(hero, key, custom):
    """Choose a line only after voting. The representative may have a different
    weapon or subrole from the dominant kit in the player's whole hero pool."""
    if custom:
        return custom, None
    personal = HERO_LINES.get((hero["name"], key))
    if personal:
        return personal, None
    if key in KIT_LINES:
        matches = match_styles([hero], hero["hours"])["matches"]
        if matches:
            style = matches[0]["title"]
            line = KIT_LINES[key].get(style)
            if line:
                return line, style
    return PLAY_TITLES[key][hero["role"]], None


def _decision(heroes, axes, rows, roles=(), *, seasonal=False):
    """One vote per hero. Season-wide representativeness is checked in season_pool."""
    total = fsum(h["hours"] for h in heroes)
    min_hours = SEASON_MIN_HOURS if seasonal else MIN_HOURS
    fits = _kit_fits(axes)
    votes = defaultdict(list)
    observed = False
    for hero in heroes:
        if (hero["hours"] < min_hours or hero["role_mismatch"] or not hero["tagged"]
                or not hero["role"]):
            continue
        common = rows[hero["name"]]
        if sum(r.get("status") == "comparable" for r in common.values()) >= 2:
            observed = True
        vote = _hero_vote(hero, common)
        if not vote:
            continue
        kit = fits[hero["name"]]
        points = hero["hours"] * vote["strength"] * (.80 + .20 * kit / 100)
        # Specialty titles are specific to a particular counter. Do not pool
        # e.g. Ana's sleep events with Mercy's resurrections.
        category = (hero["role"], vote["key"], vote["custom"],
                    vote["evidence"][0].get("skill_id") if vote["custom"] else None)
        votes[category].append((points, hero, vote, kit))

    ranking = []
    for (role, key, custom, _), entries in votes.items():
        hours = fsum(h["hours"] for _, h, _, _ in entries)
        if not seasonal and hours < total * MIN_SHARE:
            continue
        score = fsum(p for p, _, _, _ in entries)
        ranking.append((score, hours, role, key, custom, entries))
    ranking.sort(key=lambda row: (row[0], row[1]), reverse=True)
    if ranking:
        if len(ranking) > 1 and isclose(ranking[0][0], ranking[1][0]):
            return {"status": "tied"}
        score, hours, role, key, custom, entries = ranking[0]
        _, example, explain, _ = max(entries, key=lambda v: v[0])
        name = example["name"]
        (title, quote), wording_kit = _wording(example, key, custom)
        return {"status": "matched", "key": key, "scope": "hero", "hero": name, "role": role,
                "wording_kit": wording_kit,
                "title": title, "quote": quote, "hours": hours, "share_pct": round(hours * 100 / total, 2),
                "rule": explain["rule"], "evidence": explain["evidence"],
                "vote_points": round(score, 3),
                "votes": [{"hero": h["name"], "hours": h["hours"], "kit_fit": fit,
                           "strength": round(v["strength"], 4), "points": round(p, 3),
                           "evidence": v["evidence"]}
                          for p, h, v, fit in entries]}

    # The role chart has its own scale. Use it only as a fallback for a clear
    # majority role, never as if it were one hero's measurement.
    for r in roles:
        same = [h for h in heroes if not h["role_mismatch"] and h["role"] == r["role"]]
        hours = fsum(h["hours"] for h in same)
        if hours <= total * .5 or hours < MIN_HOURS:
            continue
        metrics = {m["axis"]: _compared(m["axis"], m["personal"], m["median"], "role")
                   for m in r["axes"] if m["median"] and m["delta_pct"] is not None}
        vote = _pattern(r["role"], metrics)
        if vote:
            title, quote = PLAY_TITLES[vote["key"]][r["role"]]
            return {"status": "matched", "key": vote["key"], "scope": "role",
                    "hero": same[0]["name"], "role": r["role"], "title": title, "quote": quote,
                    "hours": hours, "share_pct": round(hours * 100 / total, 2),
                    "rule": vote["rule"], "evidence": vote["evidence"]}
    return {"status": "no_clear_pattern" if observed else "insufficient"}


def apply_playstyle(data):
    """Resolve the primary title after the records and optional references exist."""
    p = data["persona"]
    if p["status"] != "ready":
        return
    # Keep the four-part result stable so optional reference refreshes and
    # repeated renders cannot feed the output of one pass back into the next.
    base = p.setdefault("pool_match", {k: p[k] for k in ("kind", "title", "quote", "summary", "rule")})
    p["score_kind"] = "pool_match"
    p.update(base)
    rows = defaultdict(dict)
    for row in data["statistics"]:
        rows[row["hero"]][row["axis"]] = row
    heroes = data["heroes"]
    combat = data["combat"]
    seasonal = data.get("scope") == "season"
    choice = _decision(heroes, p["evidence"], rows, combat.get("role_radar", ()), seasonal=seasonal)
    p["playstyle"] = choice
    p["cover_hero"] = p["anchors"][0]
    if choice["status"] == "matched":
        p.update(kind="playstyle", title=choice["title"], quote=choice["quote"],
                 cover_hero=choice["hero"], summary=choice["rule"],
                 rule="每位英雄只投一次，按时长、实战特征和职责、子职责、武器、技能匹配度加权。")
    p["explanation"] = explain_persona(data)
    # The old alternate must also exclude the lead's performance. The upstream
    # role radar includes that hero and cannot be reused for this calculation.
    alternate = p.get("alternate")
    if alternate:
        saved = alternate.setdefault("pool_match", {k: alternate[k] for k in ("title", "quote")})
        alternate.update(saved)
        rest = [h for h in heroes if h["name"] != alternate["excluded_hero"]]
        alt = _decision(rest, alternate["axes"], rows, seasonal=seasonal)
        alternate["playstyle"] = alt
        if alt["status"] == "matched":
            alternate.update(title=alt["title"], quote=alt["quote"])
