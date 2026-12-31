"""Frame-indexed, match-local tactical data for verified 156318 archives."""
from __future__ import annotations

from collections import Counter, defaultdict
import gzip
import io
import json
import math
import re
import struct

from . import motion as m
from .format import require
from .objectives import extract
from .stream import decode_entry, decode_record
from .. import replay_data as library

PACK = struct.Struct("<hhhBB")


def slot_names(data, entries, patterns):
    """Bind a player slot only when exactly one match-local name fits.

    Duplicated nickname strings, metadata objects and ambiguous matches
    stay unassigned. A discriminator is used for delimiting only.
    """
    aliases = defaultdict(set)
    for item in entries:
        if item.create is None or item.kind != 1:
            continue
        text = data[item.create.p:item.create.end]
        for idx, bits in patterns.items():
            for at in (166, 174, 182):
                if not text.startswith(bits, at):
                    continue
                # Validate an exact nickname boundary, no account ID is exported.
                prefix = int(text[at-16:at][::-1], 2)
                if prefix & 31 != 16:
                    continue
                length = prefix >> 5
                if length < len(bits)//8 or length > 128 or at + length*8 > len(text):
                    continue
                if length > len(bits)//8:
                    suffix = text[at+len(bits):at+length*8]
                    suffix = bytes(int(suffix[i:i+8][::-1], 2) for i in range(0, len(suffix), 8))
                    if not re.fullmatch(rb"#[0-9]{3,10}", suffix):
                        continue
                # The short 166-bit variant has the same flag offset as 174.
                # The team byte precedes the second variable-width field.
                start = 70 if at == 182 else 62
                flag = int(text[start:start+8][::-1], 2)
                team = {0x41: "A", 0x42: "B"}.get(flag)
                if at == 166 and (team != "B" or int(text[54:62][::-1], 2) != 0x11):
                    continue
                if team:
                    aliases[item.oid].add((idx, team))
    bound = {s: next(iter(vals)) for s, vals in aliases.items() if len(vals) == 1}
    uses = Counter(idx for idx, _ in bound.values())
    return {s: pair for s, pair in bound.items() if uses[pair[0]] == 1}


def map_areas(mid):
    try:
        maps = json.loads(library._inflate((library.SAMPLE.parent / "maps/index.gz").read_bytes()))
        return next((row["areas"] for row in maps if mid in row["ids"]), [])
    except (OSError, ValueError, KeyError):
        return []


def register(areas):
    """Combine world rectangles, including disjoint control submaps."""
    if not areas:
        return None, [0, 0, 0], 16
    boxes = [a["rect"] for a in areas]
    x, z = min(b[0] for b in boxes), min(b[1] for b in boxes)
    w, h = max(b[0]+b[2] for b in boxes)-x, max(b[1]+b[3] for b in boxes)-z
    # Include the origin for local-space motion on the payload.
    x0, x1 = min(x, 0), max(x+w, 0)
    z0, z1 = min(z, 0), max(z+h, 0)
    scale = 256
    while scale * (max(x1-x0, z1-z0)/2 + 8) >= 32768:
        scale //= 2
    return [x, z, w, h], [round((x0+x1)/2), 0, round((z0+z1)/2)], scale


