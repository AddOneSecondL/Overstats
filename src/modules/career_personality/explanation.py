"""Player-facing explanations derived from the winning decision, without rescoring it."""
from __future__ import annotations

from math import floor, fsum

from .titles import EVENT_LINES, KIT_REASONS


def _number(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _share(hours, total):
    # Do not turn a near-monopoly into a claim that no other hero was played.
    pct = hours * 100 / total
    if 99.5 <= pct < 100:
        return "99% 以上"
    return f"{pct:.0f}%" if pct >= .5 else "不到 1%"


def _context(data, names, role):
    by_name = {h["name"]: h for h in data["heroes"]}
    total = data["total_hours"]
    role_hours = data["dimensions"]["roles"]["hours"]
    hours = fsum(by_name[n]["hours"] for n in names)
    span = _number(hours)
    if len(names) == 1:
        name = names[0]
        if hours == total:
            return f"在这 {span} 小时里，{name}是你的本命英雄。"
        if hours > max((v["hours"] for n, v in by_name.items() if n != name), default=0):
            return f"{name}是你最常玩的英雄，占了总时长的 {_share(hours, total)}。"
        return f"你用{name}打了 {span} 小时，这位{role}的表现最能解释你的称号。"
    pair = "和".join(names)
    if hours == total:
        return f"你的 {span} 小时都花在了{pair}身上。"
    same = role_hours[role]
    if same > max((h for r, h in role_hours.items() if r != role), default=0):
        if hours == same:
            return f"你最常玩{role}，{span} 小时都在用{pair}。"
        return f"你最常玩{role}，{_number(same)} 小时里有 {_share(hours, same)} 在用{pair}。"
    return f"{pair}合计 {span} 小时，这两位{role}的打法最能代表这个称号。"


def _margin(examples):
    # Describe the range only when *every* shown value is near the stated level.
    # These are relative gaps against each hero's own median, never pooled rates.
    gaps = [r["delta_pct"] for v in examples for r in v["evidence"]]
    center = round((min(gaps) + max(gaps)) / 20)
    if 1 <= center <= 9 and max(abs(g - center * 10) for g in gaps) <= min(7, center * 2):
        return "约" + "一二三四五六七八九"[center - 1] + "成"
    return f"至少 {floor(min(gaps))}%"


def _event_line(name, first):
    seconds = 600 / first["value"]
    if first["skill"] == "麻醉镖":
        return f"平均每 {seconds:.0f} 秒睡到一人"
    event = EVENT_LINES.get((name, first.get("counter", first["label"])))
    if not event:
        return first["skill"] + "是你的招牌技能"
    unit = f"{seconds:.0f} 秒" if seconds < 120 else f"{_number(round(seconds / 60, 1))} 分钟"
    return f"平均每 {unit}{event}"


def _skill_reason(name, evidence):
    first = evidence[0]
    if len(evidence) > 1 and evidence[1]["unit"] == "%":
        share = evidence[1]
        axis = share["label"].removeprefix("占总")
        fraction = f'{_number(share["value"])}%'
        if first.get("basis") == "local_mean":
            lead = _number(first["delta_pct"])
            return f'「{first["skill"]}」占总{axis}的 {fraction}，每 10 分钟比本地样本均值高 {lead}%。'
        return f'你的{axis}里有 {fraction} 和「{first["skill"]}」有关，它是你的招牌技能。'
    return _event_line(name, first) + "。"


def card_line(story, decision):
    """One short takeaway for the PNG. Keep the detailed explanation in JSON."""
    if story["basis"] == "pool":
        return "仅按英雄池判定"
    key = decision["key"]
    if key == "balance":
        return "换个支援，照样能打能奶" if len(story["examples"]) > 1 else "伤害和治疗双高"
    if key == "assault":
        return "打支援也能扛起输出" if decision["role"] == "支援" else "伤害和消灭双高"
    if key == "skill":
        first = decision["evidence"][0]
        if first.get("basis") == "local_mean":
            return f'{first["skill"]}比本地均值高 {_number(first["delta_pct"])}%'
        if "minimum" in first:
            return _event_line(decision["hero"], first)
        return f'招牌技能 · {first["skill"]}'
    return {
        "sustain": "更擅长给队友续命",
        "assist": "助攻最抢眼",
        "participation": "消灭比伤害更突出",
        "pressure": "比起收人头，更擅长压血线",
        "finish": "过半消灭由你收尾",
        "solo": "能单杀，也擅长收尾",
        "objective": "守点、争点都少不了你",
        "survive": "存活高，阵亡少",
    }[key]


def _card_details(hero, readings, statistics, *, preferred_skill=None):
    """Two more per-ten observations from this contributor, never extra votes."""
    name = hero["name"]
    seen = {r["label"].removesuffix("占比") for r in readings}
    skills = {r["skill_id"] for r in readings if r.get("skill_id")}
    common = {r["axis"]: r["personal"] for r in statistics
              if r["hero"] == name and r.get("personal") is not None}
    extras = []

    def add(label, value, unit, key=None):
        if label not in seen and value is not None:
            extras.append({"label": label, "value": value, "unit": unit + "/10分钟", "key": key or label})
            seen.add(label)

    # A fraction is more informative with its actual base, especially on a
    # finishing card (e.g. 14.75 final blows out of 22.6 eliminations).
    share = next((r for r in readings if r.get("unit") == "%" and r.get("denominator")), None)
    if share and not any(r["unit"].endswith("/场") for r in readings):
        axis = {"占总治疗": "治疗", "占总助攻": "助攻"}.get(share["label"], "消灭")
        add(axis, share["denominator"], "点" if axis == "治疗" else "次")

    # Prefer distinct, identified skills. A peak, lifetime total or percentage
    # cannot stand in for the missing personal rate.
    rows = sorted(hero.get("specialties", ()), key=lambda r: (
        bool(preferred_skill) and (r.get("skill") or {}).get("id") != preferred_skill,
        r["key"] != hero.get("spotlight_key"), not bool(r.get("event")),
        not bool(r.get("relative_to_hero")), r["key"]))
    for row in rows:
        skill = (row.get("skill") or {}).get("id")
        rate = row.get("per_ten")
        # A season card can show a measured hero event even when it has no
        # unique F1 source. Never link it to a skill or give it a title vote.
        standalone = (preferred_skill and not skill and
                      (row["key"].endswith(("消灭", "击晕", "直接命中")) or row["key"] == "击退玩家"))
        if ((not skill and not standalone) or skill in skills or rate is None or rate <= 0 or row.get("unit_caution")
                or row.get("rate_caution") or "per_ten" in row.get("conflicts", ())):
            continue
        label = row["key"]
        if any(label.endswith(end) and axis in common and rate > common[axis]
               for end, axis in (("消灭", "消灭"), ("助攻", "助攻"), ("治疗量", "治疗"))):
            continue
        amount = label.endswith(("伤害", "治疗量", "伤害量", "护盾", "生命值"))
        add(row["label"], rate, "点" if amount else "次", label)
        skills.add(skill)
        if len(extras) == 2:
            return extras

    # If skill records are sparse, pick a complementary stat from this hero.
    # Keep the two timing labels identical to the ones on objective cards.
    for label in ("目标争夺", "目标攻防"):
        common[label] = hero.get("objective_seconds", {}).get(label + "时间")
    if not readings:
        order = {"重装": ("伤害", "消灭", "助攻", "阵亡"),
                 "输出": ("最后一击", "消灭", "伤害", "单独消灭"),
                 "支援": ("治疗", "助攻", "消灭", "伤害")}[hero["role"]]
    elif hero["role"] == "重装":
        order = (("消灭", "阵亡", "伤害", "最后一击") if "目标争夺" in seen else
                 ("目标争夺", "阵亡", "消灭", "伤害", "目标攻防", "最后一击"))
    elif hero["role"] == "输出":
        order = ("最后一击", "单独消灭", "消灭", "伤害", "阵亡", "助攻")
    else:
        order = (("治疗", "助攻", "伤害", "消灭") if readings[0].get("skill_id")
                 else ("伤害", "消灭", "治疗", "助攻"))
        order += ("阵亡", "最后一击")
    for label in order:
        value = common.get(label)
        if value is None:
            continue
        if label in ("最后一击", "单独消灭") and value > common.get("消灭", value):
            continue
        if label == "单独消灭" and value > common.get("最后一击", value):
            continue
        unit = "秒" if label.startswith("目标") else "点" if label in ("治疗", "伤害") else "次"
        add(label, value, unit, label + "时间" if unit == "秒" else label)
        if len(extras) == 2:
            break
    return extras


def _reason(decision, examples):
    key, role = decision["key"], decision["role"]
    evidence = decision["evidence"]
    pairs = {tuple(r["label"] for r in v["evidence"]) for v in examples}
    subject = "两位英雄的" if len(examples) > 1 else "你的"
    if key == "balance":
        idea = "「双向」就是能打也能奶" if decision["title"] == "双向处方师" else "进攻和治疗两头都强"
        return f"{idea}，{subject}伤害和治疗都高出中位数{_margin(examples)}。"
    if key == "assault":
        if pairs == {("伤害", "消灭")}:
            suffix = "支援位也打出了输出的火力" if role == "支援" else "火力和击杀参与都很突出"
            return f"{subject}伤害和消灭都高出中位数{_margin(examples)}，{suffix}。"
        if role == "支援":
            return "和同位置的中位数相比，你打支援时更偏向进攻，擅长给对手压血。"
    if key == "sustain":
        if pairs == {("治疗", "助攻")}:
            return f"{subject}治疗和助攻都高出中位数{_margin(examples)}，给队友续命是你的强项。"
        return "你打支援时更偏向照顾队友，治疗和助攻这边比进攻更突出。"
    if key == "assist":
        other = evidence[1]["label"] if len(pairs) == 1 else "进攻数据"
        return f"对照中位数，你的助攻比{other}更突出，队友拿人头时常有你一份。"
    if key == "participation":
        return "你的消灭比伤害更突出，很多次击杀都有你参与，未必是你补的刀。"
    if key == "pressure":
        suffix = "压下去的血条就是给对面奶位出的考题" if role == "输出" else "给对手压血是你的强项"
        return f"你的伤害比消灭更突出，{suffix}。"
    if key == "finish":
        if len(examples) == 1:
            rate = evidence[0]
            return (f'每 10 分钟你参与 {_number(rate["denominator"])} 次消灭，'
                    f'其中 {_number(rate["numerator"])} 次由你打出最后一击。')
        return "两位英雄都有过半的消灭由你打出最后一击，收尾是你的拿手活。"
    if key == "solo":
        return "单独消灭占比突出，至少一半的消灭也是你亲自收尾。"
    if key == "objective":
        return "每 10 分钟攻防满 75 秒、争夺满 35 秒才算常驻目标点。你两项都达标了。"
    if key == "survive":
        return "你的存活表现比同英雄中位数高出至少 25%，每 10 分钟阵亡不超过 4 次。"
    if key == "skill":
        return _skill_reason(decision["hero"], evidence)
    return decision["rule"]


def explain_persona(data):
    """Only the strongest two *winning* heroes can appear as examples."""
    p = data["persona"]
    if p["status"] != "ready":
        return None
    decision = p.get("playstyle") or {}
    if decision.get("status") != "matched":
        cover = p.get("cover_hero") or p["anchors"][0]
        hero = next(h for h in data["heroes"] if h["name"] == cover)
        reason = KIT_REASONS.get(p["title"], "这位英雄的职责、子职责、武器和技能都符合称号条件。")
        return {"basis": "pool", "examples": [cover],
                "context": f'你用{cover}打了 {_number(hero["hours"])} 小时，称号取自这位{hero["subrole"]}{hero["role"]}的武器和技能。',
                "reason": reason}
    role = decision["role"]
    if decision["scope"] == "role":
        context = f"你有 {_share(decision['hours'], data['total_hours'])} 的时间在打{role}，这次依据整个职责的表现判定。"
        return {"basis": "role", "examples": [], "context": context,
                "reason": _reason(decision, [decision])}
    # V3 cards saved before the per-hero evidence was available can still
    # explain the representative. Do not copy its numbers to another hero.
    votes = [v for v in decision["votes"] if v.get("evidence")]
    votes.sort(key=lambda v: (v["hero"] != decision["hero"], -v["points"]))
    if not votes:
        votes = [decision]
    examples = votes[:2]
    names = [v["hero"] for v in examples]
    if len(votes) > 2:
        context = f"你玩 {len(votes)} 位{role}时都有这个特点，其中{'和'.join(names)}对称号影响最大。"
    else:
        context = _context(data, names, role)
    # Capture the same unpinned snapshot as the votes. An extra detail request
    # may enrich a fourth hero later, but must not alter the main card.
    heroes = {h["name"]: h for h in data["heroes"]}
    details = {v["hero"]: _card_details(heroes[v["hero"]], v["evidence"], data.get("statistics", ()))
               for v in examples}
    return {"basis": "hero", "examples": names, "context": context,
            "reason": _reason(decision, examples), "details": details}
