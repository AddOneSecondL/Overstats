"""An optional, short view of a checked answer, including older verbose answers.

The original answer and citations stay intact. This module neither calls a
model nor turns missing data into a judgement about a player.
"""
from __future__ import annotations

from collections import defaultdict
import re

from .schema import LOCAL


_ALIAS = re.compile(r"(?<![A-Za-z0-9])([AB]\d{2,3})(?![A-Za-z0-9])")
_INTERNAL = re.compile(
    r"EV\d|CNT_|[SHUT]\d{3,}|同帧|净回|净增|净恢复|坐标|分层|"
    r"关联|读数|判定|采样|计时标记|冷却标记|死亡路径|审查|分摊|正增|"
    r"分段集火|世界高度|终结归属|唯一最后|单笔|窗口期|关键帧|施受双方|前移约|"
    r"对齐线索|生效边界|技能周期|覆盖剩余|死点|血量归零|[Δ∆]Y|(?:X|Y|Z)轴|"
    r"决策成本|同一帧|可证实|原始帧|回放证据|数据链|冷却读|伤害段|日志|"
    r"\b(?:ability|combat|hp|position|ult)\.\w+|[HSUTO]\d{2,}-[AB]|[A-Z]{2,}_\w+"
)
_HERO = {"末日铁拳": "铁拳", "巴蒂斯特": "巴蒂"}
_PLAIN = {
    "生物步枪": "步枪", "生物手雷": "手雷", "末日铁拳": "铁拳", "巴蒂斯特": "巴蒂",
    "回满大半血": "回了大半血", "回满大半": "回了大半血", "血量回稳": "血回上来", "血量回升": "血回上来",
    "血线": "血量", "开大标记": "开大", "再次接战": "再打", "重新接战": "再打",
    "先手减员": "先倒了人", "人数优势": "人多的优势", "最后一击": "最后一下",
    "视野范围内": "看得见的地方", "横向拉开": "往旁边躲", "集火": "一起打",
    "先别转火": "先别换目标", "先吃到": "先挨了", "一被抬起来就": "一回血就",
    "再转火": "再换目标", "转火": "换目标", "前压": "往前走", "双辅": "两个辅助",
    "残血时": "快没血时", "回到掩体": "躲回掩体",
    "吃到龙": "被半藏的龙打中", "半藏就接龙": "半藏就放了龙", "一起吃到连招": "一起被打中",
    "先手击杀": "先打掉了", "把退路压在一起": "往同一个方向跑",
    "不要追求最后一击": "别为了补一下追太远", "打出人多的优势": "让你们多了一个人",
    "A 方": "蓝队", "B 方": "红队", "A方": "蓝队", "B方": "红队",
}
# Event labels can be less familiar than the button the player presses.
_VERB = {
    "生物手雷": "扔手雷", "生物步枪": "开枪", "麻醉镖": "打睡针", "手炮": "开枪",
    "火箭重拳": "出拳", "风": "射箭", "岚": "开「岚」", "音": "射探测箭",
    "竜": "放龙", "榴弹发射器": "发射榴弹",
}


def _names(job):
    found = defaultdict(list)
    for row in job.evidence.values():
        if row.get("tick") is None:
            continue
        for key, field in (("player_id", "hero"), ("target_id", "target_hero")):
            hero = row["value"].get(field)
            if row.get(key) and isinstance(hero, str) and hero and hero != "未知英雄":
                found[row[key]].append((row["tick"], hero))

    def name(actor, at):
        roster = found.get(actor)
        if not roster:
            return ""
        return min(roster, key=lambda r: abs(r[0] - (at or 0)))[1]
    return name


def _say(text, viewer, at, name, limit=46):
    """Use whole sentences. If a sentence is all audit jargon, leave it for the full view."""
    text = text.strip()
    if not text:
        return ""

    def who(m):
        actor = m[1]
        hero = name(actor, at)
        before, after = text[:m.start()].rstrip(), text[m.end():].lstrip()
        if hero and (before.endswith(hero) or after.startswith(hero)):
            return ""
        if actor == viewer:
            return "你"
        if hero:
            return hero
        if viewer:
            return "队友" if viewer[0] == actor[0] else "对手"
        return "蓝队" if actor[0] == "A" else "红队"

    text = _ALIAS.sub(who, text)
    for old, new in _PLAIN.items():
        text = text.replace(old, new)
    text = re.sub(r"(?<=[\u4e00-\u9fff，。]) +(?=[\u4e00-\u9fff，。])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff]) +(?=\d)", "", text)
    text = re.sub(r"(?<!\d)(\d{1,4})\.\d+(?=\s*(?:点?血|伤害))", lambda m: str(round(float(m[0]))), text)
    text = re.sub(r"(?<=\d)\s+(?=[秒米血点])", "", text)
    # Do not take a number out of a condition, or cut the end off a sentence.
    text = re.sub(r"^\s*(?:下次你是|如果你是|作为)你[，, ]+", "", text)
    picked = []
    for part in re.split(r"(?<=[。！？])", text):
        part = part.strip()
        if not part:
            continue
        if (_INTERNAL.search(part) or re.search(r"\d+\.\d+|[0-9]\s*[、+→]|[{}]|https?://", part)
                or len(re.findall(r"\d+", part)) > 2):
            continue
        if len(part) <= limit:
            picked.append(part)
    if not picked:
        return ""
    # An outcome at the end of an old report is often more useful than its
    # intermediate health values. Don't cut a sentence or drop an exception.
    if len("".join(picked)) <= limit:
        return "".join(picked)
    if len(picked) > 2 and len(picked[0] + picked[-1]) <= limit:
        return picked[0] + picked[-1]
    if len(picked) > 1 and picked[1].startswith(("除非", "只有", "但", "否则")):
        return picked[1].removeprefix("但是").removeprefix("但") if not picked[1].startswith("否则") else ""
    return picked[0]


