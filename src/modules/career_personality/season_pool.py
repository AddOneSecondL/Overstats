"""One time allocation per hero, using the existing four-axis F1 matches."""
from __future__ import annotations

from collections import defaultdict
from math import fsum

from .explanation import _card_details
from .mechanics import display_tag, load_f1, match_styles
from .playstyle import SEASON_MIN_HOURS
from .season_performance import mixed_playstyle, season_metrics

# A pool groups similar kits across roles. The evidence is always taken from
# the matched hero's own F1 rows, never from another hero in the same family.
FAMILIES = {
    "机动切入": ("高台空降兵", "落地拆迁队", "后排常驻嘉宾", "近战拆迁办"),
    "控场保护": ("团灭撤销键", "后排门神", "路口收费站", "前排充电站", "路口执勤员", "信号管理员"),
    "正面推进": ("带盾敲门人", "贴脸谈判官", "贴脸续杯客"),
    "远程消耗": ("长街巡警", "提前量预言家", "移动火力点", "空域常住户"),
    "阵地封锁": ("拐角装修队",),
    "团队增援": ("团战导演", "团战节拍器", "空中牵线人", "血条两头忙", "自助医疗站", "急诊摩托队"),
}
FAMILY_BY_KIT = {kit: family for family, kits in FAMILIES.items() for kit in kits}
TITLES = {
    "机动切入": ("后排观光团", "前门留给队友，我去后排打个招呼。"),
    "控场保护": ("团战刹车手", "对面刚喊开团，我先按个暂停。"),
    "正面推进": ("正门拆迁队", "绕什么路，门我已经开好了。"),
    "远程消耗": ("枪线收费员", "从这条街过，先交点血量。"),
    "阵地封锁": ("路口装修队", "这片地刚铺好，欢迎来踩。"),
    "团队增援": ("全队充电宝", "你们尽管往前，续航算我的。"),
    "双线轮换": ("战术双面手", "一套打不通，换个英雄换个解法。"),
    "多面轮换": ("全图自由人", "阵容随时变，我的英雄池跟得上。"),
}
MIN_LEAD = .40
MIN_GAP = .10
MIN_PAIR = .60
EPS = 1e-9


def _skill_source(hero, targets, source_id=None):
    """Find an actual ability with the specified F1 keyword, in priority order."""
    table = load_f1()
    for target in targets:
        for row in table["heroes"][hero["style"]["config_guid"]]:
            if row["kind"] == "Weapon" or (source_id and row["id"] != source_id):
                continue
            for key in row["keys"]:
                if table["keywords"][key] == target:
                    return {"tag": target, "source": row["name"], "source_id": row["id"],
                            "category": row["kind"], "keyword_id": key}
    return None


def _caption(hero, source, exclude=()):
    tag = display_tag(hero, source, exclude=exclude)
    return source["source"] + (" · " + tag if tag else "")


def _classify(hero, statistics):
    if not hero["tagged"] or hero["role_mismatch"]:
        return None
    matches = match_styles([hero], hero["hours"])["matches"]
    if not matches:
        return None
    best = matches[0]
    weapon, skill = (axis["hits"][0]["matches"][0] for axis in best["axes"][2:4])
    style = FAMILY_BY_KIT.get(best["title"])
    # The same tactical-support kit can qualify via sleep or damage amplification.
    if best["title"] == "团战导演" and skill["tag"] == "沉睡":
        style = "控场保护"
    if not style:
        return None
    profile = hero["style"]
    targets = best["axes"][3]["targets"]
    # Flight alone cannot separate a poke hero from a diver. Require mobility,
    # flanking, a dive-oriented profile and an actual movement skill together.
    if (hero["role"] == "输出" and style in ("远程消耗", "正面推进")
            and profile["mobility"] >= .8 and profile["flank"] >= .6
            and profile["tactics"]["放狗"] > .5):
        movement = ("强位移", "主动位移", "位移")
        entry = _skill_source(hero, movement)
        if entry:
            style, skill, targets = "机动切入", entry, movement
    elif best["title"] == "移动火力点" and profile["mobility"] >= .6:
        skill = _skill_source(hero, ("位移",)) or skill
    details = season_metrics(hero, skill["source_id"])
    if not details:
        details = _card_details(hero, (), statistics, preferred_skill=skill["source_id"])
    metric = details[0] if details else None
    if metric:
        # One tag may come from multiple sources (e.g. Blink and Recall).
        linked = next((r["skill"] for r in hero["specialties"] if r["key"] == metric["key"]), None)
        if linked and linked["id"] != skill["source_id"]:
            skill = _skill_source(hero, targets, linked["id"]) or skill
    return {"style": style, "kit": best["title"], "weapon": weapon, "skill": skill,
            "kit_skill": best["axes"][3]["hits"][0]["matches"][0],
            "skill_caption": _caption(hero, skill), "weapon_caption": _caption(hero, weapon, (display_tag(hero, skill),)),
            "metric": metric, "metrics": details}


