"""Sparse hero state signals and action labels, version 156318."""
import csv
import math
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

from .objectives import bit
from .combat import AttackLabels, FIRING_MODES, STATE_MODES, Finishes, confirm_hits
from .recovery import Recovery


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
# Negative lag indicates a timing candidate without a matching volley.
COOLDOWNS = {
 '安娜': [('生物手雷',0x80c8,0x80c8,12,41),('麻醉镖',0x8028,0x8030,12,44)],
 '雾子': [('铃',0xa210,0xa210,14,25),('瞬',0x95d0,0x95d0,7,-1)],
 '黑影': [('位移传动',0x8520,0x8520,7.5,101),('赛博空间',0x91a8,0x91a8,13,22)],
 '莫伊拉': [('生化之球',0xadb4,0xadb4,8,0),('消散',0x8064,0x8064,7,-1)],
 '艾什': [('短筒猎枪',0x80e8,0x80e8,10,24),('延时雷管',0x8910,0x8910,12,25)],
 '回声': [('黏性炸弹',0x8028,0x8037,6,39),('飞行',0x80a8,0x80a8,6,-1),('聚焦光线',0xa3a0,0xa3a0,8,-1)],
 '金驭': [('爆能水晶',0x86d0,0x86d0,8,9),('音速斥力场',0x8290,0x8290,7,-1),('屏障阵列',0x8650,0x8650,15,-1)],
 '死怨': [('交叉枪决',0x80b4,0x80b4,5,37),('机动闪避',0x8148,0x8148,6,-1),('纵情狂飙',0x8250,0x8250,15,-1)],
 '末日铁拳': [('火箭重拳',0x80e8,0x80e8,4,-1),('裂地重拳',0x8128,0x8128,7.5,-1),('悍猛格挡',0x8910,0x8910,8,-1)],
 '查莉娅': [('屏障充能',0x8b20,0x8b20,10,-1)],
 '温斯顿': [('喷射背包',0x8990,0x8990,5,-1),('屏障发射器',0x8974,0x8974,13,-1)],
 '巴蒂斯特': [('愈合冲击',0x88e8,0x88e8,12,-1),('维生力场',0x844c,0x8600,20,43)],
 '黑百合': [('抓钩',0x8990,0x8990,10,-1),('剧毒诡雷',0xb6a8,0xb6a8,15,50)],
 '半藏': [('音',0x8190,0x8190,12,-1),('岚',0xd9d0,0xd9d0,8,-1)],
 '弗蕾娅': [('上升气流',0x8508,0x8508,10,-1),('疾冲充能',0x80a9,0x8620,4.5,-1)],
 '索杰恩': [('干扰弹',0x8108,0x8108,15,31),('机动滑铲',0x95d0,0x95d0,7,-1)],
 'D.Va': [('推进器',0x89d0,0x89d0,4,-1)],
 '探奇': [('钻头突刺',0x8064,0x8064,8,-1),('钻地',0x80e8,0x80e8,8,-1)],
 '飞天猫': [('呼噜噜',0x8694,0x8694,12,-1)],
 '血律': [('焕生无人机',0x88e8,0x88e8,14,9)],
 '西格玛': [('质量吸附',0x8108,0x8108,10,28)],
}
PERK_SELECT = '10000100010011000100110011000010'
PERK_SNAPSHOT = '0011000100110011000010'
SOURCE = re.compile(r'10111([01]{32})1111111000011000')
FIELDS = {c: re.compile(prefix(c)) for c in (0x152,0x156,0x6c4,0x6c9,0xe8fe,0xb7f1,0x5d1d,0x4ff2)}
ANA_HEAL = "0111001000000011111110000110000100100100011100000000000000000001"
TICK = .016


def bits(x, n=16):
    return format(x, '0%db'%n)[::-1]


def scalar_hits(v, code, maximum=6000):
    for m in FIELDS[code].finditer(v):
        i = m.end()
        mode = v[i:i+4]
        x, width = scalar(v, i+4, mode)
        if width and (x == 0 or .001 <= x <= maximum):
            yield x


