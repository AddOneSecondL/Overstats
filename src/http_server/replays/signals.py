"""Sparse hero state signals and action labels, version 156318."""
import csv
import math
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

from .objectives import bit
from .combat import AttackLabels, FIRING_MODES, STATE_MODES, Finishes, confirm_hits
from .event_index import NODE_PREFERRED, ultimate, volley, volley_label
from .statuses import Statuses
from .recovery import Recovery, label_heals


def table(filename):
    with Path(__file__).with_name(filename).open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


PERKS = {int(row["perk_134"], 16): row for row in table("hud_perks.csv")}
SKILLS = {(row["hero"], row["tags"]): row for row in table("combat_tags.csv")}
LABELS = AttackLabels(SKILLS)
ACTIONS = {(int(row["hero_model_hex"], 16), int(row["script"]), int(row["state"])): row
           for row in table("volley_nodes.csv") if "/" not in row["categories"] and row["names"]}


def scalar(v, start, mode):
    """Property scalar. Accept only tested encodings and canonical ranges."""
    width = {'0001': 32, '0110': 8, '1010': 4}.get(mode)
    if not width:
        return None, None
    n = bit(v, start, width)
    if n is None or (width == 8 and not 16 <= n < 128):
        return None, None
    if width == 32:
        n, = struct.unpack('<f', n.to_bytes(4, 'little'))
    return n, width


def prefix(code):
    return "10" + format(code, "016b")[::-1]