class Match:
    def __init__(self, record):
        from .signals import Signals
        self.record = record
        self.start, self.end = record["start"], record["end"]
        self.frames = self.end-self.start+1
        self.players = {int(k): v for k, v in record["players"].items() if int(k) > 0}
        require(self.players and 0 < self.frames*len(self.players) <= 8_000_000, "玩家表或帧范围无效")
        self.patterns = {p: "".join(m.LSB[b] for b in name.encode()) for p, name in self.players.items() if name}
        self.areas = map_areas(record["map_id"])
        self.rect, self.origin, self.scale = register(self.areas)
        self.rows = {p: bytearray(8*self.frames) for p in self.players}
        self.signals = Signals(self.players, record["events"])
        self.heroes = [""]
        self.teams, self.roster = {}, []
        self.counts = Counter()
        self.history, self.links, self.owners, self.models = {}, {}, {}, {}
        self.slots = {}
        self.footprint = Counter()
        self.has_points = set()

    def keyframe(self, tick, data, entries):
        self.counts["keys"] += 1
        self.history.clear()
        self.slots = slot_names(data, entries, self.patterns)
        self.owners = {s: p for s, (p, _) in self.slots.items()}
        self.links, self.models = {}, {}
        by_id = {e.oid: e for e in entries}
        roster = []
        for s, (p, team) in self.slots.items():
            self.teams[p] = team
            roster.append(p)
            link = m.linked(by_id[s])
            if not link or not all(oid in by_id for oid in link):
                continue
            active, base = link
            models = {}
            try:
                for oid in set(link):
                    e = by_id[oid]
                    self.history[oid, tick] = m.initial(e, tick)
                    models[oid] = m.creation(m.Reader(data, e.create.p, e.create.end))[0]
            except m.Invalid:
                continue
            if any(oid in self.owners for oid in link) or not models[base]:
                continue
            self.owners[active] = self.owners[base] = p
            self.links[p] = active, base, models[active]
            self.models[p] = models[base]
        if roster and (not self.roster or sorted(roster) != self.roster[-1][1]):
            self.roster.append([tick, sorted(roster)])

    def update(self, e, t):
        try:
            gap = e.update.delta()
            ref = self.history.get((e.oid, t-gap)) if gap else None
            if ref:
                state = m.motion(e.update, t, ref)
                if state.tick == t:
                    self.history[e.oid, t] = state
        except m.Invalid:
            self.counts["unsupported_motion"] += 1

    def point(self, p, tick, state, hero, controlled):
        x, y, z = state.xyz
        if (x == z == 0 and y in (0, -.5)) or not self.start <= tick <= self.end:
            return
        coords = [round((value-origin)*self.scale) for value, origin in zip(state.xyz, self.origin)]
        if not all(-32768 <= n <= 32767 for n in coords):
            self.counts["out_of_bounds"] += 1
            return
        if hero not in self.heroes:
            self.heroes.append(hero)
        flags = int(bool(state.mask & 0x2000)) | (2 if controlled else 0)
        PACK.pack_into(self.rows[p], (tick-self.start)*8, *coords, self.heroes.index(hero), flags)
        self.has_points.add(p)
        self.counts["positions"] += 1
        if not flags & 1:
            self.footprint[round(x*2), round(z*2)] += 1

    def frame(self, r, data, entries):
        tick, key = r["field04"], r["keyframe"]
        self.counts["records"] += 1
        if key:
            self.keyframe(tick, data, entries)
        selected = {}
        heroes = {p: m.HEROES.get(model, "未知英雄") for p, model in self.models.items()}
        notices = []
        for e in entries:
            p = self.owners.get(e.oid)
            if p is None:
                continue
            if not key:
                for msg in e.notices:
                    if msg["tag"] in ("2.9", "2.19"):
                        self.signals.reset(p, tick)
                    elif msg["tag"] in ("2.3", "2.0", "2.8"):
                        notices.append((p, msg))
                for action in e.events:
                    self.signals.action(p, self.models.get(p), action, tick)
            if p not in self.links:
                continue
            if e.oid in self.slots:
                if e.frame is not None:
                    self.signals.slot(p, heroes[p], extract(data, e)[1], key, tick)
            else:
                selected[e.oid] = e
                if e.update and not key:
                    self.update(e, tick)
        if notices:
            self.signals.hits(tick, notices, self.owners, heroes)
        for p, (active, base, model) in self.links.items():
            oid = base
            if active != base and model == 0x407:
                mech = self.history.get((active, tick))
                if mech and not mech.mask & 0x2000:
                    oid = active
            state = self.history.get((oid, tick))
            if state:
                self.point(p, tick, state, heroes[p], oid != base)
            e = selected.get(oid)
            if e and e.frame is not None:
                v = extract(data, e)[1]
                if len(v) >= 22:
                    self.signals.actor(p, heroes[p], oid, v, key, tick, self.slots, self.owners, heroes)

    def scan(self, segments):
        for raw in segments:
            for r, data in m.payloads(raw):
                try:
                    entries, _ = decode_record(data, r)
                except m.Invalid:
                    self.counts["incomplete"] += 1
                    # A known prefix is useful, but never consume an undecoded suffix.
                    try:
                        (_, entries, _), _ = m.prefix(data, r, decode_entry)
                    except m.Invalid:
                        entries = []
                self.frame(r, data, entries)
        require(self.has_points and self.footprint, "未能绑定玩家到有效坐标。")
        return self

    def hero_at(self, p, t):
        if p in self.rows and self.start <= t <= self.end:
            return self.heroes[self.rows[p][(t-self.start)*8+6]]
        return ""

    def finish(self, mode):
        rec = self.record
        s = self.signals
        slots = sorted(self.teams)
        if not self.rect:
            x, z = zip(*self.footprint)
            self.rect = [min(x)/2-10, min(z)/2-10, (max(x)-min(x))/2+20, (max(z)-min(z))/2+20]
        scene = geometry(self.rect, self.areas)
        packs = [point for point in scene["points"] if point["kind"] == "health"]
        for e in s.events:
            if e[1] != "p" or not self.hero_at(e[2], e[0]) or not packs:
                continue
            values = PACK.unpack_from(self.rows[e[2]], (e[0]-self.start)*8)
            x, y, z = [v/self.scale+u for v, u in zip(values, self.origin)]
            q = min(packs, key=lambda a: math.dist([x, y, z], [a["x"], a["y"], a["z"]]))
            dxz, dy = math.hypot(x-q["x"], z-q["z"]), abs(y-q["y"])
            if dxz < 3 and dy < 3:
                scene["pickups"].append(dict(anchor=q["id"], index=e[9], distance_xz=dxz, distance_y=dy))
        objective = {k: v for k, v in rec.items() if k not in ("events", "players", "warnings")}
        rounds = objective.setdefault("rounds", []) or [[self.start, self.end]]
        objective["rounds"] = rounds
        hud = s.finish(self.hero_at, rounds)
        size = {side: max(sum(self.teams[p] == side for p in group) for _, group in self.roster)
                for side in ("A", "B")}
        summary = dict(self.counts, version=2, players=len(self.has_points), heroes=len(self.heroes)-1,
                       hp=sum(map(len, s.hp.values())), events=len(s.events), areas=[a["key"] for a in self.areas])
        info = dict(version=2, start=self.start, end=self.end, tick_ms=16, slots=slots, origin=self.origin,
                    scale=self.scale, map=self.rect, scene=scene, mode=mode, objective=objective,
                    stats=summary, capacity=size, roster=self.roster, heroes=self.heroes, hud=hud,
                    events=s.events, hp=s.hp, participants=s.participants,
                    typical={h: c.most_common(1)[0][0] for h, c in s.max_hp.items()},
                    names={p: [self.players[p], self.teams[p]] for p in slots})
        assets = layers(self.rect, self.footprint)
        assets["positions.gz"] = gzip.compress(b"".join(self.rows[p] for p in slots), compresslevel=4, mtime=0)
        assets["tactical.gz"] = gzip.compress(library._encode(info), compresslevel=4, mtime=0)
        return assets, summary


