"""Cross-check overlapping healing against the recording's own single-source samples.

No ability potency table is used. Counters may saturate or include a second
target. Never change the observed net HP increase or split it equally by default.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from statistics import median

# Only applies to this build. Validate the factor on clean samples in each round.
_TANKS = frozenset("D.Va 查莉娅 破坏球 末日铁拳 温斯顿 西格玛 金驭 莱因哈特 奥丽莎 骇灾 "
                   "毛加 路霸 渣客女王 拉玛刹".split())
_EPS = .003


def _ramp(t, start):
    return 1 + min(1., max(0., (t - start - 11125.25) / 15000))


class Recovery:
    def __init__(self):
        self.last = {}
        self.gains = {}
        self.target = {}
        self.dealt = set()

    def counter(self, t, p, key, value):
        old = self.last.get((p, key))
        self.last[p, key] = t, value
        if old and t > old[0] and 0 < value - old[1] <= 600:
            self.gains[t, p, key] = value - old[1]
        elif old and t == old[0]:
            self.gains.pop((t, p, key), None)

    def split(self, events, hero_at, rounds):
        windows = [e for e in events if e[1] == "m" and len(e[10]) == 2]
        if not windows:
            return
        starts = [a for a, _ in rounds] or [0]
        adjacent, at, gains = defaultdict(list), defaultdict(list), self.gains
        ratios = defaultdict(list)
        for e in events:
            t, kind, p, q = e[:4]
            if kind == "m":
                for side in e[10]:
                    at[t, side[0]].append(e)
            elif kind == "h" and p and e[5] > 0:
                at[t, p].append(e)
                adjacent[p, q].append(e)
        for values in adjacent.values():
            values.sort(key=lambda e: e[0])

        def role(q, t):
            return (hero_at(q, t) or hero_at(q, t-1)) in _TANKS

        def group(q, t):
            return starts[max(0, bisect_right(starts, t)-1)], role(q, t)

        # Estimate the two role-specific conversion factors. An E8FE gain can
        # contain offensive output as well, so do not calibrate on those ticks.
        for (t, p), rows in at.items():
            x = gains.get((t, p, "E8FE"))
            if not x or (t, p) in self.dealt or len(rows) != 1:
                continue
            e = rows[0]
            if e[1] != "h" or e[3] == p or e[5] < .5:
                continue
            key = group(e[3], t)
            ratios[key].append(x / e[5] / _ramp(t, key[0]))
        factors = {}
        for key, values in ratios.items():
            factor = round(median(values), 3)
            if (.35 < factor < 2 and len(values) >= 10
                    and sum(abs(x-factor) < .002 for x in values) >= .7*len(values)):
                factors[key] = factor

        def scale(q, t):
            key = group(q, t)
            return factors.get(key, 0) * _ramp(t, key[0])

        def observations(e, side):
            t, q, net = e[0], e[3], e[5]
            p, _, hero = side[:3]
            others = [r for r in at[t, p] if r is not e]
            readings = []

            def accept(value, method, rank):
                if value is not None and .0005 < value < net-.0005:
                    readings.append((rank, round(value, 3), method))

            # Two target-side fields are specific to these heroes. Ignore
            # ambiguous markers and never borrow a reading from a later tick.
            code = {"雾子": "5D1D", "巴蒂斯特": "4FF2"}.get(hero)
            if code and sum(x[2] == hero for x in e[10]) == 1:
                accept(self.target.get((t, q, code)), "目标读数 " + code, 0)
            score = None
            if all(r[1] == "h" for r in others):
                if hero == "安娜" and (t, p, "E24") in gains:
                    accept(gains[t, p, "E24"] - sum(r[5] for r in others), "治疗计数 E24", 0)
                if p != q and (t, p) not in self.dealt:
                    gain = gains.get((t, p, "E8FE"))
                    k = scale(q, t)
                    if gain and k and all(scale(r[3], t) and r[3] != p for r in others):
                        used = sum(r[5] * scale(r[3], t) for r in others)
                        accept((gain-used)/k, "同局校准 E8FE", 1)
                if (t, p) not in self.dealt:
                    score = gains.get((t, p, "B7F1"))
                    if score:
                        # The base rate changes during the match. An uncalibrated
                        # reading is useful only with an independent second side.
                        accept(score/.3 - sum(r[5] for r in others), "计分变化 B7F1", 5)

            # A local repeating tick is an estimate. Keep its source frame
            # so the viewer can explain it even when the counters have capped.
            history = adjacent[p, q]
            i = bisect_left(history, t, key=lambda r: r[0])
            near = [r for r in history[max(0, i-8):i+8] if 0 < abs(r[0]-t) <= 36
                    and (hero_at(p, r[0]) or hero_at(p, r[0]-1)) == hero]
            counts = Counter(r[5] for r in near)
            if score and not others:
                samples = [(r[0], gains[r[0], p, "B7F1"] / r[5]) for r in near
                           if (r[0], p, "B7F1") in gains and len(at[r[0], p]) == 1
                           and (r[0], p) not in self.dealt and r[5] >= .5]
                for (u, x), (v, y) in zip(samples, samples[1:]):
                    if u < t < v and .2 < x < 1.5 and abs(x-y) < .003:
                        k = x + (y-x) * (t-u) / (v-u)
                        accept(score/k, f"相邻计分校准 T {u}–{v}", 2)
            for x, count in counts.most_common(3):
                u = min((r[0] for r in near if r[5] == x), key=lambda v: abs(v-t))
                accept(x, "相邻回复 T " + str(u), 2 if count >= 2 else 4)
            return readings

        for e in windows:
            if any(r[1] is not None for r in e[10]) or e[5] <= 0:
                continue
            left, right = (observations(e, side) for side in e[10])
            net = e[5]
            pairs = [(a, b) for a in left for b in right if abs(a[1]+b[1]-net) <= _EPS]
            if pairs:
                a, b = min(pairs, key=lambda ab: (max(ab[0][0], ab[1][0]), ab[0][0]+ab[1][0]))
                grade = "双方与净增吻合" if max(a[0], b[0]) <= 1 else "分量估算"
                if any(abs(a[1]-x[1]) > _EPS for x, y in pairs if max(x[0], y[0]) <= 1):
                    continue
                chosen = [a, b]
            elif left or right:
                # Differencing is informative only when at least one side
                # has a sample. Don't resolve contradictory direct readings.
                if left and right and min(left)[0] <= 1 and min(right)[0] <= 1:
                    continue
                best, index = min(((r, i) for i, rows in enumerate((left, right)) for r in rows),
                                  key=lambda item: item[0][0])
                if best[0] == 5:
                    continue
                chosen = [best, best]
                chosen[1-index] = (4, round(net-best[1], 3), "净增差额")
                grade = "单侧与差额" if best[0] <= 1 else "分量估算"
            else:
                continue
            for side, (_, value, source) in zip(e[10], chosen):
                side[1], side[4], side[5] = value, source, grade
