"""Read only already exported tactical data. No game, login or model integration."""
from __future__ import annotations

from collections import Counter
from bisect import bisect_right
import gzip
import json
from pathlib import Path
from struct import Struct
from uuid import uuid4

from .schema import VERSION, interval, number, require, validate_packet

_POS = Struct("<hhhBB")


def _read(path: Path):
    with gzip.open(path, "rb") as stream:
        data = stream.read((64 << 20) + 1)
    require(len(data) <= 64 << 20, f"{path.name} 超过本地回放大小限制")
    return data


def fact(key, metric, value, *, quality="observed", **attrs):
    return {"id": key, "metric": metric, "quality": quality, "value": value,
            **{k: v for k, v in attrs.items() if v is not None}}


def _aliases(data):
    # Older JS exports enumerate numeric keys in ascending order. v2 stores the
    # row order explicitly. Neither the source nickname nor the share code leaves here.
    slots = data.get("slots", sorted(map(int, data["names"])))
    require(len(set(slots)) == len(slots) == len(data["names"]), "玩家槽位与名单不一致")
    return {slot: f"{data['names'][str(slot)][1]}{slot:02d}" for slot in slots}


def _inventory(data, rounds, has_positions):
    by_round = [Counter() for _ in rounds]
    links = [set() for _ in rounds]
    starts = [r["start_tick"] for r in rounds]
    outside = 0
    for row in data["events"]:
        tick, code = row[:2]
        i = bisect_right(starts, tick) - 1
        if i < 0 or tick > rounds[i]["end_tick"]:
            outside += 1
            continue
        by_round[i][code] += 1
        if code == "d" and row[8] is not None:
            links[i].add(row[8])
    hud = data.get("hud", {})
    yield fact("COVER", "source.coverage", {
        "slots": len(data["names"]), "active_roster": bool(data.get("roster")),
        "hp_rows": sum(map(len, data["hp"].values())) if "hp" in data else None,
        "charge_rows": sum(map(len, hud["charge"].values())) if "charge" in hud else None,
        "has_cooldowns": any(hud.get("cd", {}).values()),
        "has_positions": has_positions, "outside_rows": outside,
    }, quality="derived")
    for r, counts, deaths in zip(rounds, by_round, links):
        yield fact("CNT_" + r["id"], "source.inventory", {
            "rows": counts.total(), "damage_rows": counts["d"], "action_rows": counts["a"],
            "timer_rows": counts["c"], "ult_marks": counts["u"],
            "death_links": len(deaths), "perk_rows": counts["r"],
        }, quality="derived", round_id=r["id"])


def _events(data, aliases, lo, hi, focus, *, markers_only=False):
    for i, event in enumerate(data["events"]):
        t, kind, p, q, label, amount = event[:6]
        if markers_only and not (kind == "u" or (kind == "d" and event[8] is not None)):
            continue
        actor, target = aliases.get(p), aliases.get(q)
        if not lo <= t <= hi or (focus and actor not in focus and target not in focus):
            continue
        if kind == "d":
            metric = "combat.hit"
            values = {"amount": amount, "label": label, "death_ref": event[8]}
        elif kind in ("h", "m") and number(amount):
            metric = "combat.health_gain"
            # A multi-source record doesn't establish the individual shares.
            parts = event[10] if len(event) > 10 else None
            sources = len(parts) if kind == "m" and isinstance(parts, list) and parts else None
            values = {"delta": amount, "source_count": sources}
        elif kind in ("a", "c", "u") and label:
            metric = {"a": "ability.action", "c": "ability.timer", "u": "ult.mark"}[kind]
            values = {"label": label}
        else:
            continue
        if any(v is not None for v in values.values()):
            yield fact(f"EV{i}", metric, values, tick=t, player_id=actor, target_id=target)


def _positions(data, raw, aliases, ticks):
    width = data["end"] - data["start"] + 1
    require(len(raw) == width * len(aliases) * _POS.size, "位置文件与槽位或帧数不符")
    origin, scale = data.get("origin", [-80, 0, 0]), data.get("scale", 256)
    require(number(scale) and scale > 0 and len(origin) == 3, "坐标基准无效")
    for index, alias in enumerate(aliases.values()):
        for t in ticks:
            offset = (index * width + t - data["start"]) * _POS.size
            x, y, z, hero_id, flags = _POS.unpack_from(raw, offset)
            if not hero_id:
                continue
            hero = data["heroes"][hero_id]
            x, y, z = [round(v / scale + o, 4) for v, o in zip((x, y, z), origin)]
            if hero == "回声" and (x, y, z) == (0, -0.5, 0):
                continue
            yield fact(f"S{t}-{alias}", "position.sample", {
                "hero": hero, "x": x, "y": y, "z": z, "dead": bool(flags & 1)
            }, player_id=alias, tick=t)