# Empirical 16-bit windows immediately before a float. They are local
# signatures, not universal ability IDs. State and delta layouts can differ.
# (label, delta prefix, keyframe prefix, observed duration, action lag)
# Lag is timer start minus launch, in ticks. -1 means no matching volley.
# Negative offsets below -1 are wind-ups, resolved once the launch is known.
# Some forms and rounds have alternate tags for the same clock.
COOLDOWNS = {
 '美': [('急冻',0x98a8,0x98a8,12,-1),('冰墙',0x8590,0x8590,7,-1)],
 '安娜': [('生物手雷',0x80c8,0x80c8,12,41),('麻醉镖',0x8028,0x8030,14,44)],
 '雾子': [('铃',0xa210,0xa210,14,25),('瞬',0x95d0,0x95d0,7,-1)],
 '黑影': [('位移传动',0x8520,0x8520,7.5,101),('赛博空间',0x91a8,0x91a8,13,22)],
 '莫伊拉': [('生化之球',0xadb4,0xadb4,8,0),('消散',0x8064,0x8064,7,-1)],
 '艾什': [('短筒猎枪',0x80e8,0x80e8,10,24),('延时雷管',0x8910,0x8910,12,25)],
 '回声': [('黏性炸弹',0x8028,0x8037,6,39),('飞行',0x80a8,0x80a8,6,-1),('聚焦光线',0xa3a0,0xa3a0,8,-1)],
 '金驭': [('爆能水晶',0x86d0,0x86d0,8,9),('音速斥力场',0x8290,0x8290,7,-1),('屏障阵列',0x8650,0x8650,15,-1)],
 '死怨': [('交叉枪决',0x80b4,0x80b4,5,37),('机动闪避',0x8148,0x8148,6,-1),('纵情狂飙',0x8250,0x8250,15,-1)],
 '末日铁拳': [('火箭重拳',0x80e8,0x80e8,4,-1),('裂地重拳',0x8128,0x8128,7.5,-1),
          ('悍猛格挡',(0x8910,0x8039,0x803d,0x8b10),(0x8910,0x8030,0x8b10),8,-1)],
 '查莉娅': [('屏障充能',0x8b20,0x8b20,10,-1)],
 '温斯顿': [('喷射背包',0x8990,0x8990,5,-1),('屏障发射器',(0x8974,0x8990),0x8974,13,-1)],
 '巴蒂斯特': [('愈合冲击',0x88e8,0x88e8,12,-1),('维生力场',0x844c,0x8600,20,43)],
 '黑百合': [('抓钩',0x8990,0x8990,10,-1),('剧毒诡雷',0xb6a8,0xb6a8,15,50)],
 '半藏': [('音',0x8190,0x8190,12,0),('岚',0xd9d0,0xd9d0,8,0)],
 '弗蕾娅': [('上升气流',0x8508,0x8508,10,-1),('疾冲充能',0x80a9,0x8620,4.5,-1)],
 '索杰恩': [('干扰弹',0x8108,0x8108,15,31),('机动滑铲',0x95d0,0x95d0,7,-1)],
 'D.Va': [('推进器',0x89d0,0x89d0,4,-1)],
 '探奇': [('钻头突刺',0x8064,0x8064,8,-1),('钻地',0x80e8,0x80e8,8,-1)],
 '飞天猫': [('呼噜噜',0x8694,0x8694,12,-1)],
 '血律': [('焕生无人机',0x88e8,0x88e8,14,9)],
 '西格玛': [('质量吸附',0x8108,0x8108,10,28)],
 '卡西迪': [('战术翻滚',0x83a0,0x83a0,5,-1),
          ('闪光弹',(0x8028,0xa0ea),0x8031,12,22),
          ('银质子弹',(0x8021,0x8022),0x8030,8,0)],
 '斩仇': [('飞空斩击',0x8284,0x8284,7,52),('旋风疾步',0x8ae8,0x8ae8,10,-1)],
 '猎空': [('闪现充能',(0x8409,0x8410,*range(0x8414,0x8600,0x40)),0x862a,3,-1),
        ('闪回',0x8449,0x860b,12,-1)],
 '源氏': [('影',0x8404,0x8404,8,-1)],
 '死神': [('暗影步',0xae50,0xae50,10,-1),('幽灵形态',0x8f84,0x8f84,8,-1)],
 '布丽吉塔': [('流星飞锤',(0x8308,0x828e),(0x8308,0x828e),4,-1),
           ('恢复包充能',(0x8480,0x8410),0x8675,6,-1),
           ('能量盾击',(0x8e54,0x8e43),(0x8e54,0x8e43),5,-1)],
 '骇灾': [('狂跃',(0x81c8,0x86e8,0x8698,0x8640),(0x86e8,0x8698,0x8640),5.5,-1),
        ('尖刺墙',(0x8d28,0x8c9c,0x8c44),(0x8d28,0x8c9c,0x8c44),12,0)],
 '托比昂': [('部署炮台',0x8ae8,0x8ae8,12,-3),('热力过载',0x8910,0x8910,10,-1)],
 '西拉': [('追踪弹',0x8290,0x8290,10,-21),('锚点无人机',0x80e8,0x80e8,11,-12),
        ('震地手雷',0x8728,0x8728,7,-6)],
 '狂鼠': [('捕兽夹',0x8028,0x8030,10,31)],
 '法老之鹰': [('震荡冲击',0x8ad0,0x8ad0,8,31)],
 '安燃': [('熠闪舞',(0x8084,0x8088),(0x8084,0x8088),8,-1)],
 # Further 156318 clocks. Intervals were checked against localized volley
 # nodes, entity lifetimes, ability cues and decreasing keyframe readings.
 # A timer can start after an ability ends; keep launch and timer separate.
 '堡垒': [('A-36战术榴弹',(0x88d0,0x8030),(0x88d0,0x8030),8,31)],
 '奥丽莎': [('能量标枪',0x80e8,0x80e8,7,22),('强固防御',0x8084,0x8084,15.5,-1),
         ('标枪旋击',0x82c8,0x82c8,8,-1)],
 '路霸': [('链钩',0x8150,0x8150,6,-1),('废品压缩器',0x8a10,0x8a10,10,38)],
 '哈德逊': [('大摆拳',(0x86d0,0x85d9),(0x86d0,0x85d9),6,-1),
         ('飞檐索',(0x8728,0x86e8),(0x8728,0x86e8),6,-1),
         ('挡雨伞',(0x9284,0x9273),(0x9284,0x9273),8,-1)],
 '拉玛刹': [('吞噬漩涡',0x8250,0x8250,11,38),('天罚形态',0x84e8,0x84e8,8,-1)],
 '毛加': [('蛮力冲撞',0x8d90,0x8d90,6,-1),('心脏过载',0x8dd0,0x8dd0,12,-1)],
 '渣客女王': [('锯齿利刃（格雷西）',0x9b08,0x9b08,6,0),('血斩',0x8c74,0x8c74,7,-1),
          ('命令怒吼',0x82c8,0x82c8,10,-1)],
 '无漾': [('翻江浪',0x8184,0x8184,14,-1),('飞流步',0x89d0,0x89d0,8,-1)],
 '瑞稀': [('疗魂斗笠',0x80e8,0x80e8,6,-1),('替魂纸人',0x80a8,0x80a8,12,-1),
        ('缚魂锁链',0x80c8,0x80c8,12,-1)],
 '莱因哈特': [('冲锋',0xaca8,0xaca8,10,-1)],
 '破坏球': [('工程抓钩',0x9d08,0x9d08,5,-1)],
 '秩序之光': [('传送面板',0x99b4,0x99b4,12,-1)],
 '埃姆雷': [('虹吸冲击枪',0x8590,0x8590,11,-1)],
 # 156318. Scene transitions and perk choices can
 # change the prefix. Do not use a field with no matching snapshot as a key.
 '卢西奥': [('切歌',0x81d0,(),.25,-1),('强音',0x9308,0x9308,12,-1),
         ('音波',(0x81f8,0x81ec,0x80e0),(),5,-1)],
 '士兵：76': [('螺旋飞弹',(0x8420,0x8402,0x8404),(),6,0),('生物力场',0x8108,0x8108,15,0)],
 '生命之梭': [('回春疾行',(0x8024,0x84e8),(0x8035,0x84e8),5,-1),
          ('生命之握',0x8150,0x8150,18,-1),('花瓣平台',(0x84e8,0xc610),(0x84e8,0xc610),12,-1)],
 '天使': [('守护天使',(0x8084,0x8082,0x8088),(),1.5,-1),
        ('重生',(0x8a10,0x9148),(0x8a10,0x9148),30,-1),
        ('快速治疗',(0x84e8,0x8461,0x84e1,0x8561,0x85e1,0x8440,0x8510),0x84e8,12,-1)],
 '朱诺': [('滑翔推进',(0x8ca0,0x8aa3),(0x8ca0,0x8aa3),6,-1),
        ('脉冲星飞雷',(0x8308,0x82a6),(0x8308,0x82a6),10,30),
        ('超能环域',(0x8d20,0x8aab),(0x8d20,0x8aab),14,19)],
}
WINDUPS = {label: -lag for skills in COOLDOWNS.values() for label, *_, lag in skills if lag < -1}
VARIABLE_LAGS = {"飞空斩击": range(48, 58), "闪光弹": range(24, 8, -1),
                 "脉冲星飞雷": range(30, 56, 5), "超能环域": (19, 12),
                 "螺旋飞弹": (0,), "生物力场": (0,)}
