"""Build 156318 combat entities and validated shield intervals.

A type-1 block defines a model. A type-2 block is a patch, not another
definition. A type-3 block ends the object's lifetime. A keyframe can
repeat a still-live entity; it does not constitute a second deployment.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import math
import struct

from . import motion as m
from .event_index import DEVICE_HERO, indirect_label

# EntityDef (.003) -> localized skill, owner hero, grouping. Group membership
# is not proof of damage, a specific perk or a player elimination.
MODELS = {
    0xAE: ("剧毒诡雷", "黑百合", "trap"),
    0x11A: ("屏障力场", "莱因哈特", "barrier"),
    0x1C3: ("屏障发射器", "温斯顿", "barrier"),
    0x3DA: ("投射屏障", "查莉娅", "barrier"),
    0x932: ("冰墙", "美", "wall"),
    0x103A: ("捕兽夹", "狂鼠", "trap"),
    0x13F4: ("粒子屏障", "查莉娅", "barrier"),
    0x14A1: ("防护屏障", "奥丽莎", "barrier"),
    0x2284: ("屏障护盾", "布丽吉塔", "barrier"),
    0x2533: ("延时雷管", "艾什", "projectile"),
    0x25C3: ("召唤鲍勃", "艾什", "summon"),
    0x2658: ("哨戒炮", "秩序之光", "turret"),
    0x26F2: ("传送面板", "秩序之光", "device"),
    0x272D: ("传送面板", "秩序之光", "device"),
    0x28B7: ("部署炮台", "托比昂", "turret"),
    0x29A9: ("维生力场", "巴蒂斯特", "device"),
    0x2D25: ("实验屏障", "西格玛", "barrier"),
    0x343F: ("虚空屏障（智械形态）", "拉玛刹", "barrier"),
    0x478F: ("笼中斗", "毛加", "barrier"),
    0x5920: ("尖刺墙", "骇灾", "wall"),
    0x677F: ("全景牢笼", "金驭", "cage"),
    0x679F: ("屏障阵列", "金驭", "barrier"),
    0x6B64: ("开路先锋", "西拉", "summon"),
    0x7196: ("锚点无人机", "西拉", "device"),
    0x7349: ("挡雨伞", "哈德逊", "barrier"),
    0x769C: ("救赎恩典", "血律", "summon"),
}
ZARYA = (0x13F4, 0x3DA)
# A participant report names the logical device. Its feedback refers to a
# separate physical actor. The link is in the creation block, not oid+1.
DEVICE_LINKS = {0x25CB: (148, 0x25C3), 0x256: (96, 0x2658), 0x12B: (96, 0x28B7)}
_TIMER = {int(k): format(k, "016b")[::-1] for k in (0x8030, 0x8032, 0x8028, 0x8B20)}


@dataclass(slots=True)
class Entity:
    oid: int
    model: int
    start: int
    owner: int | None
    attached: int | None
    recipient: int | None
    snapshot: bool
    end: int | None = None
    amount: float = 0
    count: int = 0
    last: int | None = None
    cooldown: tuple | None = None

    @property
    def skill(self):
        return MODELS[self.model][0]

    def compact(self):
        return [self.start, self.end, self.owner, self.recipient, self.model, self.oid,
                self.skill, MODELS[self.model][2], round(self.amount, 3), self.count,
                self.last, self.attached, self.snapshot]


def short_initial(e, tick, *, pad=False):
    """Coarse creation record without alternate stamp or axis predictors."""
    b = m.Reader(e.create.data, e.create.p, e.create.end)
    model, flags = m.creation(b)
    if model not in ((0x26F2, 0x272D) if pad else m.HEROES) or not flags & 2 or not b.g():
        raise m.Invalid("unsupported creation model")
    mask = sum((b.g(8) << (i*8)) if b.g() else 0 for i in range(4))
    if mask != 0x01000000 or not b.g() or b.delta() != m.MASK-tick:
        raise m.Invalid("unexpected short motion header")
    pitch, yaw = b.signed(), b.signed()
    b.signed()
    b.signed()
    xyz = tuple(b.signed((7 if i == 1 and not pad else 8, 10, 24))/256 for i in range(3))
    if (pad and pitch) or any(abs(v) > 1024 for v in xyz):
        raise m.Invalid("short motion out of bounds")
    return m.State(mask, xyz, tick, tick, yaw, pitch)


def pad_position(e, tick):
    """Some spawn ships use a pad in local space and an exit in map space."""
    try:
        return m.initial(e, tick).xyz
    except m.Invalid:
        return short_initial(e, tick, pad=True).xyz


class Entities:
    def __init__(self):
        self.models = {}
        self.live = {}
        self.records = []
        self.impacts = []
        self.device_attacks = []
        self.actor_ids = {}
        self.actor_hints = {}
        self.duplicates = {}
        self.aliases = {}
        self.pads = {}
        self.early_points = {}
        self._early_active = set()
        self.launchers = {}
        self.timers = defaultdict(list)
        self.retired = {}

    def observe(self, tick, key, entries, slots, owners):
        # An entity may be referenced before its own entry in this frame.
        self.actor_ids.update(owners)
        self.retired.clear()
        if key:
            self._early_active.clear()
        for e in entries:
            if e.kind == 3:
                self._early_active.discard(e.oid)
                if e.oid in self.duplicates:
                    self.duplicates[e.oid]["end"] = tick
                item = self.live.pop(e.oid, None)
                if item:
                    item.end = tick
                    self.retired[e.oid] = item
                self.models.pop(e.oid, None)
                self.launchers.pop(e.oid, None)
            elif e.kind == 1 and e.create:
                self._create(e, tick, key, slots, owners)
                if not key and e.oid not in owners and self.models.get(e.oid) in m.HEROES:
                    try:
                        state = short_initial(e, tick)
                    except m.Invalid:
                        continue
                    self.early_points[e.oid] = {tick: state}
                    self._early_active.add(e.oid)
            elif e.oid in self._early_active and e.update:
                # Between a swap and its first keyframe an actor has no
                # player slot yet. Never consume the main decoder's reader.
                b = m.Reader(e.update.data, e.update.p, e.update.end)
                points = self.early_points[e.oid]
                try:
                    gap = b.delta()
                    prev = points.get(tick-gap) if gap else None
                    if prev:
                        state = m.motion(b, tick, prev)
                        if state.tick == tick and all(abs(v) <= 1024 for v in state.xyz):
                            points[tick] = state
                except m.Invalid:
                    continue
        for e in entries:
            p = owners.get(e.oid)
            if p is not None and not key:
                for row in e.events:
                    for oid in row.get("related", ()):
                        self.launchers[oid] = p
                        item = self.live.get(oid)
                        if item and item.model in (0x2533, 0x769C, 0x6B64) and item.start == tick:
                            item.owner = p

    def _create(self, e, t, key, slots, owners):
        b = e.create
        try:
            model, _ = m.creation(m.Reader(b.data, b.p, b.end))
        except m.Invalid:
            return
        if model is None:
            return
        self.models[e.oid] = model
        if model in DEVICE_LINKS:
            distance, expected = DEVICE_LINKS[model]
            if b.end-b.p >= distance:
                actor = m.Reader(b.data, b.end-distance, b.end).g(32)
                if actor >> 28 == 8:
                    self.aliases[e.oid] = (actor, expected)
            return
        if model not in MODELS:
            return
        if model in (0x26F2, 0x272D) and e.oid not in self.pads:
            try:
                self.pads[e.oid] = pad_position(e, t)
            except m.Invalid:
                pass
        prev = self.live.get(e.oid)
        if prev and prev.model == model and (key or t == prev.start):
            return
        owner = self.launchers.get(e.oid)
        if model != 0x2533 and b.end - b.p >= 32:
            slot = m.Reader(b.data, b.end - 32, b.end).g(32)
            if slot in slots:
                owner = owners.get(slot)
        attached = recipient = None
        if (model in ZARYA or model == 0x677F) and b.end - b.p >= 505:
            attached = m.Reader(b.data, b.end - 505, b.end).g(32)
            if attached >> 28 != 8:
                attached = None
            recipient = owner if model == 0x13F4 else owners.get(attached)
        item = Entity(e.oid, model, t, owner, attached, recipient, bool(key))
        self.live[e.oid] = item
        self.records.append(item)

    def feedback(self, t, p, row):
        """Only the attacking player's feedback, never spectator copies."""
        item = self.live.get(row["actor"]) or self.retired.get(row["actor"])
        value = row["value"]
        if p is None or not item or not math.isfinite(value) or value < 0:
            return
        item.amount += value
        item.count += 1
        item.last = t
        if value > 0:
            # Keep the actual lifetime, not just an id that can be reused.
            # Do not spread lifetime totals across the time the object existed.
            self.impacts.append((t, p, item, value))

    def object_hits(self, teams):
        """Positive enemy hits on identified objects, separate from player HP.

        The shield belongs to the caster, even if attached to someone else.
        The label describes what was hit, not the attacker's weapon.
        """
        rows = []
        for t, p, item, value in self.impacts:
            owner = item.owner
            if p not in teams or owner not in teams or teams[p] == teams[owner]:
                continue
            label, hero, group = MODELS[item.model]
            if group in ("barrier", "cage"):
                category = "barrier"
            elif group in ("device", "wall", "turret", "trap", "summon"):
                category = "deployable"
            else:
                continue  # projectile contacts aren't deployed structures
            rows.append([t, p, owner, category, label, value, hero])
        return rows

    def device_attack(self, tick, victim, msg):
        """A turret hitting a player is body damage, never object damage."""
        item = self.live.get(msg["actor"]) or self.retired.get(msg["actor"])
        if not item or item.skill not in DEVICE_HERO or indirect_label(msg["resources"]) != item.skill:
            return
        amount = (msg["fields_a"] >> 15) / 256
        if amount and item.owner is not None:
            self.device_attacks.append((tick, item.owner, victim, item.skill, amount))

    def add_damage(self, hud, teams, events):
        hud["object_hits"] = self.object_hits(teams)
        # The original export can already have all of Bob's attacks, and
        # current recordings can include the fatal shot. Match one for one.
        seen = Counter((t, p, q, label, round(value * 256))
                       for t, kind, p, q, label, value, *_ in events
                       if kind == "d" and label in DEVICE_HERO and value)
        extra = []
        for tick, p, q, label, value in self.device_attacks:
            if p not in teams or q not in teams or teams[p] == teams[q]:
                continue
            key = (tick, p, q, label, round(value * 256))
            if seen[key]:
                seen[key] -= 1
            else:
                extra.append([tick, p, q, label, value, DEVICE_HERO[label]])
        hud["device_hits"] = extra

    def cooldowns(self, t, p, bits):
        # Six-player teams expose two per-barrier timers near *removal*.
        # Other rulesets use a shared charge clock. Do not invent its value.
        for tag, pat in _TIMER.items():
            i = bits.find(pat)
            limit = 10 if tag == 0x8B20 else 8
            while i >= 0 and i + 48 <= len(bits):
                raw = int(bits[i+16:i+48][::-1], 2)
                x = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
                if limit-.31 < x <= limit+.00001 and abs(x-round(x, 3)) < .000005:
                    self.timers[p, limit].append((t, round(x, 3)))
                    break
                i = bits.find(pat, i+1)

    def finish(self, teams):
        shields = []
        for a in self.records:
            if a.recipient is None and a.attached is not None:
                a.recipient = self.actor_ids.get(a.attached)
            if a.model not in ZARYA:
                continue
            if a.snapshot or not a.end or a.owner is None or a.recipient is None:
                continue
            if teams.get(a.owner) != teams.get(a.recipient):
                continue
            # A shield can vanish between a hit and the cooldown update.
            # Preserve the actual removal separately, even when the UI uses
            # the cooldown tick as its end for compatibility.
            limit = 10 if a.model == 0x13F4 else 8
            matches = {(t, x) for t, x in self.timers[a.owner, limit]
                       if -1 <= t-a.end <= 3 and t > a.start}
            if len(matches) == 1:
                a.cooldown = matches.pop()
            end, seconds = a.cooldown or (a.end, None)
            if 0 < end-a.start <= 315 and (a.last is None or a.last <= end):
                shields.append([a.start, a.owner, a.recipient, end-a.start,
                                round(a.amount, 3), a.oid & 0x7fffffff, seconds])
        return shields

