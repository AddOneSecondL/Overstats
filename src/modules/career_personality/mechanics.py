"""Match hero hours to playstyle cards using the client's F1 keyword references."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path


@dataclass(frozen=True)
class Style:
    title: str
    quote: str
    role: str
    subrole: str
    weapon: str
    skill: str

    def targets(self):
        # Each whitespace-separated alternative is an exact, unmodified F1 label.
        return self.role.split(), self.subrole.split(), self.weapon.split(), self.skill.split()


AXES = (("role", "职责", 20), ("subrole", "子职责", 20),
        ("weapon", "武器", 25), ("skill", "技能", 35))

STYLES = (
    Style("团战导演", "队友要开大？这波我给你加戏。", "支援", "战术",
          "延时飞行", "沉睡 增幅输入 强效增幅"),
    Style("团战节拍器", "节奏一响，全队跟上。", "支援", "战术",
          "延时飞行", "速度上限 强飞行"),
    Style("信号管理员", "信号强度满格，技能暂时失联。", "支援", "战术",
          "即时命中", "侵入 削弱"),
    Style("空中牵线人", "请把血条举高一点，我从天上过来。", "支援", "医疗",
          "即时命中光束", "强飞行"),
    Style("血条两头忙", "左手给你加，右手找人借。", "支援", "医疗",
          "生命汲取 慢速光束", "相移 强位移"),
    Style("团灭撤销键", "这波能撤回，先别急着打字。", "支援", "医疗",
          "延时飞行", "强效净化"),
    Style("自助医疗站", "先给你找个奶，再给自己找个角度。", "支援", "生存",
          "即时命中", "可部署*"),
    Style("急诊摩托队", "血条一闪，我就拐弯。", "支援", "生存",
          "即时命中 即时命中光束", "速度上限 飞行"),
    Style("后排门神", "进来容易，出去得问问我。", "支援", "生存",
          "近身攻击 延时飞行", "屏障 拦截射弹"),
    Style("高台空降兵", "楼梯太远，直接楼顶碰头。", "重装", "先锋",
          "即时命中 即时命中光束", "位移 强位移 飞行"),
    Style("落地拆迁队", "落地第一件事，给对面挪个位置。", "重装", "先锋",
          "延时飞行", "定身 挪移 击晕"),
    Style("带盾敲门人", "先礼后兵，先盾后敲。", "重装", "铁壁",
          "近身攻击", "屏障 强减免"),
    Style("路口收费站", "想从这里过，先把弹药交了。", "重装", "铁壁",
          "即时命中光束 范围效果", "屏障 拦截射弹"),
    Style("贴脸谈判官", "离得太远，听不清拳头的意见。", "重装", "铁壁 斗士",
          "即时命中", "创伤 不可阻挡"),
    Style("前排充电站", "你们尽管开火，电量我来收。", "重装", "斗士",
          "即时命中光束", "泡泡盾"),
    Style("路口执勤员", "你想往前走，我有别的安排。", "重装", "斗士",
          "延时飞行", "挪移 击晕"),
    Style("贴脸续杯客", "打着打着，自己的血条又长了。", "输出", "奇袭",
          "即时命中 燃烧", "生命汲取"),
    Style("后排常驻嘉宾", "正门太挤，我从你身后进。", "输出", "奇袭",
          "即时命中 延时飞行", "强位移 闪避"),
    Style("近战拆迁办", "地图上没门？那就自己开一个。", "输出", "奇袭",
          "近身攻击 范围效果", "近身攻击"),
    Style("长街巡警", "枪线已经租下，过街记得打招呼。", "输出", "神准",
          "即时命中", "强显示位置 闪避 部分位移*"),
    Style("提前量预言家", "箭先到路口，等一个有缘人。", "输出", "神准",
          "延时飞行", "强显示位置"),
    Style("空域常住户", "地上的路我不熟，屋顶倒是常去。", "输出", "侦察",
          "延时飞行", "飞行 强位移 主动位移"),
    Style("拐角装修队", "这里摆一个，转角再留个惊喜。", "输出", "专业",
          "延时飞行 慢速光束", "可部署 可部署*"),
    Style("移动火力点", "这一梭打完，换个地方接着来。", "输出", "专业",
          "即时命中", "变身 位移 强飞行"),
)


@lru_cache(maxsize=1)
def load_f1():
    return json.loads(Path(__file__).with_name("f1_tags.json").read_text(encoding="utf-8"))


def display_tag(hero, source, *, exclude=(), alternatives=()):
    """Avoid repeating a skill's name. Alternate labels must belong to the same F1 row."""
    table = load_f1()
    rows = table["heroes"].get(hero["style"].get("config_guid"), ())
    row = next((r for r in rows if r["id"] == source["source_id"]), None)
    tags = [source["tag"]]
    tags.extend(m["tag"] for m in alternatives if m["source_id"] == source["source_id"])
    if row:
        tags.extend(table["keywords"][key] for key in row["keys"])
    for tag in dict.fromkeys(tags):
        label = tag.rstrip("*")
        if label and label not in exclude and label not in source["source"] and source["source"] not in label:
            return label
    return ""