ALTERNATE_CLOCKS = {"麻醉镖": 12, "裂地重拳": 6.5, "悍猛格挡": 7, "屏障发射器": 11,
                    "脉冲星飞雷": 9}
PERK_SELECT = '10000100010011000100110011000010'
PERK_SNAPSHOT = '0011000100110011000010'
SOURCE = re.compile(r'10111([01]{32})1111111000011000')
FIELDS = {c: re.compile(prefix(c)) for c in (0x152,0x156,0x6c4,0x6c9,0xe8fe,0xb7f1,0x5d1d,0x4ff2)}
ANA_HEAL = "0111001000000011111110000110000100100100011100000000000000000001"
TICK = .016


def bits(x, n=16):
    return format(x, '0%db'%n)[::-1]


# Discord's inferred reapplication timer is on the recipient, not on Zen.
# Require the observed property boundaries as well as its exact 6.0 float.
# The same duration on Zen's 0x8400 is Transcendence and must stay separate.
DISCORD_LOCK = re.compile("0000" + bits(0x860d) + bits(0x40c00000, 32)
                          + "(?:1010000000|1000001000)")


def target_clocks(markers, hero_at, teams, rounds):
    """Join a target timer only when one opposing player could own it."""
    result = defaultdict(list)
    if not teams:
        return result
    for t, q in sorted(markers):
        if not teams.get(q) or not hero_at(q, t) or not any(a <= t <= b for a, b in rounds):
            continue
        candidates = [p for p, team in teams.items() if team and team != teams[q]
                      and hero_at(p, t) == "禅雅塔"]
        if len(candidates) == 1:
            result[candidates[0]].append([t, q, "乱", 6])
    return result


def scalar_hits(v, code, maximum=6000):
    for m in FIELDS[code].finditer(v):
        i = m.end()
        mode = v[i:i+4]
        x, width = scalar(v, i+4, mode)
        if width and (x == 0 or .001 <= x <= maximum):
            yield x


