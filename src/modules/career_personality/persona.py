"""Deterministic title selection from validated, descending hero hours."""
from __future__ import annotations

from .mechanics import match_styles
from .titles import PAIRS, SIGNATURES

VERSION = "career-personality-v3"
MIN_PERSONA_HOURS = 10
MAIN = 50
PAIR_EACH, PAIR_TOTAL = 15, 45


def _share(hours, total):
    return f"{hours / total:.1%}".replace(".0%", "%")


def _bonus(heroes, total, *, seasonal=False):
    """Bonus titles never change the scoring or break ties."""
    lead = heroes[0]

    def award(kind, label, text, subjects, rule, summary):
        title, quote = text
        return {
            "kind": kind, "label": label, "title": title, "quote": quote,
            "summary": summary, "rule": rule,
            "evidence": [{"name": name, "hours": hours, "total_hours": total,
                          "share_pct": round(100 * hours / total, 2)} for name, hours in subjects],
        }

    name, hours = lead["name"], lead["hours"]
    period = "本赛季" if seasonal else "生涯"
    if (name in SIGNATURES and hours * 100 >= MAIN * total
            and (len(heroes) == 1 or hours > heroes[1]["hours"])):
        return award("signature", "本命专属", SIGNATURES[name], [(name, hours)],
                     f"时长单独第一，占比至少 {MAIN}%",
                     f"{name}玩了 {round(hours, 2):g} 小时，独占你的{period}时长 {_share(hours, total)}。")

    # Never use alphabetical order to choose between tied runners-up.
    if len(heroes) >= 2 and (len(heroes) == 2 or heroes[1]["hours"] > heroes[2]["hours"]):
        other = heroes[1]
        pair = PAIRS.get(frozenset((name, other["name"])))
        combined = hours + other["hours"]
        if pair and other["hours"] * 100 >= PAIR_EACH * total and combined * 100 >= PAIR_TOTAL * total:
            return award("combo", "双英雄彩蛋", pair, [(name, hours), (other["name"], other["hours"])],
                         f"前两名命中组合，各占至少 {PAIR_EACH}%，合计至少 {PAIR_TOTAL}%",
                         f"{name}和{other['name']}包揽前两名，合计 {round(combined, 2):g} 小时，占 {_share(combined, total)}。")

    return None


def build_persona(heroes, total, pool, *, complete, seasonal=False):
    base = {"rule_version": VERSION, "bonus": None, "alternate": None, "evidence": [], "chips": []}

    def pending(status, title, summary, rule):
        return {**base, "status": status, "kind": "pending", "label": "暂未判定",
                "title": title, "summary": summary, "quote": summary, "rule": rule}

    if not total:
        return pending("empty", "等待第一小时", "还没有能计入的英雄时长。", "仅计算有效的正时长记录")
    if not complete:
        return pending("incomplete_tags", "英雄档案待补全", "部分记录或英雄标签不全，先看看已知时长。", "需完整的核心标签和有效记录")
    if total < MIN_PERSONA_HOURS:
        text = (f"本赛季打满 {MIN_PERSONA_HOURS} 小时，揭晓你的称号。" if seasonal else
                f"已记录 {total:g} 小时，再攒 {MIN_PERSONA_HOURS - total:g} 小时就能揭晓。")
        return pending("low_sample", "人格积累中", text,
                       f"该模式至少需要 {MIN_PERSONA_HOURS} 小时有效记录")

    matching = match_styles(heroes, total)
    matches = matching.pop("matches")
    base["f1"] = matching
    if not matches or matching["covered_hours"] < MIN_PERSONA_HOURS:
        return pending("incomplete_tags", "技能档案待补全", "可核对的武器和技能记录还不够。", "至少需要 10 小时可匹配的 F1 记录")

    best = matches[0]
    axes = best["axes"]
    secondary = None
    if len(matches) > 1:
        secondary = {key: matches[1][key] for key in ("title", "score", "tied")}
    alternate = None
    if not seasonal and len(heroes) > 1 and heroes[0]["hours"] > heroes[1]["hours"]:
        rest = sum(h["hours"] for h in heroes[1:])
        if rest >= MIN_PERSONA_HOURS:
            retry = match_styles(heroes[1:], rest)
            if retry["matches"] and retry["covered_hours"] >= MIN_PERSONA_HOURS:
                alternate = {**retry["matches"][0], "excluded_hero": heroes[0]["name"], "total_hours": rest}

    anchor = best["anchors"][0]
    subrole = next(h["subrole"] for h in heroes if h["name"] == anchor)
    return {**base, "status": "ready", "kind": "mechanics", "title": best["title"],
            "score": best["score"], "quote": best["quote"], "evidence": axes,
            "summary": "，".join(f"{a['label']}匹配 {a['share_pct']:g}%" for a in axes) + "。",
            "rule": "至少一位英雄同时满足四项。各项按命中英雄的时长占比加权，同一英雄每项只计一次。",
            "chips": [axes[0]["targets"][0], subrole, pool],
            "anchors": best["anchors"], "runner_up": secondary, "bonus": _bonus(heroes, total, seasonal=seasonal),
            "alternate": alternate}