def _combo(job, finding, player, name):
    """Look for one witnessed team elimination, linking casts separately from hits."""
    if not player or finding["topic"] not in ("timeline", "cooldown", "health"):
        return None
    cited = [job.evidence[k] for k in finding["evidence_ids"]]
    losses = [r for r in cited if r["metric"] == "combat.hit" and r["value"].get("death_ref") is not None
              and r.get("target_id") and r["target_id"][0] != player[0]
              and (r.get("player_id") or "")[:1] == player[0]]
    if not losses:
        return None
    end = min(losses, key=lambda r: abs(r["tick"] - finding["tick"]))
    target, at = end["target_id"], end["tick"]
    ms = job.match["tick_ms"]
    rows = sorted((v for v in job.evidence.values()
                   if v.get("tick") is not None and 0 <= (at - v["tick"]) * ms <= 2200), key=lambda r: r["tick"])
    hits = [r for r in rows if (at - r["tick"]) * ms <= 1200 and r["metric"] == "combat.hit"
            and r.get("target_id") == target and (r.get("player_id") or "")[:1] == player[0]
            and (r["value"].get("amount") or 0) > 0]
    own = [h for h in hits if h["player_id"] == player]
    others = [h for h in hits if h["player_id"] != player]
    if not (own and others and name(target, at) and end in hits):
        return None
    start = own[0]["tick"]
    ally = next((h for h in others if h["tick"] < start), None)
    final_ally = next((h for h in others if h["tick"] == at), None)
    enemy = _HERO.get(name(target, at), name(target, at))

    def partner(r):
        hero = name(r["player_id"], r["tick"])
        return _HERO.get(hero, hero or "队友")

    def cast(hit):
        label = hit["value"].get("label")
        if not label:
            return None
        return next((r for r in reversed(rows) if 0 <= (hit["tick"] - r["tick"]) * ms <= 1400
                     and r["metric"] == "ability.action" and r.get("player_id") == player
                     and r["value"].get("label") == label), None)

    # Only label a throw if both its action and the later impact were recorded.
    shot, finish = cast(own[0]), cast(own[-1])
    steps = []

    def step(row, label):
        if row and all(s["tick"] != row["tick"] for s in steps):
            steps.append(dict(tick=row["tick"], id=row["id"], label=label))

    if ally:
        step(ally, partner(ally)+"打中"+enemy)
    if shot and shot != finish:
        step(shot, "你"+_VERB.get(shot["value"]["label"], "出手"))
    if finish and finish["tick"] < at:
        step(finish, "你"+_VERB.get(finish["value"]["label"], "出手"))
    elif own[0]["tick"] < at:
        step(own[0], "你打中"+enemy)
    step(end, enemy+"倒下")
    steps.sort(key=lambda e:e["tick"])

    opening = partner(ally)+"先打中"+enemy+"。" if ally and ally["tick"] < (shot or own[0])["tick"] else ""
    with_who = "和"+(partner(final_ally) if final_ally else "队友")+"一起打倒了"+enemy+"。"
    observed = opening+"你"+with_who
    result = dict(title="跟队友打同一个人", observed=observed, steps=steps,
                  impact="大家一起打一个人，对方就很难撑到队友来救。",
                  alternative="先看队友正在打谁。你也打得到，就帮忙一起打。")
    if (finish and finish["value"]["label"] == "生物手雷" and own[-1]["tick"] == at
            and 150 <= (at - finish["tick"]) * ms <= 1400):
        combo = (shot and shot["value"]["label"] == "生物步枪"
                 and 0 < (finish["tick"] - shot["tick"]) * ms <= 600)
        action = "你开枪后马上扔雷，" if combo else "你扔出手雷，"
        result.update(title="这颗手雷扔得正好", observed=opening+action+with_who,
                      impact="手雷要飞一会儿。等对方快没血才扔，可能就晚了。",
                      alternative="队友都安全时，他们打谁，你就朝谁扔雷。")
    return result


