"""156318 status evidence. An observed run and a timed estimate are different.

An interval is [first_tick, end_tick). A buff is not a second heal, and
a debuff is not an additional damage sample. No player numbers or round
boundaries are hardcoded here.
"""
from __future__ import annotations

from collections import defaultdict
import math

from .recovery import _TANKS

NANO_KEY = "1111110100011001100100000000111111101000110011010000000"
STEALTH = f"{0x8130:016b}"[::-1] + f"{0x40d00000:032b}"[::-1]
INFRA = f"{0x86b8:016b}"[::-1] + f"{0x41700000:032b}"[::-1]
CRYO = f"{0x868c:016b}"[::-1] + f"{0x40800000:032b}"[::-1]
RUNS = {
    "延时雷管": ("3177", "雷管 · 燃烧"),
    "剧毒诡雷": ("22E", "诡雷 · 中毒"),
    "局部麻醉": (None, "局部麻醉 · 持续伤害"),
    "赛博空间": ("9A5", "赛博空间"),
    "重力喷涌": ("25A", "重力喷涌"),
    "干扰弹": ("7B9", "干扰弹"),
    "爆能水晶": ("9A2", "爆能水晶"),
}


class Statuses:
    def __init__(self):
        self.timed = []
        self.pulses = defaultdict(list)
        self.runs = defaultdict(set)
        self.nanos = []
        self.actors = {}
        self.keys = defaultdict(list)
        self.targets = {}
        self.cryo = defaultdict(set)

    def observe(self, p, hero, oid, v, key, t, actions, casts):
        self.actors[oid] = p
        if key:
            if NANO_KEY in v:
                self.keys[p].append(t)
            return
        if hero == "美" and CRYO in v:
            self.cryo[p].add(t)
        if hero == "黑百合" and t in casts[p] and INFRA in v:
            self.timed.append((t, p, p, "b", "红外侦测", 15, "开大与本人 15 秒计时同帧"))
        if hero == "黑影" and (p, "位移传动", t-90) in actions and STEALTH in v:
            self.timed.append((t, p, p, "b", "位移传动 · 潜行", 6.5, "传送后出现 6.5 秒计时，可提前解除"))
        if hero == "安娜" and t-8 in casts[p] and (p, "纳米激素", t) in actions:
            self.nanos.append((t, p, v))

    def contact(self, t, p, q, label, tags):
        extra = {"生物手雷": ("生物手雷 · 禁疗", 3), "麻醉镖": ("麻醉镖 · 沉睡", 5),
                 "电磁脉冲": ("电磁脉冲 · 侵入", 3)}
        if label in extra:
            title, duration = extra[label]
            self.timed.append((t, p, q, "n", title, duration, "伤害命中，免疫和净化可能缩短效果"))
        if label in RUNS:
            tag, title = RUNS[label]
            if tag is None or tags.partition(",")[0] == tag:
                self.runs[p, q, "n", title].add(t)

    def finish(self, sig, hero_at, rounds, position_at, teams):
        stops = {p: set(times) for p, times in sig.stops.items()}
        boundaries = {b for _, b in rounds}
        out = defaultdict(list)
        hurt, breaks, cleanses = defaultdict(set), defaultdict(set), defaultdict(set)
        nanos = {}
        for t, p, frame in self.nanos:
            # A copy or swap can receive the buff before the new actor
            # appears in its first slot keyframe. Never infer by proximity.
            targets = {q for oid, q in self.actors.items()
                       if q != p and f"{oid:032b}"[::-1] in frame}
            if len(targets) != 1:
                continue
            q = targets.pop()
            if not teams or p not in teams or teams.get(p) != teams.get(q):
                continue
            count = sum(0 <= u-t < 500 for u in self.keys[q])
            cause = f"施法后第 8 帧发射，唯一友方实体，{count} 个后续目标快照吻合"
            self.targets[p, t-8] = q
            nanos[t, p] = q
            self.timed.append((t, p, q, "b", "纳米激素", 8, cause))
            if any(start <= t and skill == "加速血清" and
                   not any(start <= b < t for b in boundaries)
                   for start, _, _, skill, *_ in sig.perks.get(p, ())):
                for target in (p, q):
                    self.timed.append((t, p, target, "b", "加速血清", 8, "本回合已选威能，纳米激素关联"))

        for e in sig.events:
            t, k, p, q, label, value = e[:6]
            if k == "d" and value and value > 0:
                hurt[q].add(t)
                if label == "局部麻醉":
                    # Perk confirmation may have happened after contact().
                    self.runs[p, q, "n", "局部麻醉 · 持续伤害"].add(t)
                if label == "自动手枪":
                    breaks[p].add(t)
            if k != "h" or not p or not q or not value or value <= 0:
                continue
            if nanos.get((t, p)) == q:
                e[4], e[6] = "纳米激素", e[6] + " · 纳米目标同帧净增，按时序推定"
                continue
            if label in ("在线修复", "愈合冲击", "生化之球") and p != q:
                self.runs[p, q, "b", label+" · 回血"].add(t)
            if not position_at or not teams or p not in teams or teams.get(p) != teams.get(q):
                continue
            # A bounced grenade's first change of velocity is a contact too.
            # Exclude snapshots, launches and coincidental heals far from it.
            pulses = self.pulses.get((t, p))
            if not pulses:
                continue
            pos = position_at(q, t-2) or position_at(q, t)
            if not pos:
                continue
            options = [(n, math.dist(pos, xyz), fired) for n, xyz, fired in pulses
                       if math.dist(pos, xyz) <= (5.5 if n == "铃" else 5.0)]
            if len(options) != 1:
                continue
            skill, distance, fired = options[0]
            info = f"T {fired} 发射，T {t-2} 弹体变更，目标距离 {distance:.2f} 米，2 帧后同源回血"
            if skill == "铃":
                cleanses[q].add(t)
                self.timed.append((t, p, q, "b", "铃 · 保护", .5, info))
            elif skill == "生物手雷":
                self.timed.append((t, p, q, "b", "生物手雷 · 增疗", 3, info))
            e[4], e[6] = skill, e[6] + " · " + info + "，按时序推定"

        def add(t, p, q, k, label, end, estimate, cause):
            hero = hero_at(q, t)
            if not p or not q:
                return
            stop = min((u for u in stops.get(q, set()) | boundaries if t <= u < end), default=end)
            if stop > t:
                out[q].append([t, stop, k, label, p, estimate, cause, hero])

        for p, starts in self.cryo.items():
            # The active timer can end early. Only join an unambiguous
            # start to the same life's first full cooldown, never a snapshot.
            heals = sorted((e for e in sig.events if e[1] == "h" and e[2] == e[3] == p and
                            e[4] == "自身恢复" and e[5]), key=lambda e: e[0])
            for clock in sig.clocks.get(p, {}).get("急冻", ()):
                end = clock[0]
                candidates = [t for t in starts if 0 < end-t <= 250]
                if clock[1] != "美" or len(candidates) != 1:
                    continue
                t, = candidates
                if (any(t <= u <= end for u in stops.get(p, set()) | boundaries)
                        or hero_at(p, t) != "美" or hero_at(p, end) != "美"):
                    continue
                clock[2] = t
                add(t, p, p, "b", "急冻", end, False, "急冻的 4 秒状态与 12 秒冷却首帧配对")
                # Last increment can be published at the cooldown boundary.
                # Do not reassign other healing or count a new heal.
                prev, run = t-1, []
                for e in heals:
                    if not t <= e[0] <= end:
                        continue
                    dt = e[0]-prev
                    if not (0 < dt <= 12 and abs(e[5]-dt*1.02564) < .003):
                        break
                    run.append(e)
                    prev = e[0]
                if len(run) >= 3:
                    for e in run:
                        e[4], e[6] = "急冻", e[6] + " · 急冻计时与同源连续净增吻合，归属推定"

        for t, p, q, k, label, duration, cause in self.timed:
            if label == "麻醉镖 · 沉睡" and hero_at(q, t) in _TANKS:
                duration = 3.5
            end = t + math.ceil(duration / .016)
            if k == "n":
                end = min((u for u in cleanses[q] if t < u < end), default=end)
            if label == "麻醉镖 · 沉睡":
                end = min((u for u in hurt[q] if t < u < end), default=end)
            if label == "位移传动 · 潜行":
                end = min((u for u in breaks[p] if t < u < end), default=end)
            add(t, p, q, k, label, end, True, cause)

        for (p, q, k, label), ticks in self.runs.items():
            run = []
            splits = stops.get(q, set()) | boundaries
            for t in [*sorted(ticks), None]:
                if run and (t is None or t-run[-1] > 20 or any(run[-1] < u <= t for u in splits)):
                    if len(run) >= 2:
                        evidence = f"{len(run)} 次连续{'回血' if k == 'b' else '受击'}，仅覆盖首末样本"
                        add(run[0], p, q, k, label, run[-1]+1, False, evidence)
                    run = []
                if t is not None:
                    run.append(t)
        for q, rows in out.items():
            last = {}
            rows.sort()
            for row in rows:
                key = tuple(row[2:5])
                if key in last:
                    last[key][1] = min(last[key][1], row[0])
                last[key] = row
            out[q] = [row for row in rows if row[0] < row[1]]
            for t, end, k, label, p, estimate, cause, _ in out[q]:
                suffix = "，时长估算" if estimate else "，不代表完整持续时间"
                if label == "急冻":
                    suffix = "，按计时切换记录起止"
                sig.add(t, k, p, q, label, None, cause+suffix)
        return out


