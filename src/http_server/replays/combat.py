"""Build 156318 combat labels shared by the tactical event list and kill feed.

Keep the replay's ordered resource list. A weapon and its alternate fire
can share a model, and extra damage modifiers can follow the same attack.
"""
from collections import defaultdict

from .event_index import DEVICE_HERO, impact_label, indexed_impact, indirect_label, skill_hit

# Confirmed firing modes within otherwise shared volley graphs. The key is
# (hero model, script, state). Do not apply a state across different models.
FIRING_MODES = {
    (0x1C, 4, 0): "剧毒诡雷", (0x1C, 12, 9): "黑百合之吻（开镜）",
    (0x32, 10, 0): "震荡冲击",
    (0xE4, 14, 73): "天使冲击枪",
    (0x141, 8, 21): "竜", (0x141, 13, 4): "风", (0x141, 13, 43): "音",
    (0x141, 13, 85): "岚", (0x141, 13, 86): "岚",
    (0x141, 13, 87): "霜冻之箭",
    (0x1C0, 11, 125): "特斯拉炮·辅助攻击",
    (0x216, 11, 14): "灭", (0x216, 11, 18): "灭·蓄力齐射",
    (0x225, 13, 4): "镖", (0x225, 13, 11): "辅助攻击模式",
    (0x2A3, 13, 11): "维和者", (0x2A3, 13, 15): "连射",
    (0x2A3, 13, 145): "银质子弹",
    (0x3BF, 6, 0): "重力喷涌", (0x3BF, 12, 18): "粒子炮·辅助攻击",
    (0x3CF, 14, 13): "螺旋飞弹",
    # Both shot types recur on the second scene with different script IDs.
    (0x5106, 7, 10): "脉冲星飞雷", (0x5106, 82, 10): "脉冲星飞雷",
    (0x5106, 84, 0): "超能环域",
    (0x2280, 13, 26): "充能射击",
    (0x3A46, 13, 3): "锥", (0x3A46, 13, 49): "符",
    (0x4A40, 8, 21): "流星索", (0x4A40, 12, 43): "瞄准射击", (0x4A40, 12, 53): "速射弩",
    (0x4A69, 12, 29): "智能挖掘钻", (0x662B, 11, 8): "全景牢笼",
    (0x6681, 9, 7): "追踪弹", (0x6681, 14, 50): "螺旋步枪",
    (0x26F0, 6, 11): "哨戒炮",
    (0x6C15, 8, 34): "纵情狂飙",
    (0x28B6, 12, 10): "铆钉枪", (0x28B6, 12, 13): "辅助攻击模式",
    (0x5C53, 12, 24): "玄武杖",
    # The wave travels to its victim. The thrown sword takes the player
    # with it (roughly 18 m from the launch site in 65 ticks).
    (0x60B8, 5, 48): "锋锐剑气", (0x60B8, 7, 20): "飞空斩击",
    (0x8BA, 13, 15): "冰锥", (0x8BA, 6, 3): "暴雪",
    # State 24 creates a 60 m/s projectile followed by a healing pulse
    # one tick after landing. It is not the primary burst.
    (0x29A6, 11, 24): "生化榴弹枪·医疗飞弹", (0x29A6, 5, 10): "维生力场",
}