def timers(v, hero, key):
    for label, delta, snapshot, limit, lag in COOLDOWNS.get(hero, []):
        field = snapshot if key else delta
        tags = field if isinstance(field, tuple) else (field,)
        if label=='维生力场' and key:
            # The low bits advance with successive casts.
            tags=range(0x8600,0x8620)
        for tag_id in tags:
            tag=bits(tag_id)
            j=v.find(tag)
            while j >= 0 and j+48 <= len(v):
                x, = struct.unpack('<f',bit(v,j+16,32).to_bytes(4,'little'))
                # Immortality field snapshots keep sub-ms precision.
                precise=label=='维生力场' and key
                if precise and not 10500<j<15500:
                    j=v.find(tag,j+1)
                    continue
                if .0006 < x <= limit+.00001 and (precise or abs(round(x,3)-x)<.000005):
                    # A later loadout can reuse the same bits for a different
                    # ability. Reject ambiguous tails rather than joining them.
                    if ((label == "花瓣平台" and tag_id == 0x84e8 and x <= 5)
                            or (label == "重生" and tag_id == 0x8a10 and x <= 1.5)):
                        j = v.find(tag, j+1)
                        continue
                    if not key and label == "屏障发射器" and tag_id == 0x8990 and x <= 5:
                        # Same field as Jump Pack on one layout.
                        j = v.find(tag,j+1)
                        continue
                    alt = ALTERNATE_CLOCKS.get(label)
                    initial = alt if alt and not key and alt-.31 <= x <= alt+.00001 else limit
                    yield label, round(x,3), initial, lag
                j = v.find(tag,j+1)


def unique(values):
    values = set(values)
    if len(values) == 1:
        return values.pop()


