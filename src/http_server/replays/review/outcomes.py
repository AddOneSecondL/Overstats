"""Local fight outcomes. Goals and player counts refer to the same replay ticks as the HUD."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from math import dist
from operator import itemgetter
from statistics import median

from .schema import number
from .tactical import _POS


_tick = itemgetter(0)


def _at(rows, tick):
    i = bisect_right(rows, tick, key=_tick)
    return rows[i-1] if i else None


def _other(side):
    return "B" if side == "A" else "A"


def _capture(rows, tick):
    """The stream records changes in rate. Interpolate only between known samples."""
    i = bisect_right(rows, tick, key=_tick)
    if not i:
        return 0.
    t, value = rows[i-1][:2]
    if i < len(rows) and t < tick:
        end, after = rows[i][:2]
        value += (after-value)*(tick-t)/(end-t)
    return value


def _attacker(track, i):
    # On hybrid maps the attackers leave spawn while the defence can already
    # set up at A. Infer each round independently, including after a side swap.
    obj = track.data["objective"]
    route = obj.get("track") or []
    if not route or len(route[0]) < 5:
        return None
    anchor = route[0][2:5:2]
    if not all(number(v) for v in anchor):
        return None
    start = track.rounds[i][0]
    votes = []
    for t in (start-track.frames(3), start-track.frames(1), start, start+track.frames(1)):
        if t < track.base or t > track.rounds[i][1] or (i and t <= track.rounds[i-1][1]):
            continue
        gaps = {"A": [], "B": []}
        for p, alias in track.aliases.items():
            point = track.xyz(p, t, alive=True)
            if point:
                gaps[alias[0]].append(dist(point[::2], anchor))
        if min(map(len, gaps.values())) < 2:
            continue
        a, b = median(gaps["A"]), median(gaps["B"])
        if min(a, b) <= 32 and max(a, b) >= 38 and abs(a-b) >= 18:
            votes.append("A" if a > b else "B")
    return votes[0] if len(votes) >= 2 and len(set(votes)) == 1 else None


def _living(track, t):
    """Read roster and death flags, including payload riders with relative positions."""
    alive, missing = dict(A=0, B=0), dict(A=0, B=0)
    for p, alias in track.aliases.items():
        if any(a <= t <= b for a, b in track.inactive[p]):
            continue
        side = alias[0]
        offset = (track.index[p]*track.width + t-track.base)*_POS.size
        x, y, z, hero, flags = _POS.unpack_from(track.raw, offset)
        if not hero and track.role(p, t) and track.base < t < track.base + track.width-1:
            # Match the renderer's single missing frame interpolation.
            left = _POS.unpack_from(track.raw, offset-_POS.size)
            right = _POS.unpack_from(track.raw, offset+_POS.size)
            if (left[3] and left[3] == right[3] and not ((left[4]^right[4]) & ~4)
                    and dist(left[:3], right[:3]) <= 2*track.scale):
                x, y, z, hero, flags = left
        if not hero or (track.role(p, t) == "回声" and
                        [v/track.scale+o for v, o in zip((x, y, z), track.origin)] == [0, -.5, 0]):
            missing[side] += 1
        elif not flags & 1:
            alive[side] += 1
    return alive, missing


class Objectives:
    def __init__(self, track):
        self.obj = track.data["objective"]
        self.rounds = track.rounds
        self.kind = self.obj.get("kind")
        self.attackers = []
        self.changes = []
        self.increments = []
        if self.kind == "escort":
            self.attackers = [_attacker(track, i) for i in range(len(self.rounds))]
        elif self.kind in ("control", "flash"):
            self._index_control()

    def _index_control(self):
        # A new Flashpoint resets *both* counters within the same round.
        prev = None
        for row in self.obj.get("score", []):
            t, point, a, b = row[:4]
            if not prev or prev[1] != point:
                prev = (t, point, 0, 0)
            self.increments.append((t, point, max(0, a-prev[2]), max(0, b-prev[3]), a, b))
            prev = row
        # Capture can precede the first scoring tick. At 99% there may be no
        # further score until the point is taken again. Ownership then flips.
        captures = [r[0] for r in self.obj.get("contest", []) if len(r) >= 3 and r[2]]
        ends = self.obj.get("results", [])
        for j, t in enumerate(captures):
            point = bisect_left(ends, t, key=_tick)+1
            k = bisect_left(self.increments, t, key=_tick)
            following = self.increments[k] if k < len(self.increments) else None
            if (following and following[1] == point and following[2] != following[3]
                    and (j+1 == len(captures) or following[0] < captures[j+1])):
                side = "A" if following[2] > following[3] else "B"
            elif self.changes and self.changes[-1][1] == point:
                side = _other(self.changes[-1][2])
            else:
                continue
            self.changes.append([t, point, side])

    def escort(self, i, tick):
        caps = self.obj.get("capture") or []
        rows = caps[i] if i < len(caps) else []
        pct = _capture(rows, tick) if rows else None
        if pct is not None and pct < 100:
            return pct, 0., 0.
        cart = _at(self.obj.get("track", []), tick)
        if not cart or cart[0] < self.rounds[i][0]:
            return pct, 0., 0.
        return pct, cart[1], cart[5] if len(cart) >= 6 else cart[1]

    def _escort_gain(self, i, before, end):
        side = self.attackers[i]
        a, m, best = self.escort(i, before)
        b, n, record = self.escort(i, end)
        gain = (b or 0)-(a or 0)
        delta = n-m
        new = max(0, record-best)
        goal = dict(attack=side, progress=round(gain, 2), distance=round(delta, 2), record=round(new, 2))
        milestone = ""
        if a is not None and a < 100 <= b:
            milestone = "占领 A 点"
        for key, label in (("checkpoint", "通过检查点"), ("total", "送达终点")):
            boundary = self.obj.get(key)
            if number(boundary) and best < boundary-.02 <= record:
                milestone = label
        if milestone:
            goal["milestone"] = milestone
        # Regaining lost ground and rolling back are worth half as much as
        # setting a new distance record. Don't credit both record and net twice.
        movement = (delta+min(new, max(0., delta)))/2
        edge = gain/10 + movement/8
        return goal, edge if side == "A" else -edge if side == "B" else 0, side if milestone else None

    def _control_gain(self, before, end):
        left = bisect_right(self.increments, before, key=_tick)
        right = bisect_right(self.increments, end, key=_tick)
        a = b = 0
        secured = None
        for _, _, da, db, score_a, score_b in self.increments[left:right]:
            a += da
            b += db
            if da and score_a == 100:
                secured = "A"
            if db and score_b == 100:
                secured = "B"
        goal = dict(A=a, B=b)
        edge = (a-b)/10
        change = _at(self.changes, end)
        if change and change[0] > before:
            goal["captured"] = change[2]
            edge += 2 if change[2] == "A" else -2
        if secured:
            goal.update(milestone="占领完成", winner=secured)
        return goal, edge, secured

    def outcome(self, track, i, start, end, teams):
        # Adjacent windows are inclusive. Compare with the preceding tick so
        # that a score or a checkpoint on the first frame is counted once.
        goal, edge, secured = {}, 0, None
        if self.kind == "escort":
            goal, edge, secured = self._escort_gain(i, start-1, end)
        elif self.kind in ("control", "flash"):
            goal, edge, secured = self._control_gain(start-1, end)
        alive, missing = _living(track, end)
        # Compare only the non-overlapping portions of possible live counts.
        diff = alive["A"]-alive["B"]
        live = max(0, diff-missing["B"])-max(0, -diff-missing["A"])
        kills = teams["A"]["kills"]-teams["B"]["kills"]
        margin = kills + .75*live + max(-2.5, min(2.5, edge))
        if secured:
            result = secured
        elif abs(margin) > .5:
            result = "A" if margin > 0 else "B"
        elif teams["A"]["kills"] or teams["B"]["kills"] or live or edge:
            result = "tie"
        else:
            result = "unknown"
        return dict(teams=teams, alive=alive, missing=missing, goal=goal, outcome=result)
