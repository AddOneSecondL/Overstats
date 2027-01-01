"""Read-only indexes on exported replay events. Never append to, sort or renumber the source."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from math import dist
import re
from statistics import median

from .outcomes import Objectives
from .schema import number, require
from .tactical import _POS, _aliases


def previous(rows, t):
    at = bisect_right(rows, t, key=lambda row: row[0])
    return rows[at - 1] if at else None


def linked(row):
    return row[1] == "d" and len(row) > 8 and row[8] is not None


def repeats_ult(track, e, last):
    """Some abilities mark both the cast and launch, after the same charge reset."""
    t, p = e[0], e[2]
    before = last.get(p)
    if before is not None and 0 <= t-before <= track.frames(.9) and track.role(p, before) == track.role(p, t):
        return True
    last[p] = t
    return False


def clean_label(value):
    # Dynamic source descriptions may contain names. Only use short game labels.
    if isinstance(value, str) and re.fullmatch(r"[^#\x00-\x1f\x7f]{1,60}", value):
        return value.strip()
    return ""


_RUN = re.compile(rb"([^\0])\1*")
_DROPPED_FRAME = re.compile(rb"(?=([^\0])\0\1)")


class Track:
    def __init__(self, data, raw):
        self.data = data
        self.ms = data["tick_ms"]
        self.base = data["start"]
        self.width = data["end"] - self.base + 1
        self.aliases = _aliases(data)
        self.index = {slot: i for i, slot in enumerate(self.aliases)}
        self.rounds = data["objective"]["rounds"]
        self.raw = raw
        self.hud = data.get("hud", {})
        self.origin = data.get("origin", [-80, 0, 0])
        self.scale = data.get("scale", 256)
        require(self.width > 0 and number(self.ms) and self.ms > 0 and number(self.scale) and self.scale > 0,
                "无效的战术数据")
        require(raw is not None and len(raw) == self.width * len(self.aliases) * _POS.size,
                "位置文件与槽位或帧数不符")
        # A missing position is a gap, not a hero change. A roster substitution really is a gap.
        self.roles, self.inactive = {}, {}
        roster = data.get("roster") or []
        for p, i in self.index.items():
            offset = i * self.width * 8
            roles = bytearray(raw[offset+6:offset+self.width*8:8])
            off = []
            for j, (start, active, *_) in enumerate(roster):
                if p in active:
                    continue
                end = roster[j+1][0] if j+1 < len(roster) else self.base + self.width
                a, b = max(0, start - self.base), min(self.width, end - self.base)
                if a < b:
                    roles[a:b] = b"\0" * (b-a)
                    off.append((a+self.base, b+self.base-1))
            # A single omitted position sample often coincides with a cast.
            # Keep hero identity only when both neighbours agree in the same
            # round, and never fill in a benched player or make up coordinates.
            for lo, hi in self.rounds:
                for match in _DROPPED_FRAME.finditer(roles, lo-self.base, hi-self.base+1):
                    at = match.start()+1
                    if not any(a <= at+self.base <= b for a, b in off):
                        roles[at] = roles[at-1]
            self.inactive[p] = off
            self.roles[p] = roles
        self.events = [[] for _ in self.rounds]
        seen = set()
        for index, e in enumerate(data["events"]):
            t, kind, p, q = e[:4]
            phase = next((i for i, (a, b) in enumerate(self.rounds) if a <= t <= b), None)
            if phase is None:
                continue
            if linked(e):
                # Several hits can point at the same death record, including reference zero.
                death = (phase, q, e[8])
                if death in seen:
                    continue
                seen.add(death)
            self.events[phase].append((index, e))
        for rows in self.events:
            rows.sort(key=lambda item: item[1][0])
        self.goals = Objectives(self)

    def frames(self, seconds):
        return max(1, round(seconds * 1000 / self.ms))

    def role(self, p, t):
        k = t - self.base
        if p in self.roles and 0 <= k < self.width:
            h = self.roles[p][k]
            if 0 < h < len(self.data["heroes"]):
                return clean_label(self.data["heroes"][h])
        return ""

    def periods(self, p):
        require(p in self.roles, "该玩家不在本场回放中")
        result = []
        for i, (lo, hi) in enumerate(self.rounds, 1):
            for run in _RUN.finditer(self.roles[p], lo - self.base, hi - self.base + 1):
                a, b = run.start() + self.base, run.end() + self.base - 1
                hero = self.role(p, a)
                if not hero or hero == "未知英雄":
                    continue
                if (result and result[-1]["round"] == i and result[-1]["hero"] == hero
                        and a - result[-1]["end"] <= self.frames(.4)
                        and not any(result[-1]["end"] < start < a for start, _ in self.inactive[p])):
                    result[-1]["end"] = b
                else:
                    result.append(dict(round=i, start=a, end=b, hero=hero))
        return result

    def xyz(self, p, t, *, alive=False):
        if not self.role(p, t):
            return None
        offset = (self.index[p] * self.width + t - self.base) * 8
        x, y, z, hero, flags = _POS.unpack_from(self.raw, offset)
        if not hero or (alive and flags & 1):
            return None
        point = [round(v / self.scale + o, 1) for v, o in zip((x, y, z), self.origin)]
        if point == [0, -.5, 0] and self.role(p, t) == "回声":
            return None
        # Some legacy samples near the origin may be relative to the payload.
        # The renderer can reconstruct them from the full trajectory. Do not
        # infer a remote sightline or team separation from an ambiguous point.
        if self.data["objective"]["kind"] == "escort" and point[0]**2 + point[2]**2 < 25 and abs(point[1]) < 3:
            cart = previous(self.data["objective"].get("track", []), t)
            if cart and len(cart) >= 5 and cart[1] > 0 and cart[2]**2 + cart[4]**2 > 400:
                return None
        return point

    def hp(self, p, t, start):
        row = previous(self.data.get("hp", {}).get(str(p), []), t)
        if row and row[0] >= start and number(row[1]):
            return round(row[1], 1)

    def energy(self, p, t, start):
        series = self.hud.get("charge", {}).get(str(p), [])
        i = bisect_right(series, t, key=lambda r: r[0]) - 1
        if i < 0:
            return None, None
        row = series[i]
        if (row[0] < start or row[1] != self.role(p, t) or not number(row[2])
                or len(row) < 4 or not number(row[3])):
            return None, None
        if row[2] < 100:
            return row[2], None
        while i and series[i-1][0] >= start and series[i-1][1:3] == row[1:3] and len(series[i-1]) >= 4 and number(series[i-1][3]):
            i -= 1
        return row[2], series[i][0]

    def mark(self, index, e, start):
        t, kind, p, q, label = e[:5]
        item = dict(id=f"EV{index}", tick=t, player=self.aliases.get(p), hero=self.role(p, t),
                    target=self.aliases.get(q), target_hero=self.role(q, t), label=clean_label(label))
        if kind == "u":
            pct, ready = self.energy(p, t-1, start)
            item.update(kind="ult", before=pct, ready=ready)
        else:
            item.update(kind="death")
        return item

    def objective(self, i, t):
        obj = self.data["objective"]
        start = self.rounds[i][0]
        if obj["kind"] in ("flash", "control"):
            row = previous(obj.get("score", []), t)
            if (row and row[0] >= start and len(row) >= 4 and all(number(v) for v in row[1:4])
                    and (obj["kind"] == "flash" or row[1] == i+1)):
                stage = f"闪点 {row[1]}" if obj["kind"] == "flash" else "占领要点"
                return [stage, f"A {row[2]}% / B {row[3]}%", ""]
            return None
        if obj["kind"] != "escort":
            return None
        cap, distance, _ = self.goals.escort(i, t)
        if cap is not None and cap < 100:
            return ["A 点", round(cap, 1), "%"]
        return ["运载目标", round(distance, 1), "m"]

    def _exchanges(self, rows):
        """Like the tactical heat layer, require an actual local exchange.
        Thin repeated damage per pair before examining the surrounding six seconds.
        """
        hits, seen = [], set()
        stride = self.frames(.4)
        for _, e in rows:
            t, kind, p, q, _, value = e[:6]
            if (kind != "d" or p not in self.aliases or q not in self.aliases
                    or self.aliases[p][0] == self.aliases[q][0] or not (linked(e) or number(value) and value > 0)):
                continue
            key = (t // stride, p, q)
            if key in seen and not linked(e):
                continue
            point = self.xyz(q, t)
            if point:
                seen.add(key)
                hits.append((t, p, q, point, self.xyz(p, t)))
        radius = self.frames(3)
        left = 0
        for tick, _, _, (x, y, z), _ in hits:
            while hits[left][0] < tick - radius:
                left += 1
            actors, victims = set(), set()
            for j in range(left, len(hits)):
                at, p, q, (u, h, v), origin = hits[j]
                if at > tick + radius:
                    break
                if abs(y-h) > 9 or (x-u)**2 + (z-v)**2 > 18**2:
                    continue
                victims.add(q)
                actors.add(q)
                if origin and (origin[0]-x)**2 + (origin[2]-z)**2 <= 30**2:
                    actors.add(p)
            if len(actors) >= 5 and len(victims) >= 2:
                na = sum(self.aliases[p][0] == "A" for p in actors)
                if min(na, len(actors)-na) >= 2:
                    yield tick, [x, z], len(actors)

    def place(self, center, t):
        if not center:
            return ""
        anchors = []
        for point in self.data.get("scene", {}).get("points", []):
            if not isinstance(point, dict) or not all(number(point.get(f)) for f in ("x", "z")):
                continue
            label = clean_label(point.get("id"))
            if re.fullmatch(r"[A-E]|H[0-9]+", label):
                d = dist(center, [point["x"], point["z"]])
                anchors.append((d, label + (" 血包" if label.startswith("H") else " 点")))
            elif point.get("kind") == "objective" and re.fullmatch(r"[A-E]?\d+", label):
                name = "闪点 " + label if label.isdigit() else clean_label(point.get("label"))
                if name:
                    anchors.append((dist(center, [point["x"], point["z"]]), name))
        obj = self.data["objective"]
        if obj["kind"] == "escort":
            cart = previous(obj.get("track", []), t)
            if cart and len(cart) >= 5 and cart[1] > 0:
                anchors.append((dist(center, [cart[2], cart[4]]), "运载目标"))
        if anchors:
            gap, name = min(anchors, key=lambda a: a[0] + (9 if a[1].endswith("血包") else 0))
            if gap < 32:
                return name + "附近" if gap < 3 else f"距 {name} 约 {round(gap)} m"
        return f"X {round(center[0])} · Z {round(center[1])}"

    def _waves(self, start, end, group, tags):
        # A prolonged contest may never fall silent. Split at a lull before a
        # fresh sequence of losses, keeping setup ultimates with that sequence.
        losses = [m for m in tags if m["kind"] == "death" and start <= m["tick"] <= end]
        victims = set()
        for a, b in zip(losses, losses[1:]):
            victims.add(a["target"])
            left, right = a["tick"], b["tick"]
            if right - left < self.frames(14) and not (
                    right - left >= self.frames(9) and right - start >= self.frames(34)
                    and (b["target"] in victims or len(victims) >= 4)):
                continue
            casts = [m["tick"] for m in tags if m["kind"] == "ult"
                     and left+self.frames(6) < m["tick"] <= right]
            cut = min((left + right) // 2, (casts[0]-self.frames(1)) if casts else right)
            before = [r for r in group if r[0] < cut]
            after = [r for r in group if r[0] >= cut]
            if before and after:
                yield start, cut-1, before
                start, group = cut, after
                victims.clear()
        yield start, end, group

    def _score(self, i, rows, start, end):
        """Whole-team exchange inside one inclusive, non-overlapping fight window.

        Only opposing death links count as kills. Mixed samples describe a
        single net change; the components can be estimates and may not sum to
        the observed gain. Never add both the components and the net.
        """
        teams = {k: dict(kills=0, damage=0, healing=0, selfHeal=0, unattributed=0) for k in "AB"}
        sides = {p: alias[0] for p, alias in self.aliases.items()}
        first = bisect_left(rows, start, key=lambda row: row[1][0])
        last = bisect_right(rows, end, key=lambda row: row[1][0])
        for _, e in rows[first:last]:
            _, kind, p, q, _, value = e[:6]
            side, target = sides.get(p), sides.get(q)
            amount = value if number(value) and value > 0 else 0
            if target not in teams:
                continue
            if kind == "d":
                if side in teams and side != target:
                    # Duplicate death records have already been removed by Track.
                    teams[side]["kills"] += int(linked(e))
                    teams[side]["damage"] += amount
                continue
            if kind not in ("h", "m") or not amount:
                continue
            totals = teams[target]
            state = e[11] if len(e) > 11 else None
            if kind == "h" and side == target and (
                    not state or state.startswith(("友方净增", "自身净增"))):
                totals["selfHeal" if p == q else "healing"] += amount
                continue
            parts = e[10] if kind == "m" and len(e) > 10 else None
            if parts and state != "急救包窗口" and all(sides.get(r[0]) == target for r in parts):
                if all(r[0] != q for r in parts):
                    totals["healing"] += amount
                    continue
                if all(number(r[1]) and r[1] >= 0 for r in parts):
                    total = sum(r[1] for r in parts)
                    if total > 0:
                        own = amount * sum(r[1] for r in parts if r[0] == q) / total
                        totals["selfHeal"] += own
                        totals["healing"] += amount - own
                        continue
            totals["unattributed"] += amount
        for counts in teams.values():
            for key in counts:
                counts[key] = round(counts[key], 3)
        return self.goals.outcome(self, i, start, end, teams)

    def battles(self):
        fights = []
        for i, (lo, hi) in enumerate(self.rounds):
            rows = self.events[i]
            last = {}
            tags = [self.mark(k, e, lo) for k, e in rows
                    if linked(e) or (e[1] == "u" and not repeats_ult(self, e, last))]
            groups = []
            for t, point, n in self._exchanges(rows):
                if not groups or t - groups[-1][-1][0] > self.frames(7):
                    groups.append([])
                groups[-1].append((t, point, n))
            pad = self.frames(3)
            spans = [wave for group in groups for wave in
                     self._waves(max(lo, group[0][0]-pad), min(hi, group[-1][0]+pad), group, tags)]
            # A lone death or an isolated ultimate is still reviewable, but
            # must never become a team's "first pick" by itself.
            loose = []
            for mark in tags:
                t = mark["tick"]
                if any(a <= t <= b for a, b, _ in spans):
                    continue
                if not loose or t - loose[-1][1] > self.frames(5) or any(loose[-1][1] < a < t for a, _, _ in spans):
                    loose.append([t, t, []])
                loose[-1][1] = t
            for start, end, group in sorted([*spans, *loose], key=lambda row: row[0]):
                marks = [m for m in tags if start <= m["tick"] <= end]
                losses = [m for m in marks if m["kind"] == "death" and m["target"]]
                first = [m["id"] for m in losses if m["tick"] == losses[0]["tick"]] if group else []
                tick = losses[0]["tick"] if losses else marks[0]["tick"] if marks else max(group, key=lambda r: r[2])[0]
                if group:
                    vicinity = [row for row in group if abs(row[0]-tick) <= self.frames(4)] or group
                    mid = [median(row[1][k] for row in vicinity) for k in (0, 1)]
                    anchor, point, _ = min(vicinity, key=lambda row: dist(row[1], mid))
                else:
                    alias = marks[0]["target"] or marks[0]["player"]
                    xyz = self.xyz(int(alias[1:]), tick) if alias else None
                    anchor, point = tick, xyz[::2] if xyz else None
                ready = [alias for p, alias in self.aliases.items()
                         if self.energy(p, start, lo)[0] == 100 and self.xyz(p, start, alive=True)]
                fights.append(dict(round=i+1, start=start, end=end, tick=tick, kind="fight" if group else "isolated",
                                   point=point, place=self.place(point, anchor), first=first, marks=marks, ready=ready,
                                   objective=[self.objective(i, start), self.objective(i, end)]))
                if group:
                    fights[-1]["score"] = self._score(i, rows, start, end)
        return fights


def fight_notes(battles):
    """Small anonymous context for the existing round/ultimate tasks. No new event IDs."""
    return [[b["round"], b["start"], b["end"], b["place"], b["first"], b["ready"],
             [[m["id"], m["ready"]] for m in b["marks"] if m["kind"] == "ult"],
             b["objective"]] for b in battles if b["kind"] == "fight" and b["marks"]]

