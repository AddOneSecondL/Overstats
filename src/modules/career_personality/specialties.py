"""Hero-specific career records. Preserve the upstream measure and its unit."""
from __future__ import annotations

from collections import defaultdict
import math
import re

from ..career_compare.metrics import metric_number, number, rows
from .mechanics import load_f1

# These are aliases within a hero only. Avoid joining merely similar statistics
# (e.g. direct hits vs direct hit accuracy, or a best game vs a per-ten rate).
_ALIASES = {
    ("安娜", "催眠敌人"): "麻醉敌人",
    ("法老之鹰", "火箭弹幕消灭"): "弹幕消灭",
    ("生命之梭", "生命之握拯救"): "生命之握阻止死亡",
    ("半藏", "斩消灭"): "竜消灭",  # same naming issue as dashen_stat_supplements
}
_SKILLS = {
    ("安娜", "麻醉敌人"): "麻醉镖", ("雾子", "负面效果净化"): "铃",
    ("天使", "复活玩家"): "重生", ("天使", "冲击枪消灭"): "天使冲击枪",
    ("查莉娅", "高能消灭"): "能量转换", ("艾什", "鲍勃消灭"): "召唤鲍勃",
    ("猎空", "低生命值闪回"): "闪回", ("法老之鹰", "弹幕消灭"): "火箭弹幕",
    ("法老之鹰", "火箭直接命中"): "火箭发射器", ("D.Va", "拦截终极技能次数"): "防御矩阵",
    ("西格玛", "拦截终极技能次数"): "动能俘获", ("源氏", "反弹伤害量"): "闪",
    ("托比昂", "炮台消灭"): "部署炮台", ("卢西奥", "提供音障"): "音障",
    ("秩序之光", "传送玩家"): "传送面板", ("狂鼠", "困住敌人"): "捕兽夹",
    ("伊拉锐", "光塔治疗量"): "治疗光塔", ("伊拉锐", "日灼爆炸"): "桎梏灼日",
    ("拉玛刹", "猛拳消灭"): "猛拳（天罚形态）", ("渣客女王", "锯齿利刃消灭"): "锯齿利刃（格雷西）",
    ("渣客女王", "锯齿利刃命中率"): "锯齿利刃（格雷西）", ("拉玛刹", "猛拳命中率"): "猛拳（天罚形态）",
    ("安娜", "不开镜命中率"): "生物步枪", ("安娜", "开镜命中率"): "瞄准射击",
    ("堡垒", "战术榴弹消灭"): "A-36战术榴弹", ("西格玛", "生成过量生命值"): "动能俘获",
    ("源氏", "终极技能反弹"): "闪", ("奥丽莎", "拦截终极技能次数"): "标枪旋击",
    ("破坏球", "生成感应护盾"): "感应护盾", ("伊拉锐", "光塔持续时间占比"): "治疗光塔",
    ("秩序之光", "辅助攻击直接命中"): "辅助攻击模式", ("末日铁拳", "生成过量生命值"): "最佳防守……",
    ("毛加", "生成过量生命值"): "狂战士", ("探奇", "生成护盾"): "探险家的决心",
    ("查莉娅", "平均能量"): "能量转换", ("禅雅塔", "灭蓄力消灭"): "辅助攻击模式",
    ("布丽吉塔", "提供过量生命值"): "集结号令",
}
_PREFIX = re.compile(r"^(?:每(?:10|十)分钟|单场(?:最多|最高|最佳|最长|最大))")
_QUOTES = re.compile(r'[“”「」『』"\s]')


def clean_label(hero, label):
    label = _QUOTES.sub("", _PREFIX.sub("", label.strip()))
    return _ALIASES.get((hero, label), label)


def positive_or_zero(value):
    value = number(value)
    return value if value is not None and value >= 0 else None


def _link_skill(hero, label):
    if hero["role_mismatch"]:
        return None
    table = load_f1()
    skills = table["heroes"].get(hero["style"].get("config_guid"), [])
    exact = _SKILLS.get((hero["name"], label))
    # Prefer the longest prefix. Two modes can have exactly the same name.
    candidates = [s for s in skills if s["name"] == exact] if exact else [
        s for s in skills if s["name"] and label.startswith(s["name"])]
    if not candidates:
        return None
    length = max(len(s["name"]) for s in candidates)
    best = [s for s in candidates if len(s["name"]) == length]
    if len(best) != 1:
        return None
    source = best[0]
    return {"name": source["name"], "id": source["id"], "category": source["kind"],
            "tags": list(dict.fromkeys(table["keywords"][k] for k in source["keys"]))}