def _direction(groups, total):
    # A small lead is not a single dominant style. Avoid breaking a tie for
    # second place by spelling when a third family is just as prominent.
    first, second, third = ([g["hours"] / total for g in groups[:3]] + [0, 0])[:3]
    if first >= MIN_LEAD - EPS and first - second >= MIN_GAP - EPS:
        return groups[0]["style"], 1
    if first + second >= MIN_PAIR - EPS and second - third >= MIN_GAP - EPS:
        return "双线轮换", 2
    return "多面轮换", 3


def _examples(groups, names, count):
    """Keep the leading family visible even if no single member ranks first."""
    primary = groups[0]["heroes"]
    picks = primary[:2] if count == 1 else [g["heroes"][0] for g in groups[:count]]
    picks += [name for name in names if name not in picks]
    return picks[:3]


def apply_season_pool(data):
    heroes, total, persona = data["heroes"], data["total_hours"], data["persona"]
    members = defaultdict(list)
    by_name = {h["name"]: h for h in heroes}
    for hero in heroes:
        entry = _classify(hero, data["statistics"])
        hero["season_style"] = entry
        members[entry["style"] if entry else "未归类"].append(hero)
    groups = []
    for style, picked in members.items():
        hours = fsum(h["hours"] for h in picked)
        groups.append({"style": style, "heroes": [h["name"] for h in picked],
                       "hours": hours, "share_pct": round(hours / total * 100, 2)})
    groups.sort(key=lambda g: (-g["hours"], g["style"]))
    persona["rule_version"] = "season-personality-v2"
    pool = data["season_pool"] = {"groups": groups, "direction": None, "examples": [],
                                  "leading_styles": [], "title_source": None,
                                  "min_hero_hours": SEASON_MIN_HOURS,
                                  "eligible_heroes": [h["name"] for h in heroes if h["season_style"]
                                                      and h["hours"] >= SEASON_MIN_HOURS],
                                  "rule": "按职责、子职责、武器和技能匹配打法，结合机动与侧翼倾向，按出场时长合计。"}
    if not groups:
        return
    pool["examples"] = list(by_name)[:3]
    if persona["status"] != "ready":
        return
    if "未归类" in members:
        message = "有英雄的职责或技能待核对，先看看时长。"
        persona.update(status="incomplete_tags", kind="pending", title="英雄档案待补全",
                       summary=message, quote=message, cover_hero=heroes[0]["name"], bonus=None,
                       rule="每位英雄需有可核对的职责和 F1 记录。", explanation=None)
        return
    direction, count = _direction(groups, total)
    examples = _examples(groups, list(by_name), count)
    pool.update(direction=direction, examples=examples, leading_styles=[g["style"] for g in groups[:count]])
    title, quote = TITLES[direction]
    # Within a clear family, a measured playstyle can personalize the title
    # only if the supporting heroes themselves account for a majority of time.
    decision = persona["playstyle"]
    observed = []
    if (count == 1 and decision.get("status") == "matched" and decision["scope"] == "hero"
            and decision["hero"] in groups[0]["heroes"]):
        observed = [v for v in decision["votes"] if v["hero"] in groups[0]["heroes"]]
    use_combat = fsum(v["hours"] for v in observed) > total / 2 + EPS
    source = "season_pool"
    bonus = persona.get("bonus") or {}
    pair = bonus.get("evidence", []) if bonus.get("kind") == "combo" else []
    pair_in_lead = (count == 1 and pair and all(h["name"] in groups[0]["heroes"] for h in pair)
                    and fsum(h["hours"] for h in pair) > total / 2 + EPS)
    mixed = mixed_playstyle(heroes, total) if count > 1 else None
    if use_combat:
        source = "playstyle"
        title, quote = decision["title"], decision["quote"]
        for vote in observed:
            by_name[vote["hero"]]["season_style"]["evidence"] = vote["evidence"]
        examples[:] = [decision["hero"], *[n for n in examples if n != decision["hero"]]][:3]
    elif pair_in_lead:
        source = "hero_pair"
        title, quote = bonus["title"], bonus["quote"]
    elif mixed:
        source = "mixed_playstyle"
        pool["mixed_playstyle"] = mixed
        title, quote = mixed["title"], mixed["quote"]
        examples[:] = list(dict.fromkeys([*mixed["examples"], *examples]))[:3]
    pool["title_source"] = source
    if decision.get("status") == "matched":
        decision["explanation"] = persona["explanation"]
    reason = "、".join(f'{g["style"]} {g["share_pct"]:g}%' for g in groups[:count])
    if use_combat:
        reason += "，" + decision["rule"]
    elif pair_in_lead:
        reason += "，" + bonus["summary"]
    elif mixed:
        reason += "。" + mixed["reason"]
    persona.update(kind=source, title=title, quote=quote, cover_hero=examples[0],
                   summary=reason, rule=pool["rule"] + (decision["rule"] if use_combat else mixed["rule"] if mixed else ""),
                   explanation={"basis": source, "examples": examples,
                                "context": f'{data["mode_label"]}共使用 {len(heroes)} 位英雄。', "reason": reason})