def _features(hero, table):
    """Map each exact label to one example. Repeated sources never add points."""
    parts = ({hero["role"]: {}}, {}, {}, {})
    if hero["role_mismatch"]:
        return parts
    parts[1][hero["subrole"]] = {}
    for row in table["heroes"].get(hero["style"].get("config_guid"), ()):
        group = parts[2 if row["kind"] == "Weapon" else 3]
        for key in row["keys"]:
            group.setdefault(table["keywords"][key], {"source": row["name"], "source_id": row["id"],
                                                      "category": row["kind"], "keyword_id": key})
    return parts


def _score(style, samples, total):
    axes = []
    raw = 0
    for i, ((key, label, weight), targets) in enumerate(zip(AXES, style.targets())):
        hits = []
        for hero, parts in samples:
            # Keep every matching tag for inspection but count the hero once.
            matches = [{"tag": tag, **parts[i][tag]} for tag in targets if tag in parts[i]]
            if matches:
                hits.append({"hero": hero["name"], "hours": hero["hours"], "matches": matches})
        hours = sum(h["hours"] for h in hits)
        points = weight * hours / total
        raw += weight * hours
        axes.append({"key": key, "label": label, "weight": weight, "targets": targets,
                     "matched_tags": list(dict.fromkeys(m["tag"] for h in hits for m in h["matches"])),
                     "hours": hours, "share_pct": round(100 * hours / total, 2),
                     "points": round(points, 2), "hits": hits})
    return raw, axes


def _tag_summary(samples, axis, total):
    """Tags can overlap. Each entry counts a hero just once, even for dual weapons."""
    totals = {}
    for hero, parts in samples:
        for tag in parts[axis]:
            totals[tag] = totals.get(tag, 0) + hero["hours"]
    return [{"tag": tag, "hours": hours, "share_pct": round(100 * hours / total, 2)}
            for tag, hours in sorted(totals.items(), key=lambda item: (-item[1], item[0]))]


def match_styles(heroes, total):
    table = load_f1()
    samples = [(hero, _features(hero, table)) for hero in heroes]
    covered = sum(h["hours"] for h, parts in samples if parts[2] and parts[3])
    result = {"build": table["build"], "covered_hours": covered,
              "coverage_pct": round(covered / total * 100, 2) if total else None,
              "weapon_tags": _tag_summary(samples, 2, total), "skill_tags": _tag_summary(samples, 3, total),
              "style_count": len(STYLES), "matches": []}
    if not covered:
        return result
    ranking = []
    for style in STYLES:
        raw, axes = _score(style, samples, total)
        # Require a real hero matching the whole profile. Other heroes can
        # contribute to individual axes, even when they occupy another role.
        anchors = set.intersection(*({h["hero"] for h in axis["hits"]} for axis in axes))
        if anchors:
            ranking.append((raw, style, axes, [h["name"] for h in heroes if h["name"] in anchors]))
    # Compare unrounded scores. In exact ties list more specific rules first.
    ranking.sort(key=lambda r: (r[0], *(axis["hours"] for axis in reversed(r[2]))), reverse=True)
    tied = len(ranking) > 1 and ranking[0][0] == ranking[1][0]
    result["matches"] = [{"title": style.title, "quote": style.quote,
                          "score": round(raw / total, 2), "axes": axes, "anchors": anchors, "tied": tied}
                         for raw, style, axes, anchors in ranking[:2]]
    return result