def timers(v, hero, key):
    for label, delta, snapshot, limit, lag in COOLDOWNS.get(hero, []):
        tags = [snapshot if key else delta]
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
                    yield label, round(x,3), limit, lag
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
        self.perks = defaultdict(list)
        self.casts = defaultdict(list)
        self.stops = defaultdict(set)
        self.last = {}
        self.deaths = {}
        self.actions = set()
        self.snapshots = defaultdict(list)
        self.effects = []
        self.used = set()
        self.packs = defaultdict(set)
        self.hurt = {}
        self.participants = {}
        self.finishes = Finishes()
        self.arrows = defaultdict(list)
        self.inspire_hit = {}
        self.healing = Recovery()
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
        guid = bit(v, start, 16)
        row = PERKS.get(guid)
        if not row or row["hero"] != hero:
            return
        if key:
            self.snapshots[p, guid].append(t)
        elif bit(v, start+16, 7) == 12:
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
        if (not key and hero == "黑百合" and t in self.casts[p]
                and bits(0x86b8)+bits(0x41700000, 32) in v):
            self.effects.append((t, p, p, "b", "红外侦测", 15))
        value = unique(scalar_hits(v, 0x156))
        if value is not None:
            self.ult[p].append((t, hero, value, key))
        for label, x, limit, lag in timers(v, hero, key):
            rows = self.clocks[p][label]
            if rows and rows[-1][1] == hero and rows[-1][4] == oid:
                u, y = rows[-1][3][-1]
                elapsed = (t-u)*TICK
                if 0 < t-u <= 314 and 0 < x < y and abs(y-x-elapsed) < max(.23, elapsed*.65):
                    rows[-1][3].append([t, x])
                    continue
            if key or x < limit-.31 or (rows and t-rows[-1][0] < 25):
                continue
            cast = next((u for u in range(t-lag-2, t-lag+3) if (p, label, u) in self.actions), None)
            rows.append([t, hero, cast, [[t, x]], oid])
            self.add(t, "c", p, None, label, None, f"计时读数 {x} 秒 · 技能推定")

    def action(self, p, model, row, t):
        codes = row["codes"]
        key = (model, *codes[:2])
        action = ACTIONS.get(key) if len(codes) == 6 else None
        label = action["names"] if action else FIRING_MODES.get(key)
        basis = action["categories"] if action else "角色和发射动作"
        if model == 0x141 and label in ("风", "音", "岚"):
            self.arrows[p].append((t, label))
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
        self.add(t, "a", p, None, label, None, basis)

    def hits(self, t, notices, owners, heroes):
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
            if label in ("生物手雷", "电磁脉冲", "麻醉镖") and amount:
                self.effects.append((t, p, q, "n", label, 3 if label != "麻醉镖" else 5))

    def finish(self, hero_at, rounds):
        confirm_hits(self.events, self.perks)
        self.healing.split(self.events, hero_at, rounds)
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
        for groups in self.clocks.values():
            for rows in groups.values():
                for row in rows:
                    row.pop()
        fx = defaultdict(list)
        for t, p, q, k, label, seconds in self.effects:
            h = hero_at(q, t)
            if not h:
                continue
            until = t + math.ceil(seconds/TICK)
            until = min([until] + [u for u in self.stops[q] if u >= t] + [b for _, b in rounds if b >= t])
            if label == "麻醉镖":
                until = next((u for u in range(t+1, until) if damage.get((u, q))), until)
            if until > t:
                fx[q].append([t, until, k, label, p, True, "按命中或施法时间估算", h])
                self.add(t, k, p, q, label, None, "按命中或施法时间估算")
        self.events.sort(key=lambda e: e[0])
        return dict(charge=charge, thresholds=thresholds, perks=self.perks, cd=self.clocks, fx=fx,
                    kit={h: [[a, True] for a, *_ in rows] for h, rows in COOLDOWNS.items()})