def revivals(match):
    """Separate local resurrection from normal spawn and mere voice playback."""
    sig = match.signals
    cues, result = sig.revival_cues, []
    history = defaultdict(list)
    for (tick, player), (index, _) in sig.deaths.items():
        history[player].append((tick, index))

    def prior(p, t):
        # A one-tick change of the existing actor, preceded by a death.
        if match.start >= t or t > match.end or not match.hero_at(p, t-1) or not match.hero_at(p, t):
            return None
        raw = match.rows[p]
        pos = (t-match.start)*8+7
        if not raw[pos-8] & 1 or raw[pos] & 1:
            return None
        last, ix = max(((u, n) for u, n in history[p] if u < t), default=(None, None))
        if last is None or any(last < u <= t for u in sig.stops.get(p, ())):
            return None
        if any(last <= b < t for _, b in match.record.get("rounds", ())):
            return None
        return ix

    for marker, p in sorted(cues.get(0x9A, ())):
        t = marker-22
        if match.hero_at(p, t) != "天使" or (marker+7, p) not in cues.get(0x486, ()):
            continue
        targets = [(q, u, ix) for u, q in cues.get(0x5A, ())
                   if 120 <= u-marker <= 180 and q != p and p in match.teams
                   and match.teams[p] == match.teams.get(q) and (ix := prior(q, t))]
        if len(targets) == 1:
            q, response, ix = targets[0]
            result.append([t, p, q, ix, marker, response, "复活"])
    for (p, t), mode in sig.anran_casts.items():
        if mode == "朱魂返" and match.hero_at(p, t) == "安燃" and (ix := prior(p, t)):
            result.append([t, p, p, ix, None, None, mode])
    counts = defaultdict(int)
    for row in result:
        counts[row[3]] += 1
    return [row for row in sorted(result) if counts[row[3]] == 1]


