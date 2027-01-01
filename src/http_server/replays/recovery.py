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


def label_heals(events, hero_at, healing_orbs, impacts=None):
    """Explain a single healer's contribution without changing the observed HP.

    Pulse intervals refer to the 16 ms recording, not the viewer's playback rate.
    A source marker proves the actor, not the exact skill. Keep ambiguous rows
    if simultaneous casts cannot be separated, and flag timing inferences.
    """
    actions, ticks = defaultdict(list), defaultdict(list)
    for t, kind, p, q, label, amount, *_ in events:
        if kind in ("a", "c", "u"):
            actions[p, kind, label].append(t)
        elif kind == "d" and amount and label in ("火箭连枷", "流星飞锤", "能量盾击"):
            actions[p, kind, "连枷命中"].append(t)
        elif kind == "h" and p and p != q:
            ticks[p, q].append(t)
    for times in (*actions.values(), *ticks.values()):
        times.sort()
    old_heroes = {"生化之触": "莫伊拉", "在线修复": "黑影", "医疗飞弹": "巴蒂斯特", "生物猫爪弹": "飞天猫"}

    def recent(times, t, span):
        i = bisect_right(times, t)
        return i > 0 and t-times[i-1] <= span

    for row in events:
        t, kind, p, q, label, amount = row[:6]
        if kind != "h" or not p or p == q or not label:
            continue
        if hero_at and label == "友方回血":
            hero = hero_at(p, t) or hero_at(p, t-1)
        elif " / " in label:
            hero = old_heroes.get(label.split(" / ")[0])
        else:
            continue
        samples = ticks[p, q]
        i = bisect_left(samples, t)
        gap = min(t-samples[i-1] if i else 999, samples[i+1]-t if i+1 < len(samples) else 999)

        def seen(skill, span, k="a"):
            return recent(actions.get((p, k, skill), ()), t, span)

        def assign(skill, reason):
            row[4] = skill
            row[6] = reason + " · 技能推断，数值为生命净变化"

        ultimate = seen("终极技能", 520, "u")
        if hero == "莫伊拉":
            orb = recent(healing_orbs.get(p, ()), t, 445)
            if not orb and not ultimate:
                assign("生化之触", "来源为莫伊拉，未处于治疗球或终极技能窗口")
            elif ultimate and not orb and 0 < amount <= 40:
                assign("聚合射线", "终极技能期间的队友回复")
            elif orb and not ultimate:
                if any(abs(amount-x) < .005 for x in (3.15, 3.5, 2.8, 3.4, 4)) or any(
                        abs(amount-unit*n) < .005 for unit in (.272, .2448, .2312, .1904) for n in range(6, 14)):
                    assign("生化之触", "回复量与同局喷雾或其持续回复吻合")
                elif any(abs(amount-x) < .005 for x in (1.04, 12.48, 11.232, 10.608, 8.736)):
                    assign("生化之球", "治疗球活动期间的独立回复脉冲")
        elif hero == "黑影":
            field = seen("赛博空间", 375)
            if not field or (gap <= 3 and 0 < amount <= 1.45):
                assign("在线修复", "短周期连续回复" if field else "未处于赛博空间窗口")
            elif any(abs(amount-x) < .004 for x in (2.16, 2.4, 2.04, 1.68)):
                assign("赛博空间", "场地技能开启期间的回复脉冲")
            elif any(abs(amount-x) < .004 for x in (3.456, 3.84, 3.264, 2.688)):
                assign("在线修复 + 赛博空间", "两种持续回复的同帧合计")
        elif hero == "巴蒂斯特":
            if impacts and any(t-lag in impacts.get((p, "维生力场"), ()) for lag in range(1, 6)):
                assign("维生力场", "装置落地后生命被抬高")
            elif seen("愈合冲击", 251, "c") and (seen("愈合冲击", 0, "c") or amount <= 5 and gap <= 14):
                assign("愈合冲击", "即时或连续回复与冲击时间吻合")
            elif (seen("生化榴弹枪·医疗飞弹", 60) and not seen("维生力场", 64)
                  and not seen("愈合冲击", 251, "c") and amount >= 8):
                assign("生化榴弹枪·医疗飞弹", "近期发射医疗飞弹，排除力场和愈合冲击")
        elif hero == "飞天猫":
            ends = actions.get((p, "c", "呼噜噜"), ())
            if any(0 <= u-t <= 270 for u in ends) and (
                    abs(amount-18) < .004 or abs(amount-20) < .004 or not seen("生物猫爪弹", 30)):
                assign("呼噜噜", "进入冷却之前的范围回复脉冲")
            elif seen("生物猫爪弹", 24) and any(
                    abs(amount-unit*n) < .005 for unit in (3.5, 3.15) for n in range(1, 9)):
                assign("生物猫爪弹", "发射时序与散射命中回复量吻合")
        elif hero == "天使" and gap <= 2 and 0 < amount <= 3:
            assign("天使之杖", "同一目标的连续治疗束")
        elif hero == "禅雅塔" and not ultimate and gap <= 13 and 0 < amount <= 8:
            assign("谐", "终极技能之外的连续治疗")
        elif hero == "安娜" and seen("生物步枪", 38) and not (
                seen("生物手雷", 65) or seen("纳米激素", 18)):
            assign("生物步枪", "枪击后短时回复，排除手雷与纳米激素")
        elif hero == "雾子" and seen("符", 95) and not seen("铃", 90):
            assign("符", "近期发射符，排除铃的持续回复")
        elif hero == "布丽吉塔" and gap <= 13:
            if seen("连枷命中", 262, "d") and 0 < amount <= 2.2:
                assign("鼓舞士气", "近战命中后连续小额回复")
            elif any(abs(amount-x) < .004 for x in (6.72, 8.16, 9.6)):
                assign("恢复包", "同一目标的恢复包周期与回复量吻合")
        elif hero == "无漾" and gap <= 13 and 0 < amount <= 16:
            assign("养神泉", "同一目标的连续泉水回复")
        elif hero == "血律":
            if seen("永生权杖", 0):
                assign("永生权杖", "同帧权杖射击与回复来源吻合")
            elif seen("焕生无人机", 300) and gap <= 13 and 0 < amount <= 5:
                assign("焕生无人机", "部署后受益者持续小额回复")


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
            # A one-tick shift of the score ramp can put large heals just
            # beyond the absolute tolerance. Only the two calibrated E8FE
            # deltas share the same scale. Never rescale a target reading.
            if not pairs and left and right and min(left)[0] == min(right)[0] == 1:
                a, b = min(left)[1], min(right)[1]
                if abs(a + b - net) <= min(.01, net * .0001):
                    x = round(net * a / (a + b), 3)
                    if 0 < x < net:
                        pairs = [((2, x, "双侧 E8FE 比例校准"),
                                  (2, round(net - x, 3), "双侧 E8FE 比例校准"))]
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