def _readings(data, aliases, lo, hi, focus):
    for slot, alias in aliases.items():
        if focus and alias not in focus:
            continue
        for i, row in enumerate(data.get("hp", {}).get(str(slot), [])):
            t, hp, limit = row[:3]
            if lo <= t <= hi and number(hp):
                yield fact(f"H{t}-{alias}-{i}", "hp.sample", {
                    "hp": hp, "max_hp": limit,
                }, player_id=alias, tick=t)
        for i, row in enumerate(data.get("hud", {}).get("charge", {}).get(str(slot), [])):
            t, hero, pct = row[:3]
            if lo <= t <= hi and number(pct):
                yield fact(f"U{t}-{alias}-{i}", "ult.charge", {
                    "hero": hero, "pct": pct,
                }, player_id=alias, tick=t)


def read_packet(folder, *, match_id=None, clip=None, focus=(), focus_tick=None, snapshots=()):
    """Return the basic v1 packet. External statistics may append facts before validation."""
    folder = Path(folder)
    data = json.loads(_read(folder / "tactical.gz"))
    positions = folder / "positions.gz"
    meta = folder / "record.json"
    return packet_from_data(data, raw_positions=_read(positions) if clip and positions.is_file() else None,
                            has_positions=positions.is_file(), record=json.loads(meta.read_bytes()) if meta.is_file() else {},
                            match_id=match_id, clip=clip, focus=focus, focus_tick=focus_tick, snapshots=snapshots)


def packet_from_data(data, *, raw_positions=None, has_positions=False, record=None, include_markers=False,
                     match_id=None, clip=None, focus=(), focus_tick=None, snapshots=()):
    """Common adapter for disk and temporary previews. Preserve the original EV indices."""
    require(data.get("version") in (None, 2), "不支持的战术包版本")
    objective = data["objective"]
    rounds = [{"id": f"R{i}", "start_tick": a, "end_tick": b}
              for i, (a, b) in enumerate(objective["rounds"], 1)]
    aliases = _aliases(data)
    match = {"id": match_id or "M" + uuid4().hex[:12], "map": objective["map"], "mode": objective["kind"],
             "coverage": "complete", "start_tick": data["start"], "end_tick": data["end"],
             "tick_ms": data["tick_ms"], "players": list(aliases.values()), "rounds": rounds}
    if data.get("capacity"):
        match["capacity"] = data["capacity"]
    if record:
        if (all(record.get(k) == data[k] for k in ("start", "end"))
                and record.get("map") == match["map"] and type(record.get("build")) is int):
            match["build"] = record["build"]
    packet = {"version": VERSION, "match": match, "windows": [],
              "global_facts": list(_inventory(data, rounds, has_positions or raw_positions is not None))}
    validate_packet(packet)
    if clip is None:
        require(not focus and not snapshots and focus_tick is None, "请先指定局部区间")
        if include_markers:
            markers = []
            for row in _events(data, aliases, data["start"], data["end"], (), markers_only=True):
                phase = next((r for r in rounds if r["start_tick"] <= row["tick"] <= r["end_tick"]), None)
                if phase:
                    markers.append(dict(row, round_id=phase["id"]))
            if raw_positions is not None:
                ticks = sorted({row["tick"] for row in markers})
                heroes = {(row["tick"], row["player_id"]): row["value"]["hero"]
                          for row in _positions(data, raw_positions, aliases, ticks)}
                for row in markers:
                    for key, label in (("player_id", "hero"), ("target_id", "target_hero")):
                        hero = heroes.get((row["tick"], row.get(key)))
                        if hero and (key == "player_id" or row["metric"] == "combat.hit"):
                            row["value"][label] = hero
            packet["global_facts"].extend(markers)
        return validate_packet(packet)

    lo, hi = clip
    window = {"id": "C01", "kind": "clip", "start_tick": lo, "end_tick": hi,
              "focus_tick": focus_tick if focus_tick is not None else (lo + hi) // 2,
              "focus_players": list(focus), "facts": []}
    interval(window, match)
    r = next((r for r in rounds if r["start_tick"] <= lo <= hi <= r["end_tick"]), None)
    require(r, "局部片段必须落在同一回合")
    window["round_id"] = r["id"]
    packet["windows"].append(window)
    validate_packet(packet)
    ticks = sorted({lo, hi, window["focus_tick"], *snapshots})
    require(all(type(t) is int and lo <= t <= hi for t in ticks), "快照帧超出区间")
    rows = window["facts"]
    rows.extend(_events(data, aliases, lo, hi, focus))
    rows.extend(_readings(data, aliases, lo, hi, focus))
    if raw_positions is not None:
        rows.extend(_positions(data, raw_positions, aliases, ticks))
    rows.sort(key=lambda x: (x["tick"], x["id"]))
    return validate_packet(packet)