def basic_record(raw):
    result = {}
    match_counts = set()
    for item in rows(raw.get("simple_summary")):
        key = item.get("item_name")
        value = positive_or_zero(item.get("item_value"))
        if key == "胜率" and value is not None and value <= 100:
            result["win_rate"] = value
            counts = re.fullmatch(r"\s*(\d{1,9})\s*/\s*(\d{1,9})\s*", str(item.get("item_comment") or ""))
            if counts and int(counts[1]) <= int(counts[2]):
                match_counts.add(int(counts[2]))
        elif key == "KDA" and value is not None:
            result["kda"] = value
        elif key == "游戏时间":
            games = re.fullmatch(r"\s*(\d{1,9})\s*场(?:次)?\s*", str(item.get("item_comment") or ""))
            if games:
                match_counts.add(int(games.group(1)))
    if len(match_counts) == 1:
        result["games"] = match_counts.pop()
    return result


def objective_times(raw):
    """Durations explicitly stated per ten minutes, never amounts per match."""
    result = {}
    for item in rows(raw.get("summary")):
        label = str(item.get("item_name") or "").strip()
        kind = str(item.get("item_type") or "")
        if kind in ("2", "4") or label.startswith("单场"):
            continue
        if kind != "3" and not label.startswith(("每10分钟", "每十分钟")):
            continue
        label = _PREFIX.sub("", label)
        if label not in ("目标争夺时间", "目标攻防时间", "火力全开"):
            continue
        text = str(item.get("item_value", "")).strip()
        if not re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", text) and not (
            item.get("item_unit") in ("秒", "s") and re.fullmatch(r"\d{1,3}(?:\.\d+)?", text)
        ):
            continue
        seconds = metric_number(text)
        if seconds is not None and 0 <= seconds <= 600:
            result[label] = seconds if result.get(label, seconds) == seconds else None
    return {k: v for k, v in result.items() if v is not None}


def _read_item(item):
    name = str(item.get("item_name") or "").strip()
    text = str(item.get("item_value") if item.get("item_value") is not None else "").strip()
    unit = str(item.get("item_unit") or "").strip()
    kind = str(item.get("item_type") or "")
    if not name or not text:
        return None
    is_best = name.startswith("单场") or kind in ("2", "4")
    is_ten = not is_best and (kind == "3" or name.startswith(("每10分钟", "每十分钟")))
    is_ratio = text.endswith("%") or unit == "%" or name.endswith(("率", "占比"))
    value = positive_or_zero(text)
    if value is None or (is_ratio and value > 100):
        return None
    if kind == "4" and not is_ratio:
        return None
    if is_ratio:
        return "peak_pct" if is_best else "ratio_pct", value
    if is_ten and (unit not in ("", "每10分钟", "次", "人", "个", "点", "次/10分钟")
                   or any(w in name for w in ("时间", "效率", "场均", "每分钟", "平均"))):
        return None
    if is_best:
        return "peak", value
    if is_ten:
        return "per_ten", value
    if kind != "1":
        return None
    return ("reported" if name.startswith(("平均", "场均")) else "total"), value


def collect_specialties(raw, hero, relevant_tags, *, averages=None):
    """Group a single hero's records without turning rounded hours into a rate."""
    groups = {}
    # Only the season adapter can supply these rows. Unqualified career
    # averages do not have a known denominator.
    for item in [*rows(raw.get("hero_specific_summary")), *rows((averages or {}).get("items"))]:
        is_game = averages and item.get("item_type") == "per_game"
        read = ("per_game", item["item_value"]) if is_game else _read_item(item)
        if not read:
            continue
        kind, value = read
        label = str(item["item_name"]).strip()
        key = clean_label(hero["name"], label)
        if not key:
            continue
        row = groups.setdefault(key, {"key": key, "label": _PREFIX.sub("", label),
                                      "sources": {}, "conflicts": [], "skill": _link_skill(hero, key)})
        if is_game and "per_ten" in row:
            # A corroborated second unit can be displayed alongside its peers,
            # but the direct per-ten reading always owns the vote.
            factor = averages.get("per_ten_factor")
            if not factor or row["per_ten"] is None or not math.isclose(
                    value * factor, row["per_ten"], rel_tol=.01, abs_tol=.02):
                continue
        if kind in row and row[kind] != value:
            if kind not in row["conflicts"]:
                row["conflicts"].append(kind)
            row[kind] = None
            continue
        row[kind] = value
        row["sources"][kind] = label
        if kind == "per_ten":
            row["label"] = key if label != _PREFIX.sub("", label) else label
    kept = []
    for row in groups.values():
        if "per_game" in row:
            if "per_ten" not in row and not row["skill"] and row["key"] != "拯救玩家":
                continue
            factor = averages.get("per_ten_factor")
            if factor and "per_ten" not in row and row["per_game"] is not None:
                scaled = row["per_game"] * factor
                if math.isfinite(scaled):
                    row["per_ten_from_games"] = scaled
        kept.append(row)
        if hero["name"] == "半藏" and row["key"] == "竜消灭":
            row["label"] = "“竜”消灭"
        if row["key"].startswith(("平均", "场均")):
            row["unit_caution"] = "上游未明确均值的单位或量程，保留原值，不参与图片和对比。"
        skill = row["skill"] or {}
        if hero["name"] == "布丽吉塔" and row["key"] == "击退玩家" and not hero["role_mismatch"]:
            # Both can knock an enemy back. The career row does not distinguish them.
            row["skill_note"] = "流星飞锤、能量盾击都能击退，无法拆分。"
        dimension = "weapon" if skill.get("category") == "Weapon" else "skill"
        row["persona_tags"] = [t for t in skill.get("tags", ()) if t in relevant_tags.get(dimension, ())]
        if row.get("per_ten") == 0 and (row.get("total") or row.get("peak") or 0) > 0:
            row["rate_caution"] = "每10分钟值显示为零，另有正值记录，可能有取整或口径差异。"
        if row.get("peak") == 0 and ((row.get("total") or 0) > 0 or (row.get("per_ten") or 0) > 0):
            row["peak_caution"] = "单场峰值显示为零，另有正值记录，图片省略该峰值。"
    return sorted(kept, key=lambda r: (
        r.get("per_ten") is None, bool(r.get("rate_caution")), not bool(r["persona_tags"]),
        not bool(r["skill"]), r.get("total") is None,
    ))