def _fallback(f, rows, viewer, name):
    """Small factual caption when a full technical explanation has no short sentence."""
    at = f["tick"]
    actor = f.get("player_id")
    who = "你" if viewer and actor == viewer else name(actor, at) or "这名玩家"
    if f["topic"] == "position":
        return ("先看队友在哪", "地图上能看到当时的位置。",
                "只看地图，很难知道当时谁能看到谁。", "往前走之前，回头看一眼队友跟上了没有。")
    if f["topic"] == "cooldown":
        move = next((r["value"]["label"] for r in rows if r["metric"] == "ability.action"
                     and r.get("player_id") == actor and r["value"].get("label")), "")
        if move:
            return ("先看技能好了没有", who+"用过了"+_PLAIN.get(move,move)+"。",
                    "如果马上又要靠它救急，可能还得等。", "下一次准备上前时，先看这个技能能不能用。")
    losses = [r for r in rows if r["metric"]=="combat.hit" and r["value"].get("death_ref") is not None]
    if losses:
        victim = min(losses,key=lambda r:abs(r["tick"]-(at or r["tick"]))).get("target_id")
        hero = "你" if victim and victim==viewer else name(victim,at)
        if hero:
            return ("有人倒下，先看看身边", hero+"在这里倒下了。",
                    "场上少了一个人，接下来能不能继续打，要看还有谁在附近。",
                    "先看队友还在不在身边，再决定追还是退。")
    ult = next((r for r in rows if r["metric"] == "ult.mark"), None)
    if ult:
        user = "你" if viewer and ult.get("player_id") == viewer else name(ult.get("player_id"), ult["tick"])
        return ("开大前，看看谁能跟上", (user or "有人")+"在这里开了大招。",
                "队友还没到，就很难一起打。", "开大前先看一眼，队友到了没有。")
    if any(r["metric"] == "combat.health_gain" for r in rows):
        return ("回了点血，先别急着出去", "这一段有人回了血。",
                "只回了一点血，再挨一枪还是可能倒下。", "准备出去之前，先看一眼自己还剩多少血。")
    return ("这段还看不准", "", "", "")


def _card(job, finding, viewer, name):
    f = finding
    at = f["tick"]

    def say(key, limit):
        return _say(f.get(key, ""), viewer, at, name, limit)

    title, observed = say("title", 24), say("observed", 62)
    impact, action = say("impact", 48), say("alternative", 46)
    referenced = [job.evidence[k] for k in f["evidence_ids"]]
    fallback = _fallback(f, referenced, viewer, name)
    # Never turn an inconclusive report into confident advice.
    if f.get("verdict") == "待补证":
        return dict(title="这段还看不准", observed=observed or fallback[1],
                    impact="这段回放还不足以判断应该怎么做。", alternative="")
    combo = _combo(job, f, viewer, name) if job.scope == LOCAL else None
    if combo and (not all((observed, impact, action, title)) or _INTERNAL.search(f["observed"])
                  or len(f["observed"]) > 82 or re.search(r"\d+\s*血.{0,6}(?:再|才)", f["alternative"])
                  or re.search(r"(?:救|加血给|治疗)(?:对面|对手|敌人)", action)):
        return combo
    if not title or (f["topic"] != "personal" and not f.get("has_title")):
        title = action.rstrip("。") if action and len(action) <= 20 else fallback[0]
    if not any((observed, impact, action)) and not fallback[1]:
        return dict(title="这段还看不准", observed="", impact="这份回答没讲清当时能怎么选，可以点「看原文」看细节。", alternative="")
    card = dict(title=title, observed=observed or fallback[1], impact=impact or fallback[2],
                alternative=action or fallback[3])
    if combo:
        card["steps"] = combo["steps"]
    return card


def reading_guide(job, report):
    """A browser-only projection. The original answer remains available without a new call."""
    name = _names(job)
    findings = report["findings"]
    indexes = list(range(len(findings)))
    viewer = None
    if job.scope == LOCAL:
        focus = job.window.get("focus_players") or []
        viewer = focus[0] if focus else None
        if viewer:
            # One decision for the selected player. Don't coach the enemy,
            # even if the model spent more words on the other player's health.
            def rank(i):
                f = findings[i]
                rows = [job.evidence[k] for k in f["evidence_ids"]]
                touches = any(viewer in (r.get("player_id"), r.get("target_id")) for r in rows)
                action = any(r["metric"] in {"combat.hit", "ability.action", "ult.mark"}
                             and r.get("player_id") == viewer and r.get("tick") == f["tick"] for r in rows)
                distance = abs(f["tick"] - job.window["focus_tick"])
                return (f["player_id"] == viewer, touches and f["player_id"] is None,
                        f["verdict"] != "待补证", action, -distance, f["topic"] == "timeline")
            indexes = [i for i in indexes if any(rank(i)[:2])]
            indexes.sort(key=rank, reverse=True)
        indexes = indexes[:1]
    elif job.scope == "personal":
        viewer = job.timeline["player"]
    cards = [dict(index=i, **_card(job, findings[i], viewer, name)) for i in indexes]
    summary = report.get("summary") or {}
    primary = summary.get("priority_tick")
    head = {}
    for key, limit in (("headline", 28), ("takeaway", 72), ("exercise", 62)):
        line = _say(summary.get(key, ""), viewer, primary, name, limit)
        if line:
            head[key] = line
    if cards and not head.get("headline"):
        head["headline"] = cards[0]["title"]
    return dict(cards=cards, summary=head, viewer=viewer)