class Signals:
    """Keep exact samples separate from estimates; no match-specific role assumptions."""

    def __init__(self, players, events):
        self.events = []
        self.hp = {p: [] for p in players}
        self.max_hp = defaultdict(Counter)
        self.max_ult = defaultdict(Counter)
        self.ult = defaultdict(list)
        self.clocks = defaultdict(lambda: defaultdict(list))
        self.discord_markers = set()
        self.perks = defaultdict(list)
        self.casts = defaultdict(list)
        self.stops = defaultdict(set)
        self.last = {}
        self.deaths = {}
        self.actions = set()
        self.snapshots = defaultdict(list)
        self.pending_perks = {}
        self.projectiles = {}
        self.landings = defaultdict(list)
        self.statuses = Statuses()
        self.used = set()
        self.packs = defaultdict(set)
        self.hurt = {}
        self.participants = {}
        self.finishes = Finishes()
        self.arrows = defaultdict(list)
        self.inspire_hit = {}
        self.healing = Recovery()
        self.healing_orbs = defaultdict(list)
        self.silver_hits = {}
        self.anran_casts = {}
        self.revival_cues = defaultdict(set)
        for i, row in enumerate(events, 1):
            t, p, kind = row["tick"], row["player"], row["kind"]
            if kind == "death_candidate":
                self.deaths[t, row["target"]] = (i, row["source"])
            if p in players and kind in ("ultimate", "health_pack"):
                self.add(t, "u" if kind == "ultimate" else "p", p, None, row["label"], None, "对局时间轴")
                if kind == "ultimate":
                    self.casts[p].append(t)
                else:
                    self.packs[p].add(t)

    def add(self, t, kind, p, q, label, number, basis, head=None, death=None, state=None):
        self.events.append([t, kind, p, q, label, number, basis, head, death,
                            len(self.events)+1, None, state])

    def slot(self, p, hero, v, key, t):
        if not key:
            for code in (0xe8fe, 0xb7f1):
                for x in scalar_hits(v, code, 50000):
                    self.healing.counter(t, p, f"{code:X}", x)
            j = v.find(ANA_HEAL)
            if j >= 0 and j + 96 <= len(v):
                x, = struct.unpack("<f", bit(v, j+64).to_bytes(4, "little"))
                if 0 <= x < 50000:
                    self.healing.counter(t, p, "E24", x)
        pattern = PERK_SNAPSHOT if key else PERK_SELECT
        i = v.find(pattern)
        if i < 0:
            return
        start = i + len(pattern)
        if start + (16 if key else 23) > len(v):
            return
        guid = bit(v, start, 16)
        row = PERKS.get(guid)
        if not row:
            return
        if not key and hero in (None, "未知英雄") and bit(v, start+16, 7) == 12:
            # A selection can arrive just before a joining player's first
            # actor. Hold it until that hero's own snapshot agrees.
            self.pending_perks[p, guid] = t
            return
        if row["hero"] != hero:
            return
        if key:
            self.snapshots[p, guid].append(t)
            prev = self.pending_perks.pop((p, guid), None)
            if prev is not None and 0 < t-prev <= 314:
                self.perks[p].append([prev, hero, int(row["tier"]), row["name"], f"{guid:04X}", t])
                self.add(prev, "r", p, None, row["name"], None, "威能选择与首个角色快照吻合")
        elif bit(v, start+16, 7) == 12:
            self.pending_perks.pop((p, guid), None)
            self.perks[p].append([t, hero, int(row["tier"]), row["name"], f"{guid:04X}", None])
            self.add(t, "r", p, None, row["name"], None, "威能选择记录")

    def reset(self, p, t):
        self.stops[p].add(t)
        self.last.pop(p, None)
        self.hp[p].append([t, None, None, "R", None])

    def recovery(self, p, oid, v, t, before, delta, slots, owners, heroes):
        # A matching source slot, actor, team and fresh timestamp are all
        # required. A marker does not specify the individual heal amount.
        sources = set()
        teams = {pid: team for pid, team in slots.values()}
        for match in SOURCE.finditer(v):
            i = match.start(1)
            slot = bit(v, i)
            if slot not in slots or bit(v, i+32, 88) != 0x12d428040000000187f:
                continue
            width = {3: 16, 4: 32}.get(bit(v, i+120, 4))
            if not width or bit(v, i+124+width, 109) != 0x1d000000269f266666c00008006c:
                continue
            stamp = bit(v, i+124, width)
            src, team = slots[slot]
            actor = bit(v, i+233+width)
            key = stamp, src, oid
            if (actor in slots or owners.get(actor) != src or team != teams.get(p)
                    or t-stamp not in (0, 1) or key in self.used):
                continue
            self.used.add(key)
            sources.add(src)
        pickup = any(before < u <= t+1 and abs(t-u) <= 2 for u in self.packs[p])
        if pickup or self.hurt.get(p, 0) > before:
            self.add(t, "h", None, p, "血量净增", delta, "急救包窗口" if pickup else "同期有伤害",
                     state="来源未区分")
        elif len(sources) > 1:
            for code in (0x5d1d, 0x4ff2):
                amount = unique(x for x in scalar_hits(v, code, 400) if x)
                if amount:
                    self.healing.target[t, p, f"{code:X}"] = amount
            self.add(t, "m", None, p, "多来源回血", delta, "多个来源标记", state="多来源重叠")
            self.events[-1][10] = [[src, None, heroes.get(src, ""), "来源标记", "", "仅知合计"]
                                   for src in sorted(sources)]
        elif sources:
            src = sources.pop()
            self.add(t, "h", src, p, "自身恢复" if src == p else "友方回血", delta,
                     "来源与实体一致，数值为血量净增", state="自身净增" if src == p else "友方净增")
        else:
            self.add(t, "h", None, p, "血量净增", delta, "相邻生命值读数", state="来源未区分")

    def actor(self, p, hero, oid, v, key, t, slots, owners, heroes):
        hp = unique(x for x in scalar_hits(v, 0x6c4) if x <= 1500)
        cap = unique(x for x in scalar_hits(v, 0x6c9) if 50 <= x <= 1500)
        if cap and key:
            self.max_hp[hero][cap] += 1
        if hp is not None or cap:
            self.hp[p].append([t, round(hp, 3) if hp is not None else None, cap,
                               "K" if key else "H", oid])
        if hp is not None:
            prev = self.last.get(p)
            if prev:
                u, old, actor = prev
                if not key and actor == oid and 0 < t-u <= 313 and 0 < old < hp and not cap:
                    self.recovery(p, oid, v, t, u, round(hp-old, 3), slots, owners, heroes)
            self.last[p] = (t, hp, oid)
        for x in scalar_hits(v, 0x152):
            if 200 <= x <= 5000 and x % 5 == 0:
                self.max_ult[hero][x] += 1
        self.statuses.observe(p, hero, oid, v, key, t, self.actions, self.casts)
        value = unique(scalar_hits(v, 0x156))
        if value is not None:
            self.ult[p].append((t, hero, value, key))
        if not key and "禅雅塔" in heroes.values() and DISCORD_LOCK.search(v):
            self.discord_markers.add((t, p))
        self.observe_clocks(p, hero, oid, v, key, t)

    def observe_clocks(self, p, hero, oid, v, key, t):
        """Read actor-local countdown samples. A keyframe cannot start a clock."""
        for label, x, limit, lag in timers(v, hero, key):
            rows = self.clocks[p][label]
            if rows and rows[-1][1] == hero and rows[-1][4] == oid:
                u, y = rows[-1][3][-1]
                elapsed = (t-u)*TICK
                drift = y-x-elapsed
                # Juno's torpedo timer can lose a second between two samples.
                # Keep that observation on the existing cast, including at 8.968.
                reduced = label == "脉冲星飞雷" and abs(drift-1) < .025
                if 0 < t-u <= 314 and 0 < x < y and (abs(drift) < max(.23, elapsed*.65) or reduced):
                    rows[-1][3].append([t, x])
                    continue
            # Rebuilding a destroyed turret uses the same field as placing
            # one. Only the six-second timer has a matching throw.
            if label == "部署炮台" and 5.69 <= x <= 6:
                limit = 6
            # Crossfade takes only 15-16 ticks. A generic 25-tick debounce
            # would miss a second switch and a .31s tolerance accepts any float.
            margin, gap = (.012, 14) if label == "切歌" else (.31, 25)
            if key or x < limit-margin or (rows and t-rows[-1][0] < gap):
                continue
            cast = None
            if lag >= 0:
                # The thrown sword's travel and a cancelled grenade animation
                # can move the timer relative to the launch.
                offsets = VARIABLE_LAGS.get(label, range(max(0, lag-2), lag+3))
                cast = next((t-dt for dt in offsets if (p, label, t-dt) in self.actions), None)
            if label in ("银质子弹", "螺旋飞弹", "生物力场") and cast is None:
                continue
            rows.append([t, hero, cast, [[t, x]], oid])
            self.add(t, "c", p, None, label, None, f"计时读数 {x} 秒 · 技能推定")

    def action(self, p, model, row, t):
        codes = row["codes"]
        key = (model, *codes[:2])
        action = ACTIONS.get(key) if len(codes) == 6 else None
        label = action["names"] if action else FIRING_MODES.get(key)
        basis = action["categories"] if action else "角色和发射动作"
        item = volley(model, codes)
        if item and (not label or (model, codes[1]) in NODE_PREFERRED):
            label, basis = volley_label(item)
        if model == 0x141 and label in ("风", "音", "岚"):
            self.arrows[p].append((t, label))
        if model == 0x1C46 and len(codes) >= 2 and codes[1] == 9:
            self.healing_orbs[p].append(t)
        if not label and len(codes) >= 2:
            label = STATE_MODES.get(model, {}).get(codes[1])
            basis = "同版本英雄发射状态"
            if model == 0x2A3 and codes[1] == 5 and any(0 <= t-u <= 550 for u in self.casts[p]):
                label, basis = "神射手", "终极技能期间的逐目标射击"
            elif model == 0x380 and codes[0] == 4 and (t, p) in self.deaths:
                label, basis = "临别礼物", "狂鼠阵亡同帧掉落"
            elif model == 0x3A46 and tuple(codes[:2]) in ((11, 13), (11, 18)):
                label, basis = "锥命中后联动", "命中后首段" if codes[1] == 13 else "命中后第二段"
        if not label:
            label = "发射动作"
            basis = "动作编号 " + "/".join(map(str, codes[:2])) + "，尚无对应技能名"
        self.actions.add((p, label, t))
        if label in ("风", "岚", "霜冻之箭", "瞄准射击", "铃", "生物手雷", "废品压缩器"):
            for oid in row.get("related", ()):
                self.projectiles[oid] = (p, t, label)
        self.add(t, "a", p, None, label, None, basis)
        return label

    def cue(self, t, p, stimulus):
        """Voice triggers are witnesses, not confirmed skills by themselves."""
        if stimulus in (0x9A, 0x486, 0x5A):
            self.revival_cues[stimulus].add((t, p))
            return
        mode = {0x1958: "朱羽焚", 0x1959: "朱羽焚", 0x1918: "朱羽焚",
                0x1917: "朱魂返", 0x1911: "朱魂返", 0x197E: "朱魂返"}.get(stimulus)
        if mode and p in self.casts:
            for u in self.casts[p]:
                if 0 <= t-u <= 8:
                    self.anran_casts[p, u] = mode

    def projectile_frame(self, t, entries):
        """Keep impact positions for one tick. Ignore projectile snapshots."""
        self.landings.clear()
        for e in entries:
            if e.oid not in self.projectiles:
                continue
            p, u, label = self.projectiles[e.oid]
            if not 0 < t-u <= 250:
                continue
            for row in e.notices:
                if row["tag"] == "object" and row["state_tick"] == t:
                    self.landings[p].append((row["xyz"], u, label))
                    if label in ("铃", "生物手雷") and (row["mode"] or label == "生物手雷"):
                        self.statuses.pulses[t+2, p].append((label, row["xyz"], u))

    def hits(self, t, notices, owners, heroes, selections=None):
        # Pair incoming notices and outgoing feedback only within one frame.
        feedback, incoming = defaultdict(list), []
        for p, notice in notices:
            tag = notice["tag"]
            if tag == "2.3" and math.isfinite(notice["value"]):
                self.healing.dealt.add((t, p))
                q = owners.get(notice["actor"])
                feedback[p, q, round(notice["value"]*256)].append(notice)
            elif tag == "2.0":
                source = owners.get(notice["slot"])
                if source:
                    incoming.append((source, p, notice))
                else:
                    self.finishes.device(t, p, notice)
            elif tag == "2.8":
                victim = owners.get(notice["target"])
                self.finishes.notice(t, victim, (owners.get(r["slot"]) for r in notice["rows"]))
        for p, q, row in incoming:
            amount = row["fields_a"] >> 15
            if amount:
                self.hurt[q] = t
            replies = feedback[p, q, amount]
            flags = unique(r["flags"] for r in replies)
            crit = flags is not None and flags & 1
            head = ("双标记候选" if row["fields_b"] & (1 << 43) else "仅暴击") if crit else None
            tags = ",".join(f"{k:X}" for k in row["resources"])
            label, basis, firing_hero = LABELS.resolve(heroes.get(p), tags)
            selected = (selections or {}).get(p)
            if not label and selected and selected != heroes.get(p):
                # A slot can have a new selection and an older actor until
                # the next snapshot (also seen at the end of Duplicate).
                name, evidence, other = LABELS.resolve(selected, tags)
                if name and other is None:
                    label, firing_hero = name, selected
                    basis = selected + " · 英雄选择通知与受击标签吻合 · " + evidence
            target = row.get("point_target")
            if target and label in ("风 / 岚", "瞄准射击（直击候选）", "霜冻之箭候选"):
                matches = {(u, mode) for xyz, u, mode in self.landings.get(p, ())
                           if math.dist(xyz, target) < .05}
                if len(matches) == 1:
                    u, mode = matches.pop()
                    if (mode == "瞄准射击" and label == "瞄准射击（直击候选）"
                            or mode in ("风", "岚") and label == "风 / 岚"):
                        label = "瞄准射击（直击）" if mode == "瞄准射击" else mode
                        basis = f"T {u} 发射的弹体与受击点同帧相距不足 5 厘米"
            if heroes.get(p) == "路霸" and tags == "78D,8E4F":
                u = next((t-dt for dt in range(1, 46) if (p, "废品压缩器", t-dt) in self.actions), None)
                if u is not None:
                    label, basis = "废品压缩器", f"T {u} 投掷后短时内命中 · 依时序推定"
            if heroes.get(p) == "安燃" and tags.startswith("9A3,811F,73C4,EC60,1FD,11F01,11F01,1203C,"):
                u = next((u for u in self.casts[p] if 0 <= t-u <= 160), None)
                if u is not None:
                    label = self.anran_casts.get((p, u), "安燃终极技能")
                    basis = f"T {u} 终极技能与 5922.786 爆炸标签"
                    if (p, u) in self.anran_casts:
                        basis += " · 语音触发类型吻合"
            # The bleed prefix is shared with Genji. Tie each tick to the
            # piercing shot on this exact target, including its last partial tick.
            if label == "银质子弹" and amount:
                self.silver_hits[p, q] = t
            elif (heroes.get(p) == "卡西迪" and
                  tuple(row["resources"][:4]) == (0xBEC9, 0x490F, 0xAD31, 0x7B24)):
                since = t - self.silver_hits.get((p, q), t)
                if 0 < since <= 95:
                    label, basis = "银质子弹（持续伤害）", f"流血标签 · 同一目标在 {since} 帧前被银质子弹击中"
                else:
                    label, basis = "流血", "持续伤害标签，未找到同一目标上的先行直击"
            if not amount and heroes.get(p) == "雾子" and tags in ("4D2A,8E4F", "4D2A,7B1E,8E4F"):
                # The grenade's flight time depends on range. Require an
                # actual throw by this player as well as the contact tag.
                lag = next((dt for dt in range(1, 46) if (p, "铃", t-dt) in self.actions), None)
                if lag:
                    label, basis = "铃", f"投掷后 {lag} 帧出现零伤害接触"
            if heroes.get(p) == "布丽吉塔":
                if amount and p != q and label in ("火箭连枷", "流星飞锤", "能量盾击"):
                    self.inspire_hit[p] = t
                elif (not amount and p == q and tags == "362F,73C4"
                      and self.inspire_hit.get(p) == t-262):
                    label, basis = "鼓舞士气结束", "上次命中后 262 帧自身零伤害记录 · 依持续恢复时序推断"
            if label == "风 / 岚":
                recent = [(u, skill) for u, skill in self.arrows[p] if 0 <= t-u <= 62]
                # A normal arrow can land just after Storm Arrows runs out.
                # Its launch row has a zero variant, not 3A6C / 1336D.
                if (len(recent) > 1 and tags.startswith("161,3BF,9A2,1E1E,2D38,0,4D2A,")
                        and recent[-1][1] == "风" and t-recent[-1][0] <= 24
                        and all(t-u > 45 or skill == "风" for u, skill in recent)):
                    recent = [recent[-1]]
                if recent and len({skill for _, skill in recent}) == 1:
                    u, label = recent[-1]
                    basis = f"箭矢标签与 T {u} 发射动作吻合"
            if not label:
                label = "伤害" if amount else "无伤害命中"
                basis = "受击标签 " + (tags or "空") + "，尚无对应技能名"
            value = unique(r["value"] for r in replies)
            self.add(t, "d", p, q, label, round(value if value is not None else amount/256, 3),
                     basis + (" · 双向" if replies else " · 受击"), head, state=firing_hero)
            if amount and flags is not None and flags & 2:
                self.finishes.lethal[t, q].append(self.events[-1])
            if amount:
                self.statuses.contact(t, p, q, label, tags)

    def finish(self, hero_at, rounds, position_at=None, teams=None):
        confirm_hits(self.events, self.perks)
        self.healing.split(self.events, hero_at, rounds)
        label_heals(self.events, hero_at, self.healing_orbs)
        damage = defaultdict(list)
        for e in self.events:
            if e[1] == "d":
                damage[e[0], e[3]].append(e)
        for (t, q), (idx, p) in self.deaths.items():
            if q not in self.hp:
                continue
            self.stops[q].add(t)
            match, others = self.finishes.pair(t, p, q, damage)
            self.participants[idx] = others
            if match:
                match[8] = idx
            else:
                hit = self.finishes.indirect_hit(t, p, q, hero_at)
                if hit:
                    tick, label, value = hit
                    self.add(tick, "d", p, q, label, round(value, 3),
                             "受击标签与阵亡通知吻合 · 时间轴阵亡 T " + str(t), death=idx)
                    continue
                self.add(t, "d", p if p in self.hp else None, q, "阵亡", None,
                         "仅有阵亡记录，未能锁定具体伤害", death=idx)
        thresholds = {h: c.most_common(1)[0][0] for h, c in self.max_ult.items()}
        charge = defaultdict(list)
        for p, samples in self.ult.items():
            for t, hero, value, key in samples:
                limit = thresholds.get(hero)
                if not limit or value > limit*1.3:
                    continue
                pct = min(100, math.floor(value*100/limit))
                last = charge[p][-1] if charge[p] else None
                if (last and not key and last[1] == hero and pct < last[2]-2 and t-last[0] < 1200
                        and not any(last[0]-60 <= u <= t+65 for u in self.casts[p])):
                    continue
                charge[p].append([t, hero, pct, round(value, 3)])
            for tick in self.casts[p]:
                last = next((r for r in reversed(charge[p]) if r[0] <= tick), None)
                if last and last[2] >= 90 and hero_at(p, tick) == last[1]:
                    charge[p] = [r for r in charge[p] if not (
                        tick <= r[0] <= tick+300 and r[2] == 100 and r[1] == last[1])]
                    charge[p].append([tick, last[1], 0, None])
                    charge[p].sort(key=lambda r: r[0])
        for p, rows in self.perks.items():
            for entry in rows:
                entry[5] = next((u for u in self.snapshots[p, int(entry[4], 16)]
                                 if 0 <= u-entry[0] <= 314), None)
        for p, groups in self.clocks.items():
            for label, rows in groups.items():
                for row in rows:
                    row.pop()
                    if label in WINDUPS:
                        launch = row[0] + WINDUPS[label]
                        if (p, label, launch) in self.actions:
                            row[2] = launch
        fx = self.statuses.finish(self, hero_at, rounds, position_at, teams)
        ultimates = defaultdict(list)
        for p, ticks in self.casts.items():
            for t in ticks:
                hero = hero_at(p, t) or hero_at(p, t-1)
                mode = self.anran_casts.get((p, t))
                skill, loadout = ultimate(hero, mode)
                ultimates[p].append([t, hero, skill, loadout, self.statuses.targets.get((p, t))])
        self.events.sort(key=lambda e: e[0])
        return dict(charge=charge, thresholds=thresholds, perks=self.perks, cd=self.clocks, fx=fx,
                    ultimates=ultimates, target_cd=target_clocks(self.discord_markers, hero_at, teams, rounds),
                    kit={h: [[a, True] for a, *_ in rows] for h, rows in COOLDOWNS.items()})