def indexed_radar(raw):
    """Never silently select one of two conflicting dimensions."""
    by_axis = defaultdict(list)
    chart = raw.get("hexagon_chart")
    for dim in rows(chart.get("dimensions") if isinstance(chart, dict) else None):
        title = str(dim.get("title") or "").strip()
        if title in ("消灭", "助攻", "治疗", "伤害", "存活", "协防"):
            by_axis[title].append(dim)
    return {k: v[0] for k, v in by_axis.items() if len(v) == 1}


def radar_axes(radar):
    # These two values have their own scale. They cannot stand in for
    # per-ten-minute deaths, mitigated damage, assistance or positioning.
    output = []
    for label in ("存活", "协防"):
        dim = radar.get(label, {})
        value, median, top = (positive_or_zero(dim.get(k)) for k in ("value", "median", "top20"))
        if value is None or (value == 0 and not median and not top):
            continue
        output.append({"axis": label, "personal": value, "median": median,
                       "top20": valid_top20(top, median), "unit": "雷达原值"})
    return output


def role_radar(charts, role_hours):
    """Keep the mini-program's six role values on their own measurement scale."""
    names = {"tank": "重装", "重装": "重装", "坦克": "重装",
             "damage": "输出", "dps": "输出", "输出": "输出",
             "support": "支援", "healer": "支援", "支援": "支援", "辅助": "支援"}
    by_role = defaultdict(list)
    for raw in rows(charts):
        matches = {names.get(str(raw.get(k) or "").strip().casefold().removesuffix("英雄"))
                   for k in ("role_name", "role_id")}
        matches.discard(None)
        if len(matches) == 1:
            by_role[matches.pop()].append(raw)
    result = []
    for role in ("重装", "输出", "支援"):
        if len(by_role[role]) != 1:
            continue
        raw = by_role[role][0]
        games = positive_or_zero(raw.get("games_played"))
        if games == 0 or (games is None and role not in role_hours):
            continue
        radar, axes = indexed_radar(raw), []
        for label in ("消灭", "助攻", "伤害", "治疗", "存活", "协防"):
            dim = radar.get(label)
            if not dim:
                continue
            value, median = (positive_or_zero(dim.get(k)) for k in ("value", "median"))
            top = valid_top20(dim.get("top20"), median)
            if value is None or (value == 0 and not median and not top):
                continue
            axes.append({"axis": label, "personal": value, "median": median, "top20": top,
                         "delta_pct": relative_delta(value, median),
                         "reaches_top20": value >= top if top is not None else None})
        if not axes:
            continue
        win_rate = positive_or_zero(raw.get("win_rate"))
        result.append({"role": role, "role_id": str(raw.get("role_id") or ""),
                       "games": int(games) if games and games.is_integer() else None,
                       "win_rate": win_rate if win_rate is not None and win_rate <= 100 else None,
                       "kda": positive_or_zero(raw.get("kda")), "unit": "职责雷达原值",
                       "source": "mini_program_role_hexagon", "axes": axes})
    return sorted(result, key=lambda r: -role_hours.get(r["role"], 0))


def valid_top20(value, median):
    value = positive_or_zero(value)
    if value and (median is None or value >= median):
        return value
    return None


def relative_delta(personal, base):
    if personal is None or base is None or base <= 0:
        return None
    delta = (personal / base - 1) * 100
    return round(delta, 2) if math.isfinite(delta) else None
