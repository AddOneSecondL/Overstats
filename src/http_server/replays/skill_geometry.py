"""Recorded view angles and projectile contacts in build 156318 tactical replays."""
import base64
import math
import struct

from .combat import FIRING_MODES
from .event_index import skill_catalog, volley
from .motion import HEROES

# Same player-major order as positions.gz. Missing samples have an invalid pitch.
PAIR = struct.Struct("<hh")
EMPTY = PAIR.pack(0, -32768)


class SkillGeometry:
    def __init__(self, players, start, end):
        self.start = start
        self.views = {p: bytearray(EMPTY * (end-start+1)) for p in players}
        self.pending = {}
        self.contacts = []
        self.tracks = []
        self.samples = 0

    def view(self, p, tick, state):
        if not state.mask & 0x2000 and abs(state.pitch) <= 16384:
            PAIR.pack_into(self.views[p], (tick-self.start)*4, state.yaw, state.pitch)

    def launch(self, tick, p, model, action, label=None):
        codes = action["codes"]
        if action["stamp"] != tick or not action["related"] or model not in HEROES:
            return
        if label is None:
            label = FIRING_MODES.get((model, *codes[:2])) or (volley(model, codes) or {}).get("skill")
        if not label or label == "发射动作" or len(self.pending) > 1024:
            return
        # One volley can spawn multiple projectiles. The action alone does
        # not prove a landing. Require the matching object and full reference chain.
        for oid in action["related"]:
            self.pending[oid] = (tick, p, label, action["xyz"], HEROES[model], [])

    def observe(self, tick, entries):
        # The projectile entry may precede its owner's action in the same record.
        if not self.pending:
            return
        if tick % 32 == 0:
            for oid, flight in list(self.pending.items()):
                if tick-flight[0] > 650:
                    del self.pending[oid]
        for entry in entries:
            if entry.oid not in self.pending:
                continue
            for row in entry.notices:
                if row["tag"] == "object" and row["state_tick"] == tick:
                    self.sample(entry.oid, row)
                    if entry.oid not in self.pending:
                        break

    def sample(self, oid, row):
        start, p, label, origin, hero, points = self.pending[oid]
        tick, xyz = row["state_tick"], row["xyz"]
        if not all(math.isfinite(v) and abs(v) < 10000 for v in (*origin, *xyz)):
            return
        if not points:
            if tick != start or row["mode"] != 0 or not row.get("vector") or math.dist(origin, xyz) > .05:
                del self.pending[oid]
                return
        elif row["reference"] != points[-1][0] or tick <= points[-1][0] or tick-start > 650:
            return
        if len(points) >= 32 or self.samples >= 160000:
            del self.pending[oid]
            return
        # Store only observed samples. Nonterminal direction changes and
        # disappearances are not evidence of a hit, explosion or ground contact.
        fixed = row.get("index5") == 1
        terminal = row["mode"] == 1
        kind = ("start" if not points else "attach" if fixed and row.get("object2")
                else "contact" if fixed else "end" if terminal and row.get("submode") == 0
                else "stop" if terminal else "sample")
        points.append([tick, *(round(v, 4) for v in xyz), kind])
        self.samples += 1
        if len(points) == 2:
            self.tracks.append([start, p, hero, label, oid, points])
        if tick > start and ((label == "重力喷涌" and not terminal and fixed and row.get("word4") == tick + 62)
                             or (label == "暴雪" and terminal and row.get("submode") == 0)):
            # xyz is the world contact. vector2 can be attachment-local when
            # the projectile sticks to another entity. Never substitute it.
            self.contacts.append(dict(player=p, skill=label, launch=start, tick=tick,
                                      origin=origin, xyz=xyz, attached=bool(row.get("object2"))))
        if terminal or (fixed and label == "重力喷涌"):
            del self.pending[oid]

    def export(self, slots):
        views = b"".join(self.views[p] for p in slots)
        return dict(version=1, view16=base64.b64encode(views).decode("ascii"), contacts=self.contacts,
                    projectiles=self.tracks, skills=skill_catalog())