# In multi-round matches script numbers can change with the scene. Use the
# hero's state only for observed, unambiguous variants of the same graph.
STATE_MODES = {
    0x225: {4: "镖", 11: "辅助攻击模式"},
    0x1235: {2: "手炮"},
    0x1424: {0: "生物手雷", 1: "纳米激素", 3: "麻醉镖", 26: "麻醉镖", 5: "生物步枪", 37: "生物步枪"},
    0x1C46: {9: "生化之球", 32: "生化之球"},
    0x5089: {4: "骨刺", 30: "骨刺", 51: "骨刺", 15: "尖刺护体", 16: "尖刺墙"},
    0x67CC: {83: "朱雀扇"},
    0x7380: {0: "关灯开揍", 30: "审讯者", 31: "审讯者"},
}
# Additional attack prefixes observed alongside the firing modes, ability
# timings and hit amounts. Match the longest sequence including the hero.
ATTACKS = {
    "半藏": {"161,3BF,9A2,1E1E,2D3A,0,4D2A": "音"},
    "安娜": {"191F,E455": "局部麻醉", "2BF1,4D29,EC44": "麻醉镖"},
    "卡西迪": {
        "3BF,9A6,1E1E,2D27,4D2A,EC60,11653,117DF": "银质子弹",
        "3BF,9A6,1E1E,2D27,4D2A,EC60,117DF,161,E31": "维和者",
        "3BF,9A5,980,2D28,4D2A,EC60,117DF": "连射",
        "4B1,11F2,2D29,4D2A": "闪光弹",
        "3BF,25A,955,9A6,2D2A,4D29,9CBF,EC44": "神射手",
    },
    "哈德逊": {
        "3BF,9A1,12E32,4D29": "审讯者",
        "4D29,4B1,9A3,135A9,78D": "关灯开揍",
        "78D,9A2,95E,4D2B,BEC9,C375,EC44,11FF4,12F66": "大摆拳",
        "78D,9A2,95E,BEC9,C375,EC44,3EF,13631": "挡雨伞",
        "BEC9,12F66,13630,9A1,7B9,4D64": "大摆拳（持续伤害）",
    },
    "托比昂": {
        "3BF,9A1,1E1E,2D44,0,4D2A,EC60": "铆钉枪",
        "3BF,9A2,2D45,0,4D2A,EC60": "辅助攻击模式",
        "25A,3FCE,13806,9A1,4353,460D,692F,4D30,490F,8BDB,262,73C4,9CBF,EC44": "熔火核心",
    },
    "布丽吉塔": {
        "3BF,9A3,20EC,3629,4D2A,EC60,10130": "火箭连枷",
        "362B,4D2D,3BF,7851,BEC9,C375,EC44,131E9": "能量盾击",
        "9A2,1E1E,3BF,3679,4D2A,C375,EC44,11FF4,131E3": "流星飞锤",
        "4D2B,9720,78D": "流星飞锤（撞击）",
    },
    "无漾": {
        "4D29,10594,4D2B,4B1,10595,0,EC60": "玄武杖",
        "4D29,4B1,10594,4D2B,0,EC60": "玄武杖",
        "4D29,4B1,BEC9,0,3BF,9A2,10594,EC60": "玄武杖",
        "F109,73C4,EC44,11FF4,78D": "翻江浪",
    },
    "美": {
        "3BF,9A3,9A2,1E1E,2D42,4D2A,16F3,EC60": "冰锥",
        "E34,1732,3BF,9A1,2D41,4D29,4D60,811F,73C4,E864,EC60": "冰霜冲击枪",
        "F20,25A,1732,2D43,4D2A,4D60,73C4,8BDB,BEC9": "暴雪",
    },
    "骇灾": {
        "3BF,9A2,35B2,4D2A,EC60,116FB": "骨刺",
        "3BF,9A2,35B2,4D2A,F0D5,EC60,116FB": "骨刺",
        "E550,9A6,4D2A,10C05,EC44": "尖刺护体",
        "E2F4,9A6,4D2D,E551,20EC,10C07,EC44,10130,11FF4": "狂跃",
        "3FCE,13806,E6A4,10C06,EC44,11FF4,78D": "尖刺墙",
        "4D2B,E2F6,E553,ED2,9CBF,F036,EC44": "千针雨",
    },
    "安燃": {
        "3BF,9A2,1E1E,11EFB,4D2A,EC60": "朱雀扇",
        "9A1,3177,4D29,73C4,EC60,10BDC,490F": "焚身焰",
        "9A1,4D29,73C4,0,0,0,EC60,0,0,11768,E864": "煽火风",
        "3177,4910,1628,8111,73C4,692F,AD31,BEC9,D65A,EC44,460D,10BDC,10C33": "焚身焰（强化燃烧）",
        "11E4A,9A3,4D2B,8BDB,BEC9,3EF,122B9": "熠闪舞",
        "EC44,9A3,11F00,12047": "怒炎冲",
    },
    "天使": {"3BF,9A6,1E1E,2D67,4D29,73C4,EC60": "天使冲击枪"},
    "弗蕾娅": {"4B1,78D,1E1E,4D2B,25A,9CBF,EC44,11F70": "流星索"},
    "法老之鹰": {
        "3BF,4B1,6FF,1E1E,2D2B,4D2B,EC60,78D": "火箭发射器",
        "3BF,4B1,78D,4D2B,2D2B,BEC9,EC60": "火箭发射器",
        "657,78D,4D2B,4B1,BEC9,EC44,11FF4": "震荡冲击",
    },
    "狂鼠": {
        "1DFF,2D3E,3FCE,13806,4D29,8111,8BDB,D663,EC44": "捕兽夹",
        "3BF,4B1,6FF,1E1E,2139,2D3C,4D2B,EC60": "榴弹发射器",
        "3BF,4B1,78D,2139,4D2B,BEC9,EC60": "榴弹发射器",
        "78D,2D3D,0,4D2B,4B1,BEC9,EC44,11FF4": "震荡地雷",
    },
    "猎空": {
        "3BF,9A1,2D33,4D2A,490F,73C4,EC60,117DF": "脉冲双枪",
        "7C8,25A,2D34,4D2B,9CBF,EC44": "脉冲炸弹",
        "1FD,4B1,551,9A3,2D34,4D2B,0,8BDB,BEC9,9CBF": "脉冲炸弹",
    },
    "斩仇": {
        "1198B,EB3E,4D6E,73C4,BEC9,10DE1,9A3,4D2A,EC44": "锋锐剑气",
        "1198C,EB3E,4D2D,3BF,BEC9,C375,10DDE,20EC,EC44,11FF4,78D": "旋风疾步",
    },
    "飞天猫": {"11A8C,4D2B,126E6,EC44,78D": "猫猫劫"},
    "查莉娅": {"990,2D60,4D29,4D61,8507,BEC9,9CBF": "重力喷涌"},
    "破坏球": {
        "3BF,9A1,3F92,4D2A,73C4,AA23,117DF": "四联火炮",
        "3F94,78D,30CC,4D2B,BEC9,11FF4": "动力铁球",
        "78D,3F93,4D2B,BEC9": "重力坠击",
    },
    "禅雅塔": {
        "3BF,9A2,1E1E,2D6B,4D2A,EC60": "灭",
        "3BF,7A8,9A2,1E1E,2D6C,4D2A,EC60": "灭·蓄力齐射",
    },
    "死神": {
        "3BF,9A2,2D2D,35B2,4D2A,EA96,EC60,117DF": "地狱火霰弹枪",
        "3BF,9A3,2D2D,35B2,4D29,BEC9,12789,EC44,131E9": "恐怖扳机",
        "6FA,1FD,9A6,2D2E,4D2A,73C4,9CBF,EC44": "死亡绽放",
    },
    "源氏": {
        "25A,AFD,9A3,20EC,2D26,4D2D,BEC9,9CBF,EC60,10130,EC44": "斩",
        "3BF,9A1,1E1E,2D44,0,4D2A,EC60,19C4,EC44": "闪",
        "BEC9,490F,AD31,7B24": "影（持续伤害）",
        "3BF,9A2,1E1E,2D22,4D2A,EC60": "镖",
        "3BF,9A2,2D23,4D2A,EC60": "辅助攻击模式",
        "3BF,9A2,4D2A,73C4,EC60,124FD,19C4,EC44": "闪",
        "9A2,2D25,4D2D,BEC9,EC44,131E3": "影",
    },
    "索杰恩": {"161,3BF,9A3,1E1E,980,59C8,4D2A,E20F,EC60,117DF": "充能射击"},
    "血律": {"3BF,9A3,1E1E,4D2A,117DF,12AEA,EC44,131E9": "永生权杖"},
    "西拉": {
        "3BF,9A2,1E1E,4D2A,73C4,10804,123B8,12662": "追踪弹",
        "3BF,9A2,4D2A,73C4,EC60,123B8,12661": "螺旋步枪",
        "3BF,9A2,4D2A,73C4,EC60,124FD": "螺旋步枪",
        "4B1,4D2B,78D,BEC9,25A,1FD,123B9,1260A,3FCE,13806": "开路先锋",
        "654,4B1,4D2B,BEC9,EC44,11CBA,124B2,12729": "震地手雷",
        "654,4B1,4D2B,BEC9,EC44,124B2,12729": "震地手雷",
    },
}


