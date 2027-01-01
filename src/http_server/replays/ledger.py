"""Join physical replay messages to match-local events without counting copies.

This module is deliberately independent of the web or network stack. A wire
row has one primary event. A logical event may have several wire witnesses.
In particular, a 2.1 impact point and a 2.3 reply are not additional hits.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import itertools
import math
import struct

from . import motion as m
from .deployables import MODELS, ZARYA
from .event_index import indirect_label, ultimate, voice_label, volley
from .signals import ACTIONS, FIRING_MODES, STATE_MODES

KINDS = {
    "a": "volley", "d": "damage", "h": "recovery", "m": "mixed_recovery",
    "c": "cooldown", "u": "ultimate", "p": "pickup", "r": "perk",
    "b": "buff", "n": "debuff",
}
MARKERS = {"ultimate": "u", "health_pack": "p"}
POSITION = struct.Struct("<hhhBB")


def action_id(r):
    return r["oid"], r["stamp"], tuple(r["codes"]), tuple(r["related"])


def wire_rows(match, frame, part, entries):
    """Yield only the event fields. Do not export name or account blocks."""
    def model(oid):
        obj = match.entities.retired.get(oid)
        return obj.model if obj else match.entities.models.get(oid)

    for index, e in enumerate(entries):
        if not e.events and not e.notices:
            continue
        p = match.owners.get(e.oid)
        hero = m.HEROES.get(match.models.get(p))
        for row in sorted(e.events + e.notices, key=lambda x: x["bit_offset"]):
            out = dict(row, t=frame["field04"], s=frame["sequence"], part=part,
                       offset=frame["offset"], entry=index, oid=e.oid, o=model(e.oid),
                       p=p, h=hero, k=bool(frame["keyframe"]))
            for key in ("actor", "slot", "other", "target"):
                if key in row:
                    out[key+"_p"] = match.owners.get(row[key])
                    out[key+"_m"] = model(row[key])
            if row["tag"] == "2.8":
                out["rows"] = [dict(x, p=match.owners.get(x["slot"])) for x in row["rows"]]
            yield out


def _qc(label, evidence, kind):
    if any(x in label for x in ("候选", " / ", "未命名", "投掷物", "未识别")):
        return "partial"
    if kind in ("cooldown", "buff", "debuff", "mixed_recovery") or any(
            x in evidence for x in ("推定", "估算", "推断", "候选", "未确认", "时序")):
        return "inferred"
    if kind in ("ultimate", "pickup", "perk"):
        return "recorded"
    return "matched"


def _mirror_rows(rows):
    """Some non-player receivers mirror a spectated slot verbatim.

    Do not coalesce identical hits on the same receiver. Match the nth
    copy on a spectator to the nth original in the same tick only.
    """
    source = defaultdict(list)
    for r in rows:
        if r["p"] and r["tag"].startswith("2."):
            source[r["tag"], r["bit_length"], r["raw_hex"]].append(r)
    copies = {}
    seen = Counter()
    for r in rows:
        key = r["tag"], r["oid"], r["bit_length"], r["raw_hex"]
        if r["p"] or not r["tag"].startswith("2."):
            continue
        group = source.get((r["tag"], r["bit_length"], r["raw_hex"]), ())
        if seen[key] < len(group):
            copies[r["id"]] = group[seen[key]]["id"]
            seen[key] += 1
    return copies


class Ledger:
    """One-based event IDs. Time order is (tick, id), not insertion order."""

    def __init__(self, match, hud):
        self.match = match
        self.hud = hud
        self.events = {}
        self.links = {}
        self.issues = Counter()
        self.attack = defaultdict(deque)
        self.indirect = defaultdict(list)
        self.volley = defaultdict(deque)
        self.timings = defaultdict(deque)
        self.deaths = {}
        self.ko = {}
        self.destroyed = {}
        self.life = {}
        self.objects = {a.oid: a for a in match.entities.records}
        self.shield_intervals = defaultdict(list)
        self.action_keys = {}
        self.fired = {}
        self.casts = match.signals.casts
        self.cooldowns = {}
        self.receivers = defaultdict(set)
        self.selection = {}
        self.gap_heroes = {}
        self.forms = defaultdict(list)
        self._tactical()
        self._timeline()
        self._duplicates()
        self._objects()
        self._roster()
        self._objective()

    def at(self, p, tick):
        if not p:
            return None
        for d in self.forms.get(p, ()):
            if d["start"] <= tick and d["end"] is not None and tick < d["end"]:
                return d["hero"]
        gap = self.gap_heroes.get((p, tick))
        if gap:
            return gap[0]
        return self.match.hero_at(p, tick) or self.match.hero_at(p, tick-1) or None

    def add(self, t, kind, label, p=None, q=None, amount=None, *,
            quality="recorded", detail=None, actor=None, tactical=None, timeline=None, end=None):
        key = len(self.events) + 1
        self.events[key] = dict(id=key, tick=t, kind=kind, label=label, p=p, q=q, amount=amount,
                                quality=quality, detail=detail or {}, actor=actor,
                                tactical=tactical, timeline=timeline, end=end)
        return key

    def link(self, r, event, role):
        if not event or event not in self.events:
            raise ValueError(f"事件编号无效 {event}")
        key = r["id"]
        if key in self.links:
            raise ValueError(f"消息 {key} 重复关联")
        self.links[key] = event, role

    def _tactical(self):
        clocks = {(r[0], p, label): r for p, groups in self.hud.get("cd", {}).items()
                  for label, rows in groups.items() for r in rows}
        effects = {(r[0], r[4], q, r[2], r[3]): r for q, rows in self.hud.get("fx", {}).items() for r in rows}
        perks = {(r[0], p, r[3]): r for p, rows in self.hud.get("perks", {}).items() for r in rows}
        ults = {(r[0], p): r for p, rows in self.hud.get("ultimates", {}).items() for r in rows}
        for e in self.match.signals.events:
            t, k, p, q, lab, amount, basis, crit, death, source, split, firing = e
            kind = KINDS[k]
            data = {"basis": basis}
            end = None
            if k == "u" and (t, p) in ults:
                _, hero, skill, loadout, target = ults[t, p]
                if skill:
                    lab, q = skill, target
                    data.update(hero=hero, loadout_09E=loadout, label_source="hero_loadout")
                    if hero == "安燃":
                        data["label_source"] = "cast_and_stimulus"
                    if q:
                        data["target_source"] = "unique_ally_at_volley"
            if k == "c" and (t, p, lab) in clocks:
                c = clocks[t, p, lab]
                data.update(launch_tick=c[2], samples=c[3])
            if k == "r" and (t, p, lab) in perks:
                a = perks[t, p, lab]
                data.update(hero=a[1], tier=a[2], perk_134=a[4], snapshot_tick=a[5])
            if k in ("b", "n") and (t, p, q, k, lab) in effects:
                end = effects[t, p, q, k, lab][1]
                data["estimated_end"] = effects[t, p, q, k, lab][5]
            if k == "d":
                if crit:
                    data["critical_evidence"] = crit
                if death:
                    data["death_index"] = death
                if firing:
                    data["firing_hero"] = firing
                if amount == 0:
                    kind = "contact"
                if lab == "阵亡" and amount is None:
                    # The matching timeline row below is the single death.
                    self.deaths[death] = (source, None)
                    continue
            if split:
                data["sources"] = split
            eid = self.add(t, kind, lab, p, q, amount, quality=_qc(lab, basis, kind),
                           detail=data, tactical=source, end=end)
            if k == "c":
                self.cooldowns[t, p, lab] = eid
            if k == "d":
                if death:
                    self.deaths[death] = (source, eid)
                if "受击标签与阵亡通知吻合" in basis:
                    self.indirect[t, q].append(eid)
                else:
                    self.attack[t, p, q].append(eid)
            if k == "a":
                self.volley[t, p].append(eid)
            if k in ("u", "p"):
                self.timings[t, p, k].append(eid)

    def _timeline(self):
        for n, mark in enumerate(self.match.record["events"], 1):
            t, k = mark["tick"], mark["kind"]
            p, q = mark.get("source") or mark.get("player"), mark.get("target")
            queue = self.timings.get((t, p, MARKERS.get(k)))
            if queue:
                eid = queue.popleft()
                self.events[eid]["timeline"] = n
                continue
            if k == "death_candidate":
                source, hit = self.deaths.get(n, (None, None))
                data = dict(hit=hit, participants=self.match.signals.participants.get(n, []))
                eid = self.add(t, "death", "阵亡", p, q, detail=data, timeline=n,
                               tactical=source if not hit else None)
                self.ko[t, q] = eid
            else:
                self.add(t, k, mark["label"], p, q, timeline=n,
                         quality="partial" if k == "raw" else "recorded")

    def _duplicates(self):
        casts = {(e["p"], e["tick"]): e for e in self.events.values()
                 if e["kind"] == "ultimate" and e["label"] == "人格复制"}
        for d in self.hud.get("duplicates", ()):
            cast = casts.get((d["p"], d["cast"]))
            if not cast:
                continue
            eid = self.add(d["start"], "duplicate", "复制"+d["hero"], d["p"],
                           actor=d["actor"], quality="matched", end=d["end"],
                           detail=dict(ultimate=cast["id"], form=d["hero"]))
            cast["detail"].update(duplicate=eid, form=d["hero"])
            self.forms[d["p"]].append(dict(d, event=eid))

    def _objects(self):
        for a in self.objects.values():
            p, q = a.owner, a.recipient
            if a.model in ZARYA:
                self.shield_intervals[a.attached].append(a)
            detail = dict(model=a.model, group=MODELS[a.model][2], attached=a.attached,
                          hit_count=a.count, reported_amount=round(a.amount, 4))
            if a.attached in self.objects:
                detail["attached_label"] = self.objects[a.attached].skill
            if a.cooldown:
                detail["cooldown"] = a.cooldown
            if a.oid in self.match.entities.pads:
                detail["position"] = self.match.entities.pads[a.oid]
            if a.model == 0x677F:
                direct = [i for i in self.attack.get((a.start-1, p, q), ())
                          if self.events[i]["label"] == a.skill]
                if len(direct) == 1:
                    detail["impact"] = direct[0]
            self.add(a.start, "entity_snapshot" if a.snapshot else "deploy", a.skill, p, q,
                     actor=a.oid, end=a.end, detail=detail,
                     quality="partial" if a.skill.endswith("部署物") else "matched")
            if a.end is not None:
                self.add(a.end, "remove", a.skill, p, q, actor=a.oid,
                         detail={"created": a.start, "group": MODELS[a.model][2]})

    def _volley(self, r):
        key = action_id(r)
        t, p, oid = r["t"], r["p"], r["oid"]
        if r["k"] and key in self.action_keys:
            self.link(r, self.action_keys[key], "keyframe_copy")
            return
        model = r.get("o")
        node = volley(model, r["codes"])
        parent = self.fired.get(oid) if model == 0x270F else None
        hint = self.match.entities.actor_hints.get(oid)
        if not r["k"] and self.volley.get((t, p)):
            eid = self.volley[t, p].popleft()
        else:
            label = MODELS.get(model, (None,))[0]
            p = p or self.match.entities.actor_ids.get(oid)
            if oid in self.objects:
                p = p or self.objects[oid].owner
            if parent:
                p = p or self.events[parent]["p"]
            if hint and hint[1] == m.HEROES.get(model):
                p = p or hint[0]
            if not label and node:
                label = node["skill"]
            if not label and model in m.HEROES and len(r["codes"]) == 6:
                indices = (model, *r["codes"][:2])
                label = (ACTIONS.get(indices, {}).get("names") or FIRING_MODES.get(indices)
                         or STATE_MODES.get(model, {}).get(indices[2]))
            if not label and model == 0x270F:
                label = "散（分裂弹体）"
            if not label and oid in self.fired:
                label = self.events[self.fired[oid]]["label"]
            if not label:
                label = "实体发射"
                self.issues["unmapped_volley"] += 1
            kind = "volley_snapshot" if r["k"] else ("entity_volley" if model not in m.HEROES else "volley")
            eid = self.add(t, kind, label, p, actor=oid, quality="matched" if label != "实体发射" else "partial")
        self.action_keys[key] = eid
        self.events[eid]["actor"] = oid
        detail = self.events[eid]["detail"]
        if parent and self.events[parent]["p"] == p:
            detail["parent_volley"] = parent
        if hint and hint[:2] == (p, m.HEROES.get(model)):
            detail.update(firing_hero=hint[1], actor_source=hint[2])
        if model in m.HEROES and not self.at(p, t):
            detail.setdefault("firing_hero", m.HEROES[model])
            detail.setdefault("actor_source", "volley_model")
        detail.update(stamp=r["stamp"], codes=r["codes"], initial_position=r["xyz"], related=r["related"])
        if node:
            detail.update(graph=node["graph_01B"], node=int(node["node"]), uid=int(node["uid"]))
            if node.get("loadout_09E"):
                detail["graph_loadout_09E"] = node["loadout_09E"]
            if node.get("entity_003"):
                detail["graph_entities_003"] = node["entity_003"].split("|")
        for tracked in r["related"]:
            self.fired[tracked] = eid
        self.link(r, eid, "volley")

    def _roster(self):
        # A membership change happened within two snapshots. Its exact
        # instant is not implied by either boundary.
        prior = None
        self.departures = defaultdict(list)
        for t, group in self.match.roster:
            current = set(group)
            if prior is not None:
                old, left = prior
                for p in sorted(old ^ current):
                    entered = p in current
                    if not entered:
                        self.departures[p].append(t)
                    self.add(t, "roster_join" if entered else "roster_leave",
                             "首次见于名单" if entered else "不再出现在名单", p,
                             detail=dict(previous_snapshot=left, observed_at=t))
            prior = current, t

    def _objective(self):
        rec = self.match.record
        for t, seq, a, b in rec.get("score", ()):
            self.add(t, "point_scored", "目标计分", detail=dict(point=seq, first=a, second=b))
        for t, seq, a, b in rec.get("results", ()):
            self.add(t, "point_won", "目标计分完成", detail=dict(point=seq, first=a, second=b))
        for t, x, changed in rec.get("contest", ()):
            if changed:
                self.add(t, "control_change", "控制权变化", detail=dict(progress=x))
        if rec.get("kind") == "escort":
            for (start, end), points in zip(rec["rounds"], rec["capture"]):
                if points and points[-1][1] == 100:
                    self.add(points[-1][0], "capture", "占领目标点", quality="matched")
                for goal, name, tolerance in ((rec["checkpoint"], "经过检查点", 0),
                                              (rec["total"], "到达终点", .04)):
                    hit = next((r for r in rec["track"] if start <= r[0] <= end and
                                r[5] >= goal-tolerance), None)
                    if hit:
                        self.add(hit[0], "payload_milestone", name, quality="inferred",
                                 detail=dict(limit=goal, observed=hit[5], tolerance=tolerance))
        if rec.get("kind") == "push":
            walls = rec["walls"]
            unlock = walls["audit"].get("unlockTick")
            if unlock is not None:
                self.add(unlock, "robot_unlock", "机器人路线启用", quality="matched")
            for side in ("left", "right"):
                for end, name in ((walls["gate"], "路障到达检查点"), (walls["limit"], "路障到达终点")):
                    row = next((r for r in walls[side] if r[2] >= end-.0001), None)
                    if row:
                        self.add(row[0], "barricade_milestone", name, quality="matched",
                                 detail=dict(side=side, limit=end, observed=row[2]))

    def _object_delta(self, r):
        oid = r["oid"]
        parent = self.fired.get(oid)
        origin = self.events.get(parent, {})
        resolved = MODELS.get(r.get("o"), (None,))[0]
        label = origin.get("label") or resolved or "对象状态"
        data = dict(state_tick=r["state_tick"], mode=r["mode"], xyz=r["xyz"], launch=parent)
        if r.get("o") is not None:
            data["model"] = r["o"]
            if parent:
                seen = origin["detail"].setdefault("observed_entities_003", [])
                observed = f'{r["o"]:X}'
                if observed not in seen:
                    seen.append(observed)
                if (r["o"] == 0x6296 and origin["kind"] == "volley"
                        and origin["detail"].get("graph") == "5293" and origin["detail"].get("node") == 39):
                    # Ashe and Orisa use the same EBF3 schema entry in the
                    # weapon effects graph. Require the actual visual entity
                    # as well. No inference about a specific cosmetic input.
                    label = "瑰丽铅玫 · 武器特效"
                    origin.update(kind="weapon_effect", label=label, quality="matched")
                    origin["detail"].update(visual_model_00C="1EC71", named_skill=False,
                                            weapon_unlock_0A5="771F", schema_01C="EBF3",
                                            basis="武器配置与特效图、弹体实体及视觉模型吻合")
        if r.get("vector"):
            data["vector"] = r["vector"]
        eid = self.add(r["t"], "object_snapshot" if r["k"] else "object_state",
                       label, origin.get("p"), detail=data, actor=oid)
        self.link(r, eid, "object")

    def _voice(self, r, voices):
        w = r["words"]
        key = r["tag"], tuple(w), r.get("extra_282_hex")
        if key in voices:
            eid = voices[key]
            role = "voice_copy"
        else:
            p = r.get("other_p") or r.get("actor_p")
            s, line = w[3], w[5]
            label, method, category, verified = voice_label(s, line)
            data = dict(stimulus=f"{s:X}.078", line=f"{line:X}.06F", category=category,
                        label_method=method, pair_verified=verified)
            actor = r["actor"]
            if not p and actor and r.get("other") == actor:
                p = self.match.entities.actor_ids.get(actor)
                if p:
                    data["actor_source"] = "actor_keyframe"
                elif actor in self.match.entities.actor_hints:
                    p, _, data["actor_source"] = self.match.entities.actor_hints[actor]
            if p and r.get("actor_m") in m.HEROES:
                owner = self.match.entities.actor_ids.get(actor) or r.get("actor_p")
                hint = self.match.entities.actor_hints.get(actor)
                if p == owner or (not owner and hint and hint[0] == p):
                    data["speaker_hero"] = m.HEROES[r["actor_m"]]
                # A player can switch again before the first actor snapshot.
                # Both the slot and the speaking actor model must agree with
                # the most recent selection. A line ID alone is insufficient.
                sel = self.selection.get(p)
                if (verified and s in (0x2B, 0x14B) and r.get("other_p") == p
                        and (not owner or owner == p) and (not hint or hint[0] == p)
                        and sel and 0 <= r["t"]-sel["tick"] <= 314
                        and sel["label"] == m.HEROES[r["actor_m"]]):
                    data.update(speaker_hero=sel["label"], selection=sel["id"])
            if verified and s == 0x3D7 and p and any(
                    fx[0] == r["t"] and fx[2:5] == ["b", "急冻", p] and not fx[5]
                    for fx in self.hud.get("fx", {}).get(p, ())):
                label, method = "急冻反馈", "cue"
                data.update(label_method=method, effect_start=r["t"])
            if not verified:
                self.issues["unverified_voice_pair"] += 1
            eid = self.add(r["t"], "voice", label, p, actor=r["actor"], detail=data,
                           quality="matched" if verified and method == "catalog" else
                           "inferred" if verified and method in ("graph", "cue") else "partial")
            voices[key] = eid
            role = "voice"
        if r["p"]:
            self.receivers[eid].add(r["p"])
        self.link(r, eid, role)

    def _hit(self, r):
        p, q, t = r["slot_p"], r["p"], r["t"]
        tags = r["resources"]
        amount = (r["fields_a"] >> 15) / 256
        data = {"tags": ",".join(f"{n:X}" for n in tags), "received": amount}
        if "point_target" in r:
            data["point"] = r["point_target"]
        if "point_source" in r:
            data["origin"] = r["point_source"]
        if p and q and self.attack.get((t, p, q)):
            eid = self.attack[t, p, q].popleft()
        else:
            label = indirect_label(tags) if not p else None
            actor = self.objects.get(r["actor"])
            indirect = [k for k in self.indirect.get((t, q), ())
                        if self.events[k]["label"] == label and abs(self.events[k]["amount"]-amount) <= .001]
            if len(indirect) == 1:
                eid = indirect[0]
                self.indirect[t, q].remove(eid)
                if actor:
                    data["entity_owner"] = actor.owner
            elif label == "额外生命值调整":
                eid = self.add(t, "health_adjustment", label, None, q, amount, quality="inferred")
            elif label:
                owner = actor.owner if actor and actor.skill == label else None
                if label == "火炮模式" and r.get("actor_m") == 0x1FD:
                    owner = r.get("actor_p")
                kind = "environment" if label in ("载具碰撞", "环境伤害") else "device_damage"
                eid = self.add(t, kind, label, owner, q, amount, quality="matched")
            else:
                self.issues["unmapped_hit"] += 1
                eid = self.add(t, "received", "受击通知", p, q, amount, quality="partial")
        self.events[eid]["detail"].update(data)
        self.events[eid]["actor"] = r["actor"]
        self.link(r, eid, "received")
        return eid

    def _reply(self, r, pending):
        t, p, q, a = r["t"], r["p"], r["actor_p"], r["actor"]
        value = r["value"]
        q = q or self.match.entities.actor_ids.get(a)
        candidates = pending.get((p, round(value*256)), ())
        direct = [k for k in candidates if q and self.events[k]["q"] == q]
        if not q and len(candidates) == 1 and r["actor_m"] in m.HEROES:
            direct = candidates
        if direct:
            eid = direct[0]
            candidates.remove(eid)
            self.link(r, eid, "reply" if q else "reply_by_amount")
            self.events[eid]["detail"]["reply_flags"] = r["flags"]
            return
        target = self.objects.get(a)
        detail = {"model": r.get("actor_m"), "flags": r["flags"]}
        if target:
            label, kind = target.skill, "object_damage"
            detail.update(owner=target.owner, protected=target.recipient, group=MODELS[target.model][2])
        else:
            label = m.HEROES.get(r.get("actor_m"), "未配对的命中反馈")
            kind = "unpaired_reply"
            self.issues[kind] += 1
        eid = self.add(t, kind, label, p, amount=value, actor=a, detail=detail,
                       quality="matched" if target else "partial")
        self.link(r, eid, "object_hit" if target else "unpaired")

    def _protected(self, r):
        a, t = r["actor"], r["t"]
        q = r["actor_p"] or self.match.entities.actor_ids.get(a)
        at = r.get("embedded_tick", t)
        shields = [z for z in self.shield_intervals.get(a, ())
                   if z.start <= t and z.end is not None and
                   (t <= z.end or (0 <= t-at <= 1 and z.start <= at <= z.end+1))]
        label = "零值保护反馈"
        data = {"flags": r["flags"], "embedded_tick": at}
        if len(shields) == 1:
            obj = shields[0]
            label = obj.skill + "期间的保护反馈"
            if t > obj.end:
                label = obj.skill + "移除边界的零值反馈"
                data["ticks_after_removal"] = t-obj.end
            data.update(shield=obj.oid, owner=obj.owner)
            q = q or obj.recipient
        elif q and self.at(q, t) == "禅雅塔" and any(0 <= t-u <= 375 for u in self.casts[q]):
            label = "圣期间的保护反馈"
        else:
            self.issues["unresolved_protection"] += 1
        eid = self.add(t, "protection", label, r["p"], q, actor=a, detail=data,
                       quality="inferred" if r["value"] == 0 else "partial")
        self.link(r, eid, "protected")

    def _device_loss(self, r):
        oid, t, owner = r["target"], r["t"], r["other_p"]
        model = int(r["model_guid"], 16)
        if model >> 48 != 0x400 or owner is None or r["flags"] != 3:
            return None
        model &= 0xffffffff
        actor, expected = self.match.entities.aliases.get(oid, (oid, model))
        obj = self.objects.get(actor)
        if (not obj or obj.model != model or expected != model or obj.owner != owner
                or obj.last != t or not obj.start <= t or (obj.end and t > obj.end)):
            return None
        if (actor, t) not in self.destroyed:
            self.destroyed[actor, t] = self.add(t, "device_loss", obj.skill, q=owner, actor=actor,
                                              quality="matched", detail=dict(logical=oid, removed=obj.end))
        return self.destroyed[actor, t]

    def _death(self, r):
        tag, t = r["tag"], r["t"]
        q = r["p"] if tag == "2.7" else r["target_p"]
        eid = next((self.ko[u, q] for u in (t, t+1, t-1) if (u, q) in self.ko), None)
        if eid is None and tag == "2.8" and not q:
            eid = self._device_loss(r)
        if eid is None:
            self.issues["unpaired_death"] += 1
            eid = self.add(t, "death_notice", "未配对的阵亡通知", r.get("slot_p"), q, quality="partial")
        data = self.events[eid]["detail"]
        if tag == "2.8":
            participants = [{"player": x["p"], "value": x["value"], "ratio": x["ratio"]} for x in r["rows"]]
            if "contributions" in data and data["contributions"] != participants:
                self.issues["different_contributions"] += 1
            else:
                data["contributions"] = participants
            data["participant_copies"] = data.get("participant_copies", 0) + 1
            data["model"] = r["model_guid"]
            role = "device_participants" if self.events[eid]["kind"] == "device_loss" else "participants"
            self.link(r, eid, role)
        else:
            data.update(source_notice=r["slot_p"], notice_tick=t, notice_flags=r["flags"])
            self.life[q] = eid
            self.link(r, eid, "death")

    def _position(self, p, t):
        match = self.match
        if p not in match.rows or not match.start <= t <= match.end:
            return None
        values = POSITION.unpack_from(match.rows[p], (t-match.start)*POSITION.size)
        if not values[3]:
            return None
        xyz = [v / match.scale + o for v, o in zip(values, match.origin)]
        return xyz, values[4], match.heroes[values[3]]

    def _reset(self, p, t, data, selected):
        death = self.life.pop(p, None)
        before = self._position(p, t-1)
        if not before and death:
            before = self._position(p, t-2)
            if before:
                data["previous_tick"] = t-2
        after = next(((s, a) for s in range(t, min(t+314, self.match.end+1))
                      if (a := self._position(p, s))), None)
        if after:
            data.update(next_position=after[1][0], next_tick=after[0], next_hero=after[1][2])
        if before:
            data.update(previous_position=before[0], previous_flags=before[1])
        if selected:
            data["selected"] = selected
        if death:
            last = self.events[death]["tick"]
            rounds = self.match.record.get("rounds", ())
            if (before and before[1] & 1 and after and not after[1][1] & 1 and
                    not any(last <= b < t for _, b in rounds) and last < t):
                data.update(death=death, elapsed_ticks=t-last)
                return "respawn", "阵亡后重新入场", "matched"
        if selected:
            return "spawn_reset", "选角后朝向初始化", "matched"
        return "orientation", "朝向初始化", "recorded"

    def _relocation(self, p, t, data, hero):
        a, b = self._position(p, t-1), self._position(p, t+1)
        ref, model = data.get("ref"), data.get("reference_hero")
        if (not a and not b and ref and model and p and self.match.entities.actor_ids.get(ref) == p):
            points = self.match.entities.early_points.get(ref, {})
            # The cached slot model may still be the previous hero.
            selection = self.selection.get(p)
            swapped = selection and (selection["tick"], selection["label"]) == (min(points, default=None), model)
            if (not hero or hero == model or swapped) and all(u in points for u in (t-1, t, t+1)):
                a, b = (points[t-1].xyz, 0, model), (points[t+1].xyz, 0, model)
                data.update(position_source="creation_delta", landing_position=points[t].xyz)
                if swapped:
                    data["selection"] = selection["id"]
        if a and b:
            data.update(before_position=a[0], after_position=b[0], flags=[a[1], b[1]])
        if a and b and a[1] & 1 and b[1] & 1:
            return "阵亡期间的位置切换", "matched"
        if not a or not b or a[1] != 0 or b[1] != 0 or a[2] != b[2]:
            data["missing_active_positions"] = True
            return "位置切换", "partial"
        distance = math.dist(a[0], b[0])
        # Coordinates may switch to the local frame of a moving platform.
        # Never treat a discontinuity alone as use of a movement skill.
        ordinary = 1 < distance <= 36
        if ordinary and hero == a[2] == "死神":
            match = next((self.cooldowns[t+i, p, "暗影步"] for i in range(32, 39)
                          if (t+i, p, "暗影步") in self.cooldowns), None)
            if match:
                data.update(cooldown=match, displacement=round(distance, 3))
                self.events[match]["detail"]["relocation_tick"] = t
                return "暗影步", "matched"
        groups = defaultdict(list)
        for o in self.objects.values():
            if (o.model in (0x26F2, 0x272D) and o.start <= t and (o.end is None or o.end >= t)
                    and o.owner and self.match.teams.get(o.owner) == self.match.teams.get(p)):
                groups[o.owner, o.start].append(o)
        pairs = [v for v in groups.values() if len(v) == 2 and {o.model for o in v} == {0x26F2, 0x272D}]
        if len(pairs) == 1:
            pair = pairs[0]
            points = [self.match.entities.pads.get(o.oid) for o in pair]
            if all(points) and any(math.dist(a[0], x) < 4 and math.dist(b[0], y) < 4
                                   for x, y in (points, list(reversed(points)))):
                data.update(pads=[o.oid for o in pair], owner=pair[0].owner)
                if ordinary:
                    data["displacement"] = round(distance, 3)
                else:
                    data["coordinate_change"] = True
                return "传送面板", "matched"
            if ordinary:
                data.update(pads=[o.oid for o in pair], owner=pair[0].owner)
                return "传送面板期间的位置切换", "inferred"
            if (math.dist(a[0], (0, 0, 0)) < 6 and all(points) and
                    min(math.dist(b[0], x) for x in points) < .5):
                data.update(pads=[o.oid for o in pair], owner=pair[0].owner,
                            coordinate_change=True, endpoint_only=True)
                return "传送面板出口吻合的位置切换", "inferred"
        if not ordinary:
            return "坐标或位置切换", "partial"
        return "位置切换", "partial"

    def _facing(self, row, related=None, selected=None):
        tag, t, p = row["tag"], row["t"], row["p"]
        data = {"rotation": row["rotation"]}
        kind, label, quality = "orientation", "朝向切换", "partial"
        if tag == "2.11" and related:
            kind = "relocation"
            data.update(after=related["rotation"], ref=related["actor"])
            if related.get("actor_m") in m.HEROES:
                data["reference_hero"] = m.HEROES[related["actor_m"]]
            label, quality = self._relocation(p, t, data, row.get("h"))
        elif tag == "2.12":
            kind, label = "view_target", "视角对象切换"
            data.update(ref=row["actor"])
            if row.get("actor_m") in m.HEROES:
                data["target_model_hero"] = m.HEROES[row["actor_m"]]
            if row.get("h") == "堡垒" and row.get("actor_m") in (0x3EED, 0x1FD):
                casts = [u for u in self.casts.get(p, ()) if 0 <= t-u <= 314]
                if len(casts) == 1:
                    data["ultimate_tick"] = casts[0]
                    label = "火炮模式视角" if row["actor_m"] == 0x3EED else "切回堡垒视角"
                    quality = "inferred"
        elif tag == "2.9":
            kind, label, quality = self._reset(p, t, data, selected)
        eid = self.add(t, kind, label, p, detail=data, quality=quality)
        if kind == "respawn":
            self._return(data["death"], eid)
        self.link(row, eid, "rotation")
        if related:
            self.link(related, eid, "rotation_reference")

    def _frame(self, rows):
        mirrors = _mirror_rows(rows)
        messages = defaultdict(list)
        voices = {}
        selected = {}
        pending = defaultdict(list)
        impacts = defaultdict(list)
        for r in rows:
            if r["id"] in mirrors:
                continue
            tag = r["tag"]
            if tag.startswith("3."):
                self._voice(r, voices)
            elif tag == "action":
                self._volley(r)
            elif tag == "2.0":
                eid = self._hit(r)
                if r["slot_p"]:
                    pending[r["slot_p"], r["fields_a"] >> 15].append(eid)
                impacts[r["oid"]].append((r, eid))
            elif tag in ("2.7", "2.8"):
                self._death(r)
            elif tag == "2.19":
                cleared = int(r["hero_guid"], 16) == 0
                label = "清空英雄选择" if cleared else r["new_hero"] or "英雄选择变化"
                detail = {"previous": r["h"], "hero_guid": r["hero_guid"]}
                eid = self.add(r["t"], "hero_clear" if cleared else "hero_selection", label, r["p"],
                               detail=detail, quality="recorded" if cleared or r["new_hero"] else "partial")
                if r["new_hero"]:
                    selected[r["p"]] = r["new_hero"]
                    self.selection[r["p"]] = self.events[eid]
                else:
                    self.selection.pop(r["p"], None)
                self.link(r, eid, "selection")
            else:
                messages[tag].append(r)
        # An action and its object can be in either entry order.
        for r in messages["object"]:
            self._object_delta(r)
        for r in messages["2.1"]:
            candidates = impacts.get(r["oid"], [])
            if candidates:
                # Same receiver and tick first; use the contact point to
                # break ties. Retain each physical impact on multi-hit frames.
                def cost(pair):
                    hit = pair[0]
                    distance = min((math.dist(hit[k], r["point"]) for k in
                                    ("point_target", "point_extra", "point_source") if k in hit), default=math.inf)
                    return distance >= .01, abs(hit["id"]-r["id"])
                pair = min(candidates, key=cost)
                candidates.remove(pair)
                self.link(r, pair[1], "impact" if not cost(pair)[0] else "impact_by_receiver")
            else:
                self.issues["unpaired_impact"] += 1
                self.link(r, self.add(r["t"], "impact", "受击位置反馈", q=r["p"]), "impact")
        for r in messages["2.3"]:
            self._reply(r, pending)
        for r in messages["2.5"]:
            self._protected(r)
        for r in messages["2.9"]:
            self._facing(r, selected=selected.get(r["p"]))
        other = messages["2.12"]
        for r in messages["2.11"]:
            partner = next((x for x in other if x["oid"] == r["oid"]), None)
            self._facing(r, partner)
            if partner:
                other.remove(partner)
        for r in other:
            self._facing(r)
        for r in rows:
            if r["id"] in mirrors:
                self.link(r, self.links[mirrors[r["id"]]][0], "receiver_copy")
            if r["id"] not in self.links:
                raise ValueError(f'没有处理消息 {r["tag"]} / {r["id"]}')

    def collect(self, rows):
        for _, group in itertools.groupby(rows, key=lambda r: r["t"]):
            self._frame(list(group))
        for key, people in self.receivers.items():
            self.events[key]["detail"]["recipients"] = sorted(people)
        self._transitions()
        self._form_ultimates()
        self._revivals()
        self._resolve_hero_gaps()
        for pending in (self.attack, self.indirect, self.volley, self.timings):
            missing = sum(len(x) for x in pending.values())
            if missing:
                self.issues["tactical_without_wire"] += missing
        return self

    def _resolve_hero_gaps(self):
        """Bound the gap after a selection or an Echo form ending.

        A cached slot may still refer to a despawned hero. Use a matching
        live model at or before the following keyframe. Never fill movement
        or extend a hero through another selection, exit, or death.
        """
        changes = defaultdict(list)
        for e in self.events.values():
            k, t, p = e["kind"], e["tick"], e["p"]
            if k == "hero_selection":
                changes[p].append((t, e["id"], e["label"]))
            elif k == "duplicate":
                changes[p].append((t, e["id"], ""))
                if e["end"] is not None:
                    changes[p].append((e["end"], e["id"], "回声"))
            elif k in ("hero_clear", "roster_leave", "death"):
                changes[e["q"] if k == "death" else p].append((t, e["id"], ""))
        boundaries = [b for _, b in self.match.record.get("rounds", ())]
        for p, rows in changes.items():
            if not p:
                continue
            rows.sort()
            for (t, eid, hero), (limit, _, _) in zip(rows, rows[1:]+[(self.match.end+1, 0, "")]):
                if not hero or limit <= t:
                    continue
                last = min([limit, t+315]+[b+1 for b in boundaries if b >= t])
                check = next((u for u in range(t+1, last) if self.match.hero_at(p, u)), None)
                if check is None or self.match.hero_at(p, check) != hero:
                    continue
                for u in range(t, check):
                    if u == t or self.match.hero_at(p, u-1) != hero:
                        self.gap_heroes[p, u] = hero, eid, check
        for e in self.events.values():
            for role, key in (("p", "hero_evidence"), ("q", "target_hero_evidence")):
                gap = self.gap_heroes.get((e[role], e["tick"]))
                if gap:
                    e["detail"][key] = dict(event=gap[1], confirmed_tick=gap[2])
            if e["kind"] == "entity_snapshot" and e["p"] and not self.at(e["p"], e["tick"]):
                # An already deployed barrier can precede the first player
                # model. Require the owning hero's actual first live model.
                p, t = e["p"], e["tick"]
                expected = MODELS[e["detail"]["model"]][1]
                limit = min([self.match.end+1, t+315]+[u for u, _, _ in changes[p] if u >= t])
                check = next((u for u in range(t+1, limit) if self.match.hero_at(p, u)), None)
                if check is not None and self.match.hero_at(p, check) == expected:
                    e["detail"].update(owner_hero=expected, confirmed_tick=check)
            if e["kind"] in ("object_state", "object_snapshot") and e["p"]:
                launch = self.events.get(e["detail"].get("launch"))
                if launch and launch["p"] == e["p"] and launch["detail"].get("firing_hero"):
                    e["detail"]["firing_hero"] = launch["detail"]["firing_hero"]

    def _transitions(self):
        """A double rotation can be a pin release or a spawn-room switch.

        Use independent measurements on both sides. In particular, a switch
        from pin-local space to world space is never a 200 m movement.
        """
        charges = defaultdict(list)
        selections = {}
        spawns = defaultdict(list)
        progress = []
        switches = []
        step_cues = defaultdict(list)
        for e in self.events.values():
            k, t, p, q = e["kind"], e["tick"], e["p"], e["q"]
            if k == "damage" and e["label"] == "冲锋" and (t-1, p, "冲锋") in self.cooldowns:
                charges[t-1, q].append(e)
            elif k == "hero_selection":
                selections[t, p] = e
            elif k in ("respawn", "spawn_reset") and "next_position" in e["detail"]:
                if p in self.match.teams:
                    spawns[self.match.teams[p]].append(e)
            elif k in ("capture", "payload_milestone"):
                progress.append(e)
            elif k == "voice" and e["detail"].get("stimulus") == "7D.078" and e["detail"].get("pair_verified"):
                step_cues[p].append(e)
            elif k in ("relocation", "view_target") and e["quality"] == "partial":
                switches.append(e)
        for e in switches:
            t, p, data = e["tick"], e["p"], e["detail"]
            if e["kind"] == "view_target":
                sel = selections.get((t, p)) or selections.get((t-1, p))
                if sel and sel["label"] == data.get("target_model_hero"):
                    data["selection"] = sel["id"]
                    e.update(label="选角关联视角切换", quality="matched")
                continue
            a, b = data.get("before_position"), data.get("after_position")
            if not a or not b:
                continue
            if len(charges[t, p]) == 1 and math.dist(a, (0, 0, 0)) < 1:
                hit = charges[t, p][0]
                cd = self.cooldowns[t, hit["p"], "冲锋"]
                e.update(label="冲锋撞击时的坐标切换", quality="matched")
                data.update(attacker=hit["p"], hit=hit["id"], cooldown=cd, local_before=True)
                hit["detail"]["relocation"] = e["id"]
                continue
            if math.dist(a, b) <= 36:
                calls = [c for c in step_cues.get(p, ()) if 28 <= c["tick"]-t <= 50]
                if data.get("reference_hero") == "死神" and len(calls) == 1 and math.dist(a, b) > 1:
                    data.update(voice_event=calls[0]["id"], cooldown_confirmed=False)
                    e.update(label="伴随暗影步语音的位置切换", quality="inferred")
                continue
            prior = [x for x in progress if 0 <= t-x["tick"] <= 250]
            if not prior:
                continue
            pts = spawns.get(self.match.teams.get(p), ())
            first = [x for x in pts if x["tick"] < t and math.dist(a, x["detail"]["next_position"]) < 10]
            second = [x for x in pts if x["tick"] > t and math.dist(b, x["detail"]["next_position"]) < 4]
            if first and second:
                data.update(milestone=max(prior, key=lambda x: x["tick"])["id"],
                            prior_spawn=max(first, key=lambda x: x["tick"])["id"],
                            later_spawn=min(second, key=lambda x: x["tick"])["id"])
                e.update(label="目标推进后的出生区切换", quality="inferred")

    def _form_ultimates(self):
        """Do not bill copied ultimate fire to the channel-5 ultimate count.

        Require a charged clone and a volley of its own ultimate. A pair of
        voice triggers alone only witnesses the callout, not the projectile.
        """
        if not self.forms:
            return
        by_actor = defaultdict(list)
        for e in self.events.values():
            if e["actor"] and e["kind"] in ("voice", "volley"):
                by_actor[e["actor"]].append(e)
        for p, group in self.forms.items():
            for d in group:
                label, loadout = ultimate(d["hero"])
                if not label or d["end"] is None:
                    continue
                parent = self.events[d["event"]]
                rows = [e for e in by_actor[d["actor"]]
                        if e["p"] == p and d["start"] <= e["tick"] < d["end"]]
                calls = {e["tick"]: e for e in rows if e["kind"] == "voice" and
                         e["label"] == "复制技能·"+label}
                shots = [e for e in rows if e["kind"] == "volley" and e["label"] == label]
                charge = [r for r in self.hud.get("charge", {}).get(p, ())
                          if d["start"] <= r[0] < d["end"] and r[1] == d["hero"]]
                ready = None
                windows = []
                for tick, _, pct, *_ in charge:
                    if ready is None and pct == 100:
                        ready = tick
                    elif ready is not None and pct is not None and pct < 100:
                        windows.append((ready, tick))
                        ready = None
                if ready is not None:
                    windows.append((ready, d["end"]))
                for start, end in windows:
                    triggers = [(u, u+2) for u in calls if start <= u < end and u+2 in calls and
                                calls[u]["detail"]["stimulus"] == "183F.078" and
                                calls[u+2]["detail"]["stimulus"] == "1840.078"]
                    fired = [x for x in shots if start <= x["tick"] < end]
                    if not fired and not triggers:
                        continue
                    detail = dict(duplicate=d["event"], loadout_09E=loadout, ready_tick=start,
                                  volleys=[x["id"] for x in fired],
                                  cues=[calls[t]["id"] for pair in triggers for t in pair])
                    if fired:
                        eid = self.add(min(x["tick"] for x in fired), "duplicate_ultimate", label,
                                       p, quality="matched", detail=detail, actor=d["actor"])
                    else:
                        eid = self.add(min(pair[0] for pair in triggers), "duplicate_ultimate_cue",
                                       label+"启动语音", p, quality="inferred", detail=detail, actor=d["actor"])
                    parent["detail"].setdefault("form_events", []).append(eid)

    def _return(self, death, eid):
        prior, nxt = self.events[death], self.events[eid]
        if prior["end"] is not None:
            raise ValueError("同一阵亡出现多个返场事件")
        prior["end"] = nxt["tick"]
        prior["detail"].update(return_event=eid, return_kind=nxt["kind"])

    def _revivals(self):
        by_marker = {self.events[i]["timeline"]: i for i in self.ko.values()}
        for t, p, q, index, voice, reply, label in self.hud.get("revivals", ()):
            death = by_marker[index]
            detail = dict(death=death, source_cue=voice, target_cue=reply, life_flag="1→0")
            kind = "self_revive" if p == q else "revive"
            eid = self.add(t, kind, label, p, q, quality="matched", detail=detail)
            self._return(death, eid)
        for (t, q), eid in self.ko.items():
            row = self.events[eid]
            if row["end"] is not None:
                continue
            end = next((b for a, b in self.match.record.get("rounds", ()) if a <= t <= b), None)
            cutoff = end if end is not None else self.match.end
            leave = next((u for u in self.departures[q] if t < u <= cutoff), None)
            reason = "roster_leave" if leave else ("round_end" if end is not None else "archive_end")
            row["detail"].update(observation_end=leave or cutoff, observation_reason=reason)

