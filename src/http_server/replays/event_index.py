"""Read-only 156318 replay labels from localized loadouts and state graphs.

State IDs are local to a graph. The fallback table contains only states with
one volley node in that hero's graph set. A script ordinal can change when
the round changes. Keep the graph, node and projectile ID as separate fields.
"""
from collections import defaultdict
import csv
from functools import lru_cache
from pathlib import Path


def table(filename):
    with Path(__file__).with_name(filename).open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _volley_index():
    out = {}
    for item in table("volley_index.csv"):
        key = (int(item["model"], 16), int(item["state"]))
        if key in out:
            raise ValueError(f"重复发射节点 {key}")
        out[key] = item
    return out


def _impact_index():
    out = defaultdict(list)
    for row in table("impact_index.csv"):
        pat = tuple(row["prefix"].split(","))
        out[row["hero"]].append((pat, row))
    return {h: sorted(entries, key=lambda q: -len(q[0])) for h, entries in out.items()}


VOLLEYS = _volley_index()
IMPACTS = _impact_index()


@lru_cache(maxsize=1)
def skill_catalog():
    """Build 156318 loadouts, grouped by hero and kind. No timer assumptions."""
    result = {}
    for row in table("skill_catalog.csv"):
        groups = result.setdefault(row["hero"], {})
        names = groups.setdefault(row["kind"], [])
        if row["skill"] not in names:
            names.append(row["skill"])
    return result


@lru_cache(maxsize=1)
def _skill_hits():
    groups = defaultdict(list)
    for row in table("skill_hits.csv"):
        pattern = tuple(row["tags"].split(","))
        groups[row["hero"], len(pattern)].append((pattern, row))
    return dict(groups)


def skill_hit(hero, fields):
    """Fallback for 156318 graph nodes. Match the entire sequence for one hero only."""
    matches = [row for pattern, row in _skill_hits().get((hero, len(fields)), ())
               if all(a == "?" or a == b for a, b in zip(pattern, fields))]
    if len({row["skill"] for row in matches}) == 1:
        return matches[0]
    return None


@lru_cache(maxsize=1)
def _ultimates():
    result = defaultdict(dict)
    for item in table("ultimate_index.csv"):
        result[item["hero"]][item["skill"]] = item["loadout_09E"]
    return dict(result)


def ultimate(hero, mode=None):
    """D.Va, D.Mon and Anran have multiple loadouts. Require more than a hero ID."""
    choices = _ultimates().get(hero, {})
    if len(choices) == 1:
        return next(iter(choices.items()))
    if mode in choices:
        return mode, choices[mode]
    return None, None

# The old graph-level labels used the first named loadout in the graph.
# Each node below explicitly references a different loadout.
NODE_PREFERRED = {(0x28F, s) for s in (75, 76, 77, 78)} | {(0x71A0, 26), (0x3A46, 13), (0x3A46, 18)}
_EVIDENCE = {
    "node": "发射节点关联技能",
    "object": "发射节点与弹体类型",
    "ultimate": "终极技能图的发射节点",
    "impact": "发射与命中节点",
    "perk": "威能替换的发射节点",
}


def volley(model, codes):
    if len(codes) != 6:
        return None
    return VOLLEYS.get((model, codes[1]))


def volley_label(item):
    return item["skill"], (f'{_EVIDENCE[item["evidence"]]} · '
                           f'{item["graph_01B"]}.01B 节点 {item["node"]} 状态 {item["state"]}')


@lru_cache(maxsize=4096)
def indexed_impact(hero, tags):
    """Longest ordered prefix, wildcards for the game's dynamic arguments."""
    fields = tags.split(",")
    result = []
    width = 0
    for pattern, row in IMPACTS.get(hero, ()):
        if len(pattern) < width:
            break
        if len(pattern) <= len(fields) and all(a == "?" or a == b for a, b in zip(pattern, fields)):
            result.append(row)
            width = len(pattern)
    if not result or len({row["skill"] for row in result}) != 1:
        return None
    return result[0]


def impact_label(row):
    evidence = {"node": "命中标签匹配", "id": "技能专属标识", "context": "脚本与命中类型推定"}
    return row["skill"], evidence[row["evidence"]] + " · 脚本节点 " + row["nodes_01B"]


@lru_cache(maxsize=1)
def _voice_index():
    return {int(row["stimulus_078"], 16):
            (row["label"], row["evidence"], int(row["category_079"], 16),
             frozenset(int(i, 16) for i in row["lines_06F"].split()))
            for row in table("voice_index.csv")}


_CUE_VARIANTS = {
    # Flashpoint name announcements are shared across maps. Echo also has
    # one stimulus for all copied heroes and one pair for their ultimates.
    (0xF42, 0x162A5): "闪点地名·竞技场", (0xF42, 0xF9C3): "闪点地名·集市",
    (0xD69, 0xDC72): "人格复制目标·查莉娅", (0xD69, 0x118CD): "人格复制目标·卡西迪",
    (0xD69, 0x18C2D): "人格复制目标·弗蕾娅",
    (0x183F, 0xDD94): "复制技能·重力喷涌", (0x1840, 0xDD93): "复制技能·重力喷涌",
    (0x183F, 0xDD0A): "复制技能·神射手", (0x1840, 0xDD09): "复制技能·神射手",
    (0x183F, 0x18C32): "复制技能·流星索", (0x1840, 0x19160): "复制技能·流星索",
}


def voice_label(stimulus, line):
    """Never assign a hero from a voice set. Generic grunts share line IDs."""
    found = _voice_index().get(stimulus)
    if not found:
        return "语音触发", "unmapped", None, False
    label, method, category, lines = found
    if line not in lines:
        return "语音触发", "unmapped", category, False
    return _CUE_VARIANTS.get((stimulus, line), label), method, category, True


def indirect_label(resources):
    """Non-player source from an incoming 2.0. No owner is assumed here."""
    tags = tuple(resources)
    if tags == (0x262, 0x25A, 0x191F, 0xC14, 0x2406):
        return "额外生命值调整"
    if tags == (0x74E, 0x8CF, 0x4FFB, 0x11FB):
        return "环境伤害"
    if tags == (0x2440, 0x25E1, 0x4FFB, 0xEBFD):
        return "载具碰撞"
    if (tags[:3] == (0x7E3, 0x9A2, 0x2D47) and
            tags[4:9] == (0x8111, 0x73C4, 0x117DF, 0xEC44, 0x131E3)):
        return "部署炮台"
    if tags[:4] == (0x7E3, 0x7A8, 0x2D48, 0x2DD6):
        return "部署炮台"
    if tags[:4] == (0x7E4, 0x9AB, 0x2D6A, 0x4D6E):
        return "哨戒炮"
    if tags[:4] in ((0x3BF, 0x9A1, 0x448A, 0x4D2A), (0x4489, 0x644, 0x4D2B, 0x9CBF)):
        return "召唤鲍勃"
    if tags[:4] == (0x25A, 0xA88D, 0xBEC9, 0x9CBF):
        return "火炮模式"
    return None


DEVICE_HERO = {"部署炮台": "托比昂", "哨戒炮": "秩序之光", "召唤鲍勃": "艾什", "火炮模式": "堡垒"}