class AttackLabels:
    def __init__(self, table):
        self.table = table
        index = defaultdict(lambda: defaultdict(set))
        for (hero, _), row in table.items():
            pat = tuple(row["prefix"].split(","))
            if len(pat) > 1:
                index[hero][pat].add(row["skill"])
        for hero, entries in ATTACKS.items():
            for pat, label in entries.items():
                index[hero][tuple(pat.split(","))].add(label)
        self.rules = {hero: sorted(fields.items(), key=lambda x: -len(x[0]))
                      for hero, fields in index.items()}

    def resolve(self, hero, tags):
        """Return ability, evidence and the firing hero if it changed before impact."""
        if hero == "源氏" and "19C4" in tags.split(",") and "EC44" in tags.split(","):
            # The original projectile's signature can survive a deflection.
            return "闪", "源氏反弹标识 19C4 与技能标签", None
        if (tags + ",").startswith(("74E,8CF,4FFB,11FB,", "74E,4FFB,8CF,302,78D,20EC,2D1C,")):
            return "环境伤害", "环境受击标签，来源按击杀归属保留", None
        if tags == "EBB8,25A,EC44":
            return "惊涛破（附着反馈）", "惊涛破专属标识 EBB8 · 效果携带者", None
        if hero == "半藏" and tags.startswith("161,3BF,9A2,1E1E,2D38,"):
            part = tags.split(",")
            if part[5:8] == ["3A6C", "4D2A", "112C3"]:
                return "散", "B9.374 分裂箭命中标签 112C3", None
            if part[5:8] == ["3A6C", "4D2A", "1336D"]:
                return "岚", "B9.296 / B9.514 岚命中标签 1336D", None
            if part[5:8] == ["0", "4D2A", "1732"]:
                return "霜冻之箭候选", "B9.896 / B9.936 霜冻箭标签 1732", None
        if hero == "布丽吉塔" and tags == "362F,73C4":
            return "鼓舞士气（状态通知）", "鼓舞士气标签 · 状态变化方向未定", None
        if (hero, tags) in self.table:
            row = self.table[hero, tags]
            return row["skill"], row["skill_basis"], None
        if (tags + ",").startswith(("302,78D,20EC,2D1C,81DF,9A1,10130,EC60,", "302,20EC,2D1C,81DF,9A1,10130,EC60,")):
            return "快速近身攻击", "通用近战标签", None
        fields = tags.split(",")
        item = indexed_impact(hero, tags)
        if item:
            return *impact_label(item), None
        for pat, labels in self.rules.get(hero, ()):
            if (len(fields) >= len(pat) and len(labels) == 1
                    and all(x == "?" or x == y for x, y in zip(pat, fields))):
                return next(iter(labels)), "英雄与伤害标签匹配", None
        matched = skill_hit(hero, fields)
        if matched:
            return matched["skill"], "技能图完整标签 · 节点 " + matched["nodes_01B"], None
        # An Echo duplicate, or a projectile landing after a hero switch.
        # Only use a signature with one unambiguous owner and label.
        if len(fields) >= 4:
            other = {(h, next(iter(labels))) for h, patterns in self.rules.items()
                     for pat, labels in patterns if len(labels) == 1
                     and (len(pat) >= 5 or {hero, h} == {"回声", "卡西迪"} and len(pat) >= 3)
                     and tuple(fields[:len(pat)]) == pat}
            if len(other) == 1:
                h, label = other.pop()
                return label, h + "的伤害标签，命中时角色已变化或处于复制状态", h
        return None, None, None

    def match(self, hero, tags):
        return self.resolve(hero, tags)[:2]


