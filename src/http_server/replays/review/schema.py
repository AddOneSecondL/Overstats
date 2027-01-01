"""v1 handoff between replay readers, deterministic statistics and review jobs."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

_CATALOG = json.loads(Path(__file__).with_name("metrics.json").read_text(encoding="utf8"))
METRICS = {row["key"]: row for row in _CATALOG}
if len(METRICS) != len(_CATALOG):
    raise ValueError("重复的统计键")

VERSION = 1
GLOBAL = "global"
LOCAL = "local"
_IDENT = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")
_PLAYER = re.compile(r"[AB][0-9]{2,3}")
_TEXT = re.compile(r"[^#\x00-\x1f\x7f]{1,80}")
QUALITY = ("observed", "derived", "estimated", "conflict")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def shape(obj, required, optional="", where="数据"):
    require(isinstance(obj, dict), f"{where} 应为对象")
    keys = set(required.split())
    missing = keys - obj.keys()
    extra = obj.keys() - keys - set(optional.split())
    require(not missing, f"{where} 缺少 {sorted(missing)}")
    require(not extra, f"{where} 未约定字段 {sorted(extra)}")


def number(x):
    return type(x) in (int, float) and abs(x) <= 1e18 and math.isfinite(x)


def _identifier(value):
    return isinstance(value, str) and _IDENT.fullmatch(value)


def interval(obj, parent=None):
    a, b = obj["start_tick"], obj["end_tick"]
    require(type(a) is type(b) is int and 0 <= a <= b, "帧范围无效")
    if parent:
        require(parent["start_tick"] <= a <= b <= parent["end_tick"], "时间窗越过对局或回合")


def _valid(value, kind, players):
    if value is None:
        return True
    if kind == "ids":
        return (isinstance(value, list) and len(value) <= 64
                and all(isinstance(x, str) and x in players for x in value))
    if kind == "id":
        return isinstance(value, str) and value in players
    if kind == "str":
        return isinstance(value, str) and bool(_TEXT.fullmatch(value.strip()))
    if kind == "num":
        return number(value)
    if kind == "int":
        return type(value) is int and value >= 0
    if kind == "bool":
        return type(value) is bool
    raise ValueError(f"未知字段类型 {kind}")


def _check_values(row, players, match):
    metric = row["metric"]
    columns = METRICS[metric]["fields"]
    values = row["value"]
    shape(values, "", " ".join(columns), row["id"])
    require(any(v is not None for v in values.values()), "整条缺失的统计不应生成证据")
    if metric == "life.death":
        require("target_id" in row, "阵亡记录必须标明死者 target_id")
    if metric in ("position.sample", "hp.sample", "ability.action", "ability.timer", "ult.charge",
                  "ult.mark", "ability.ready", "state.view", "space.cover", "opportunity.summary"):
        require("player_id" in row, f"{metric} 必须关联玩家")
    for key, value in values.items():
        require(_valid(value, columns[key], players), f"{row['id']} 的 {key} 值或单位异常")
        if value is None:
            continue
        if key.endswith("_tick"):
            require(match["start_tick"] <= value <= match["end_tick"], f"{key} 超出对局")
        if key == "pct":
            require(0 <= value <= 100, "能量单位为 0 至 100")
        if key in ("hp", "amount", "attributed_heal", "damage", "active_s", "span_s", "hold_s",
                   "max_hp", "horizontal_m", "distance_m", "valid_s", "exposed_s", "absent_s"):
            require(value >= 0, f"{key} 不能为负")
    for a, b in (("from_tick", "to_tick"), ("ready_tick", "cast_tick"),
                 ("successes", "opportunities"), ("converted", "eligible"),
                 ("converted", "opportunities"), ("used_in_window", "opportunities"),
                 ("first_losses", "eligible_fights")):
        if values.get(a) is not None and values.get(b) is not None:
            require(values[a] <= values[b], f"{row['id']} 的 {a} 不能大于 {b}")


def _facts(rows, match, rounds, window=None, windows=None):
    require(isinstance(rows, list), "facts 应为数组")
    seen = set()
    scope = LOCAL if window else GLOBAL
    for fact in rows:
        shape(fact, "id metric quality value", "tick round_id window_id team player_id target_id", "证据")
        key, mid = fact["id"], fact["metric"]
        require(_identifier(key) and key not in seen, f"证据编号无效或重复 {key}")
        seen.add(key)
        require(isinstance(mid, str) and mid in METRICS, f"未登记统计项 {mid}")
        require(METRICS[mid]["scope"] in (scope, "both"), f"{mid} 用错统计范围")
        require(fact["quality"] in QUALITY, f"{key} 缺少正确的证据等级")
        for field in ("player_id", "target_id"):
            if field in fact:
                require(fact[field] in match["players"], f"{key} 的 {field} 不在本局名单")
        if "team" in fact:
            side = fact["team"]
            require(side in ("A", "B") and fact.get("player_id", side).startswith(side),
                    f"{key} 阵营无效")
        frame = window or match
        if "round_id" in fact:
            rid = fact["round_id"]
            require(isinstance(rid, str) and rid in rounds and (not window or rid == window["round_id"]),
                    f"{key} 回合无效")
            frame = window or rounds[rid]
        if "window_id" in fact:
            wid = fact["window_id"]
            require(not window and isinstance(wid, str) and wid in windows, "全局证据引用了不存在的窗口")
            frame = windows[wid]
            require(fact.get("round_id", frame["round_id"]) == frame["round_id"], "窗口与回合不匹配")
        if window or "tick" in fact:
            tick = fact.get("tick")
            require(type(tick) is int and frame["start_tick"] <= tick <= frame["end_tick"],
                    f"{key} 需要属于当前区间的帧号")
        _check_values(fact, match["players"], match)


def validate_packet(packet):
    """Reject ambiguous scopes, invalid types and extra keys before building any model input."""
    shape(packet, "version match global_facts windows")
    require(type(packet["version"]) is int and packet["version"] == VERSION, "不支持的复盘版本")
    match = packet["match"]
    shape(match, "id map mode coverage start_tick end_tick tick_ms players rounds",
          "capacity build", "对局")
    require(_identifier(match["id"]), "请使用本局匿名代号")
    require(all(_valid(match[k], "str", ()) and match[k] for k in ("map", "mode")), "地图或模式无效")
    require(match["coverage"] in ("complete", "partial"), "请区分整局或片段")
    require(number(match["tick_ms"]) and match["tick_ms"] > 0, "帧间隔必须为正数")
    interval(match)
    if "capacity" in match:
        shape(match["capacity"], "A B", where="人数上限")
        require(all(type(n) is int and n > 0 for n in match["capacity"].values()), "人数上限无效")
    if "build" in match:
        require(type(match["build"]) is int and match["build"] > 0, "版本号无效")
    players = match["players"]
    require(isinstance(players, list) and players
            and all(isinstance(p, str) and _PLAYER.fullmatch(p) for p in players)
            and len(set(players)) == len(players), "玩家应使用本局唯一代号，如 A04")
    require(isinstance(match["rounds"], list) and match["rounds"], "缺少回合边界")
    rounds = {}
    last = -1
    for r in match["rounds"]:
        shape(r, "id start_tick end_tick", where="回合")
        interval(r, match)
        require(_identifier(r["id"]) and r["id"] not in rounds and r["start_tick"] > last,
                "回合编号重复、边界重叠或未排序")
        rounds[r["id"]] = r
        last = r["end_tick"]
    require(isinstance(packet["windows"], list), "windows 应为数组")
    seen = set(rounds) | {GLOBAL}
    for w in packet["windows"]:
        shape(w, "id kind round_id start_tick end_tick focus_tick focus_players facts", where="局部窗口")
        require(_identifier(w["id"]) and w["id"] not in seen, "局部窗口编号无效或重复")
        seen.add(w["id"])
        require(w["kind"] in ("clip", "fight"), "局部窗口应为 clip 或 fight")
        require(isinstance(w["round_id"], str) and w["round_id"] in rounds, "找不到所属回合")
        interval(w, rounds[w["round_id"]])
        require(type(w["focus_tick"]) is int and w["start_tick"] <= w["focus_tick"] <= w["end_tick"],
                "复盘焦点超出局部窗口")
        require(isinstance(w["focus_players"], list) and _valid(w["focus_players"], "ids", players),
                "焦点玩家不在本局名单")
        _facts(w["facts"], match, rounds, w)
    _facts(packet["global_facts"], match, rounds, windows={w["id"]: w for w in packet["windows"]})
    return packet
