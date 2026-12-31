"""Build 156318 combat labels shared by the tactical event list and kill feed.

Keep the replay's ordered resource list. A weapon and its alternate fire
can share a model, and extra damage modifiers can follow the same attack.
"""
from collections import defaultdict

# Confirmed firing modes within otherwise shared volley graphs. The key is
# (hero model, script, state). Do not apply a state across different models.
FIRING_MODES = {
    (0x32, 10, 0): "震荡冲击",
    (0xE4, 14, 73): "天使冲击枪",
    (0x141, 8, 21): "竜", (0x141, 13, 4): "风", (0x141, 13, 43): "音",
    (0x141, 13, 85): "岚", (0x141, 13, 86): "岚",
    (0x216, 11, 14): "灭", (0x216, 11, 18): "辅助攻击模式",
    (0x225, 13, 4): "镖", (0x225, 13, 11): "辅助攻击模式",
    (0x2A3, 13, 11): "维和者", (0x2A3, 13, 15): "连射",
    (0x2280, 13, 26): "充能射击",
    (0x3A46, 13, 3): "锥", (0x3A46, 13, 49): "符",
    (0x4A40, 8, 21): "流星索", (0x4A40, 12, 43): "瞄准射击", (0x4A40, 12, 53): "速射弩",
    (0x6681, 9, 7): "追踪弹", (0x6681, 14, 50): "螺旋步枪",
}

# Additional attack prefixes observed alongside the firing modes, ability
# timings and hit amounts. Match the longest sequence including the hero.
ATTACKS = {
    "半藏": {"161,3BF,9A2,1E1E,2D3A,0,4D2A": "音"},
    "卡西迪": {
        "3BF,9A6,1E1E,2D27,4D2A,EC60,117DF,161,E31": "维和者",
        "3BF,9A5,980,2D28,4D2A,EC60,117DF": "连射",
        "4B1,11F2,2D29,4D2A": "闪光弹",
        "3BF,25A,955,9A6,2D2A,4D29,9CBF,EC44": "神射手",
    },
    "哈德逊": {"3BF,9A1,12E32,4D29": "审讯者"},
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
    "猎空": {"3BF,9A1,2D33,4D2A,490F,73C4,EC60,117DF": "脉冲双枪"},
    "破坏球": {
        "3BF,9A1,3F92,4D2A,73C4,AA23,117DF": "四联火炮",
        "3F94,78D,30CC,4D2B,BEC9,11FF4": "动力铁球",
        "78D,3F93,4D2B,BEC9": "重力坠击",
    },
    "禅雅塔": {"3BF,9A2,1E1E,2D6B,4D2A,EC60": "灭"},
    "死神": {
        "3BF,9A2,2D2D,35B2,4D2A,EA96,EC60,117DF": "地狱火霰弹枪",
        "3BF,9A3,2D2D,35B2,4D29,BEC9,12789,EC44,131E9": "恐怖扳机",
        "6FA,1FD,9A6,2D2E,4D2A,73C4,9CBF,EC44": "死亡绽放",
    },
    "源氏": {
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

    def match(self, hero, tags):
        if (hero, tags) in self.table:
            row = self.table[hero, tags]
            return row["skill"], row["skill_basis"]
        if (tags + ",").startswith(("302,78D,20EC,2D1C,81DF,9A1,10130,EC60,", "302,20EC,2D1C,81DF,9A1,10130,EC60,")):
            return "快速近身攻击", "通用近战标签"
        fields = tags.split(",")
        for pat, labels in self.rules.get(hero, ()):
            if (len(fields) >= len(pat) and len(labels) == 1
                    and all(x == "?" or x == y for x, y in zip(pat, fields))):
                return next(iter(labels)), "英雄与伤害标签匹配"
        # An Echo duplicate, or a projectile landing after a hero switch.
        # Only use a signature with one unambiguous owner and label.
        if len(fields) >= 4:
            other = {(h, next(iter(labels))) for h, patterns in self.rules.items()
                     for pat, labels in patterns if len(labels) == 1
                     and (len(pat) >= 5 or {hero, h} == {"回声", "卡西迪"} and len(pat) >= 3)
                     and tuple(fields[:len(pat)]) == pat}
            if len(other) == 1:
                h, label = other.pop()
                return label, h + "的伤害标签，命中时角色已变化或处于复制状态"
        return None, None


class Finishes:
    """Link timelines, fatal hit markers and participant notices by victim.

    The same notice is delivered to multiple players. The timeline can be
    one tick later than the combat packet. Never mark two hits for one KO.
    """

    def __init__(self):
        self.helpers = defaultdict(set)
        self.lethal = defaultdict(list)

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