def confirm_hits(events, perks):
    """Narrow weak labels only with a second event by the same firing player."""
    launches, darts = {}, {}
    for row in events:
        t, kind, p, q, label = row[:5]
        if kind == "a":
            launches[p, label] = t
            continue
        if kind != "d":
            continue
        # A dart that deals zero damage can still trigger the perk. Require
        # both the launch and the contact in that case.
        if label == "麻醉镖" and (row[5] or 0 <= t-launches.get((p, label), -100) <= 64):
            darts[p] = t
        elif label == "瞄准射击（直击候选）":
            u = launches.get((p, "瞄准射击"))
            if u is not None and 0 <= t-u <= 32 and (len(row) <= 11 or not row[11]):
                row[4] = "瞄准射击（直击）"
                row[6] = row[6].replace("脚本图候选", f"直击标签与 T {u} 瞄准射击吻合")
        elif label in ("局部麻醉候选", "霜冻之箭候选"):
            perk = label.removesuffix("候选")
            u = darts.get(p) if perk == "局部麻醉" else launches.get((p, perk))
            if u is None or not 0 <= t-u <= (190 if perk == "局部麻醉" else 45):
                continue
            picks = perks.get(p) or perks.get(str(p), ())
            if any(rec[3] == perk and rec[0] <= u for rec in picks):
                row[4] = perk
                row[6] = f"威能选择与 T {u} " + ("麻醉镖命中" if perk == "局部麻醉" else "霜冻箭发射") + "吻合 · " + row[6]


