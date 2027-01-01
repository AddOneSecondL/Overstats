"""Recover labels lost by the original tactical HTML export.

Only the local analysis export contains the firing nodes and projectile tracks.
Join to a validated recording by event ID, tick and player. Never take text for
the UI from CSV fields. Playback remains self-contained after import.
"""
from collections import defaultdict
import csv
import json
import math

from .combat import FIRING_MODES, confirm_hits
from .motion import HEROES
from .recovery import label_heals

_MODELS = {name: model for model, name in HEROES.items()}


def _rows(path):
    if path.is_symlink() or path.stat().st_size > 8 << 20:
        raise ValueError("Invalid legacy event export")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def _actions(folder, events):
    by_id = {e[9]: e for e in events if e[1] == "a"}
    nodes, flights = {}, {}
    for row in _rows(folder / "actions.csv"):
        key = int(row["id"])
        e = by_id.get(key)
        if not e and not row["player"]:
            continue
        if not e or e[0] != int(row["tick"]) or e[2] != int(row["player"]) or key in nodes:
            raise ValueError("Mismatched legacy firing record")
        codes = json.loads(row["codes"])
        if len(codes) == 6:
            nodes[key] = (_MODELS.get(row["hero"]), int(codes[0]), int(codes[1]))
    if nodes.keys() != by_id.keys():
        raise ValueError("Incomplete legacy firing records")
    for row in _rows(folder / "object_states.csv"):
        key = int(row["action_id"])
        e = by_id.get(key)
        if not e or int(row["player"]) != e[2]:
            continue
        t = int(row["tick"])
        if t == e[0] and row["mode"] == "0" and row["vector"]:
            flights[key] = [math.hypot(*json.loads(row["vector"])), None]
        if key in flights and row["mode"] == "1" and t >= e[0]:
            flights[key][1] = t
    return nodes, flights


def refine(data, folder):
    if not folder.is_dir() or folder.is_symlink():
        return False
    events, hud = data["events"], data["hud"]
    try:
        nodes, flights = _actions(folder, events)
    except (OSError, ValueError, KeyError, TypeError, IndexError, csv.Error):
        return False  # The optional export must never invalidate a working HTML replay.

    impacts, casts, healing_orbs = defaultdict(set), defaultdict(set), defaultdict(list)
    for e in events:
        t, kind, p, q, label = e[:5]
        if kind == "p":
            casts[p, "急救包"].add(t)
        if kind != "a":
            continue
        node = nodes[e[9]]
        speed, end = flights.get(e[9], (None, None))
        if node == (0x1C46, 7, 9):
            healing_orbs[p].append(t)
        if node in ((0x29A6, 10, 19), (0x29A6, 10, 20)) and any(
                r[3] == "自动治疗" and r[0] <= t for r in hud["perks"].get(str(p), ())):
            e[4], e[6] = "自动治疗", "已选自动治疗，肩炮发射状态"
        if "/" in label or label == "未命名动作":
            resolved = FIRING_MODES.get(node)
            if node == (0x251C, 61, 1) and speed and abs(speed-11) < .01:
                # This is distinct from Ashe's 25 m/s Dynamite. No name
                # binding exists, so expose only the measured projectile.
                resolved = "艾什投掷物"
            if resolved:
                e[4] = resolved
                e[6] = f"发射动作 {node[1]}/{node[2]}"
                if speed:
                    e[6] += f" · 初速 {speed:.1f} m/s"
                if end is not None:
                    e[6] += f" · 弹体终止 T {end}"
        casts[p, e[4]].add(t)
        if end is not None:
            impacts[p, e[4]].add(end)
    confirm_hits(events, hud["perks"])
    healing = {(e[2], e[3], e[0]): e for e in events if e[1] == "h" and e[2]}
    for e in events:
        t, kind, p, q, label, amount = e[:6]
        if kind == "d" and label == "未识别" and amount == 0 and t in impacts[p, "铃"]:
            e[4], e[6] = "铃", "铃弹体终止与零伤害接触同帧"
        if kind != "h" or not p:
            continue
        # Suzu's four pulses can be interleaved with Ofuda. Match the
        # entire same-recipient sequence; never relabel by amount alone.
        if t-2 in impacts[p, "铃"]:
            pulse = [healing.get((p, q, t+offset)) for offset in (0, 6, 18, 30)]
            if all(r and abs(r[5]-x) < .003 for r, x in zip(pulse, (2.13333, 12.8, 25.6, 19.46667))):
                for r in pulse:
                    r[4], r[6] = "铃", f"T {t-2} 铃命中后四段回复合计 60"
        if label != "未识别" or e[4] != label:
            if label == "医疗飞弹 / 愈合冲击" and t in casts[p, "自动治疗"]:
                e[4], e[6] = "自动治疗", "肩炮发射和治疗同帧，威能已选"
            continue
        if t in casts[q, "急救包"] and e[11] == "急救包窗口":
            e[2], e[4], e[6] = None, "急救包窗口", "同帧拾取急救包，仅计生命净增"
        elif t in casts[p, "永生权杖"]:
            e[4], e[6] = "永生权杖", "同帧开火与回复来源吻合"
        elif t-1 in casts[p, "生物步枪"]:
            e[4], e[6] = "生物步枪", "开火后一帧开始持续回复"
        elif any(0 < t-u <= 240 and (t-u) % 12 == 5 for u in casts[p, "焕生无人机"]):
            e[4], e[6] = "焕生无人机", "无人机部署后的连续回复 · 按 12 帧周期推断"
        elif (any(r[3] == "复苏屏障" and r[0] <= t for r in hud["perks"].get(str(p), ()))
              and any(0 <= t-r[0] <= 440 for r in hud["cd"].get(str(p), {}).get("屏障发射器", ()))):
            e[4], e[6] = "复苏屏障", "威能已选，屏障展开期间温斯顿为队友持续回复"
    label_heals(events, None, healing_orbs, impacts)
    return True