def geometry(rect, areas):
    points, labels = [], Counter()
    for area in areas:
        for tag, x, z, y in area["points"]:
            labels[tag] += 1
            if tag in ("L", "S"):
                kind, label = "health", "大急救包" if tag == "L" else "小急救包"
            elif tag.startswith(("+", "-")):
                kind, label = ("attack", "蓝方出生区") if tag.startswith("+") else ("defend", "红方出生区")
            else:
                kind, label = "objective", area.get("sub") or "目标点"
            uid = tag if kind == "objective" and len(areas) == 1 else tag+str(labels[tag])
            points.append(dict(x=x, y=y, z=z, id=uid, label=label, kind=kind, area=area["key"]))
    return dict(rect=rect, points=points, polygon=[], pickups=[])


def layers(rect, samples):
    """Per-match path coverage and density. These layers work without a static map."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    x, z, w, h = rect
    scale = min(6, 1440/max(w, h))
    mask = Image.new("L", (max(1, round(w*scale)), max(1, round(h*scale))))
    draw = ImageDraw.Draw(mask)
    for (i, j), n in sorted(samples.items(), key=lambda pair: pair[1]):
        u, v = round((i/2-x)*scale), round((j/2-z)*scale)
        draw.ellipse((u-2, v-2, u+2, v+2), fill=min(255, 48+int(math.log2(n)*27)))
    haze = mask.filter(ImageFilter.GaussianBlur(3))
    floor = ImageOps.colorize(haze, "#0b141e", "#456480")
    heat = ImageOps.colorize(haze, "#3188ff", "#ff613e", "#ffbe41")
    heat.putalpha(haze.point(lambda x: min(210, x*2)))
    assets = {}
    for name, image in (("floor.png", floor), ("heat.png", heat)):
        buf = io.BytesIO()
        image.save(buf, format="PNG", compress_level=2)
        assets[name] = buf.getvalue()
    return assets