class Finishes:
    """Link timelines, fatal hit markers and participant notices by victim.

    The same notice is delivered to multiple players. The timeline can be
    one tick later than the combat packet. Never mark two hits for one KO.
    """

    def __init__(self):
        self.helpers = defaultdict(set)
        self.lethal = defaultdict(list)
        self.indirect = defaultdict(list)

    def device(self, t, target, row):
        # Device/terrain hits have no player slot. Attribute only the
        # fatal event, and only when a separate notice names its victim.
        tags, amount = row["resources"], (row["fields_a"] >> 15) / 256
        if not amount:
            return
        label = indirect_label(tags)
        if label in ("环境伤害", "载具碰撞") or label in DEVICE_HERO:
            self.indirect[t, target].append((label, amount))

    def indirect_hit(self, t, p, q, hero_at):
        candidates = [(tick, label, amount) for tick in (t, t-1, t+1)
                      if (tick, q) in self.helpers
                      for label, amount in self.indirect.get((tick, q), ())
                      if (label in ("环境伤害", "载具碰撞") and p == q) or
                      (label in DEVICE_HERO and p in self.helpers[tick, q] and
                       (hero_at(p, tick) or hero_at(p, t)) == DEVICE_HERO[label])]
        return candidates[0] if len(candidates) == 1 else None

    def notice(self, tick, target, participants):
        if target is not None:
            self.helpers[tick, target].update(p for p in participants if p is not None)

    def pair(self, tick, source, victim, damage):
        # Prefer one exact marked finishing blow even with multiple pellets
        # or two attacks on one tick. A lone, unmarked hit needs a notice.
        candidates = [t for t in (tick, tick-1, tick+1) if (t, victim) in self.helpers]
        marked = [e for t in candidates or [tick, tick-1, tick+1]
                  for e in self.lethal[t, victim] if e[2] == source and not e[8]]
        if len(marked) == 1:
            event = marked[0]
            event[6] += " · 致死标记"
        else:
            same = [e for t in candidates or [tick] for e in damage.get((t, victim), ())
                    if e[2] == source and e[5] > 0 and not e[8]]
            event = same[0] if len(same) == 1 else None
        frame = event[0] if event else candidates[0] if len(candidates) == 1 else tick
        if event and frame != tick:
            event[6] += f" · 时间轴阵亡 T {tick}"
        return event, sorted(self.helpers.get((frame, victim), set()) - {source, victim})
