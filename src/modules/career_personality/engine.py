"""Explainable game-preference summaries from a single mode and reporting period.

Style scores describe a hero pool and deliberately do not measure psychology,
player strength, or actual teamwork. No network requests or credential storage.
"""
from __future__ import annotations

from copy import deepcopy
import math

from .averages import sample_info
from .combat import MIN_GAP, MIN_HOURS, analyze_combat, finalize_persona, pool_depth, tool_coverage
from .persona import build_persona
from .specialties import (
    basic_record, collect_specialties, indexed_radar, objective_times, radar_axes, relative_delta,
    role_radar, valid_top20,
)


ROLE_NAMES = {"Tank": "重装", "Damage": "输出", "Support": "支援",
              "tank": "重装", "dps": "输出", "healer": "支援", "support": "支援", "damage": "输出",
              "重装": "重装", "输出": "输出", "支援": "支援"}
MODE_NAMES = {"quick": "快速比赛", "competitive": "竞技比赛",
              "stadium_quick": "角斗领域快速", "stadium_competitive": "角斗领域竞技"}
AXES = {"伤害": "对英雄伤害量", "消灭": "消灭", "助攻": "助攻", "治疗": "治疗量"}


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(str(value).replace(",", "").strip())
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _pct(part, total):
    return round(part / total * 100, 2) if total > 0 else None


def _complete(dimension):
    return (dimension["eligible_hours"] > 0
            and math.isclose(dimension["covered_hours"], dimension["eligible_hours"], rel_tol=0, abs_tol=1e-9))


def _weighted(heroes, key, categories=None, role=None):
    eligible = [hero for hero in heroes if role is None or hero["role"] == role]
    denominator = sum(hero["hours"] for hero in eligible)
    totals = {name: 0.0 for name in categories} if categories else 0.0
    contributions = []
    for hero in eligible:
        value = hero["style"].get(key)
        if categories:
            if not isinstance(value, dict):
                continue
            parsed = {name: _number(value.get(name)) for name in categories}
            if any(v is None or not 0 <= v <= 1 for v in parsed.values()):
                continue
            if not math.isclose(sum(parsed.values()), 1.0, abs_tol=1e-6):
                continue
            contribution = {name: hero["hours"] * parsed[name] for name in categories}
            for name in categories:
                totals[name] += contribution[name]
            value = parsed
        else:
            value = _number(value)
            if value is None or not 0 <= value <= 1:
                continue
            contribution = hero["hours"] * value
            totals += contribution
        contributions.append({"hero": hero["name"], "hours": hero["hours"],
                              "tag": deepcopy(value), "weighted_hours": contribution})
    covered = sum(row["hours"] for row in contributions)
    value = ({name: _pct(value, covered) for name, value in totals.items()}
             if categories else _pct(totals, covered))
    return {"value": value, "eligible_hours": denominator, "covered_hours": covered,
            "coverage_pct": _pct(covered, denominator), "contributions": contributions}


def _distribution(heroes, field, total):
    hours = {}
    for hero in heroes:
        if hero.get(field):
            hours[hero[field]] = hours.get(hero[field], 0) + hero["hours"]
    covered = sum(hours.values())
    return {"hours": hours, "pct_of_total": {key: _pct(value, total) for key, value in hours.items()},
            "eligible_hours": total, "covered_hours": covered, "coverage_pct": _pct(covered, total)}


def _statistics(raw, hero, axes):
    """A radar median is usable only after its value matches the per-ten row."""
    per_ten = {}
    for item in _rows(raw.get("summary")):
        name = str(item.get("item_name") or "").strip()
        explicit_per_ten = name.startswith(("每10分钟", "每十分钟"))
        kind = str(item.get("item_type") or "")
        if kind in ("2", "4") or (kind != "3" and not explicit_per_ten):
            continue
        name = name.removeprefix("每10分钟").removeprefix("每十分钟")
        # A percentage, elapsed duration, or per-match unit cannot be a count/rate.
        unit = str(item.get("item_unit") or "").strip()
        if unit not in ("", "次", "人", "点", "每10分钟", "次/10分钟", "伤害/10分钟", "治疗/10分钟"):
            continue
        if name in AXES.values() or name in {"阵亡", "单独消灭", "最后一击"}:
            value = _number(item.get("item_value"))
            if name in per_ten and per_ten[name] != value:
                per_ten[name] = None
            else:
                per_ten[name] = value
    result = []
    for axis, label in AXES.items():
        dimension = axes.get(axis, {})
        if label not in per_ten and not dimension:
            continue
        personal = per_ten.get(label)
        chart_value = _number(dimension.get("value"))
        median = _number(dimension.get("median"))
        consistent = (personal is not None and personal >= 0 and chart_value is not None
                      and chart_value >= 0 and math.isclose(personal, chart_value, rel_tol=0, abs_tol=0.011))
        reference = median if consistent and median is not None and median >= 0 else None
        delta = relative_delta(personal, reference)
        top = valid_top20(dimension.get("top20"), reference) if consistent else None
        status = ("comparable" if delta is not None else "zero_reference" if reference == 0
                  else "missing_per_ten_value" if personal is None else "unverified_reference")
        result.append({"hero": hero["name"], "hero_id": hero["hero_id"], "metric": "每10分钟" + axis,
                       "axis": axis, "unit": "伤害/10分钟" if axis == "伤害" else "治疗/10分钟" if axis == "治疗" else "次/10分钟",
                       "personal": personal if personal is not None and personal >= 0 else None,
                       "reference": reference, "reference_kind": "小程序同英雄、同模式、生涯中位数" if reference is not None else None,
                       "reference_is_demo": False, "same_scope": consistent and reference is not None,
                       "status": status, "relative_to_reference_pct": delta, "top20": top,
                       "reaches_top20": chart_value >= top if top is not None else None,
                       "display_delta": f"{delta:+.0f}%" if delta is not None else None})
    for label in ("阵亡", "单独消灭", "最后一击"):
        personal = per_ten.get(label)
        if personal is not None and personal >= 0:
            result.append({"hero": hero["name"], "hero_id": hero["hero_id"], "metric": "每10分钟" + label,
                           "axis": label, "unit": "次/10分钟", "personal": personal,
                           "reference": None, "reference_kind": None, "reference_is_demo": False,
                           "same_scope": False, "status": "no_benchmark", "relative_to_reference_pct": None,
                           "display_delta": None})
    return result


def _overlay(statistics, heroes, total):
    by_name = {hero["name"]: hero for hero in heroes}
    comparison_heroes = list(dict.fromkeys(row["hero"] for row in statistics
                                        if row["relative_to_reference_pct"] is not None))
    tags, evidence = [], []
    for name in comparison_heroes:
        if by_name[name]["hours"] < MIN_HOURS or by_name[name]["role_mismatch"]:
            continue
        measured = {row["axis"]: row for row in statistics if row["hero"] == name
                    and row["relative_to_reference_pct"] is not None}
        for axes, label in ((("伤害", "消灭"), "火力活跃"), (("治疗", "助攻"), "支援活跃")):
            if label == "支援活跃" and by_name[name]["role"] != "支援":
                # Tank/damage healing may be self-healing, not support to teammates.
                continue
            selected = [measured.get(axis) for axis in axes]
            if all(row is not None and row["personal"] * 100 >= row["reference"] * (100 + MIN_GAP)
                   for row in selected):
                tags.append({"hero": name, "label": label, "hours": by_name[name]["hours"]})
                evidence.extend(deepcopy(selected))
    covered = sum(by_name[name]["hours"] for name in comparison_heroes)
    return {"tags": tags, "heroes": comparison_heroes, "coverage_hours": covered,
            "coverage_pct": _pct(covered, total), "evidence": evidence,
            "rule": "同英雄每10分钟伤害与消灭均比中位数高至少10%；支援英雄也检查治疗与助攻。该英雄需有至少5小时。",
            "rule_note": "10%和5小时均为启发式展示阈值，不是经过验证的实力分档。",
            "scope_note": "单项标签供查阅，主称号由符合条件的多项实战表现和英雄池共同判定。",
            "reference_note": "参考为小程序返回的中位数；样本覆盖范围与段位构成未披露。"}


def analyze_career(heroes_raw, player, mode, *, catalog=None, notes=None, focus=None, role_charts=None,
                   season_id=None):
    """The caller supplies either lifetime records or one verified Dashen season."""
    if mode not in MODE_NAMES:
        raise ValueError("Unsupported career-personality mode")
    seasonal = season_id is not None
    if catalog is None:
        from .tags import load_catalog
        catalog = load_catalog()
    tag_map = catalog.get("heroes", {})
    lookup = {str(key).casefold(): value for key, value in tag_map.items()}
    for name, tag in tag_map.items():
        for key in [tag.get("hero_id"), tag.get("config_guid"), tag.get("slug"), *tag.get("aliases", [])]:
            if key:
                lookup[str(key).casefold()] = tag
    report_notes = list(notes or [])
    heroes, raw_by_name, excluded, seen = [], {}, [], set()
    input_issues = not isinstance(heroes_raw, list)
    if isinstance(heroes_raw, list) and len(_rows(heroes_raw)) != len(heroes_raw):
        input_issues = True
        excluded.append({"hero": None, "hero_id": None, "reason": "invalid_hero_rows"})
    for raw in _rows(heroes_raw):
        hero_id = str(raw.get("hero_id") or "").strip()
        raw_name = str(raw.get("hero_name") or hero_id).strip()
        tag = lookup.get(raw_name.casefold(), lookup.get(hero_id.casefold(), {}))
        name = str(tag.get("name") or raw_name)
        time_rows = [row for row in _rows(raw.get("simple_summary")) if row.get("item_name") == "游戏时间"]
        hours = _number(time_rows[0].get("item_value")) if time_rows else None
        unit = str(time_rows[0].get("item_unit") or "") if time_rows else ""
        if not name or hours is None or hours <= 0 or unit not in ("", "小时", "h", "H", "hour", "hours"):
            excluded.append({"hero": name, "hero_id": hero_id, "reason": "missing_or_nonpositive_hours" if not unit or unit in ("小时", "h", "H", "hour", "hours") else "unsupported_time_unit"})
            if not name or hours is None or hours < 0 or unit not in ("", "小时", "h", "H", "hour", "hours"):
                input_issues = True
            continue
        if name in seen:
            input_issues = True
            excluded.append({"hero": name, "hero_id": hero_id, "reason": "duplicate_record"})
            continue
        seen.add(name)
        source_role = str(raw.get("hero_role_type") or "")
        role = ROLE_NAMES.get(source_role)
        if not role and tag.get("role"):
            role = tag["role"]
            report_notes.append(f"{name}未返回可识别职责，职责暂按当前英雄配置补充。")
        mismatch = bool(role and tag.get("role") and role != tag["role"])
        if mismatch:
            report_notes.append(f"{name}的上游统计职责为{role}，当前标签配置为{tag['role']}；职责时长保留上游口径。")
        entry = {"name": name, "hero_id": hero_id, "hours": hours, "role": role,
                 "subrole": tag.get("subrole"), "role_mismatch": mismatch,
                 "source_role_type": source_role, "tag_role": tag.get("role"),
                 "tags": list(tag.get("labels", [])), "style": deepcopy(tag),
                 "icon_url": str(raw.get("icon_url") or ""), "tagged": bool(tag)}
        heroes.append(entry)
        raw_by_name[name] = raw
    heroes.sort(key=lambda hero: (-hero["hours"], hero["name"]))
    total = math.fsum(hero["hours"] for hero in heroes)
    for hero in heroes:
        hero["percent_of_total"] = _pct(hero["hours"], total)
    dimensions = {"weapon": _weighted(heroes, "weapon", ["长枪", "短枪", "其他"], "输出"),
                  "tactics": _weighted(heroes, "tactics", ["放狗", "地推", "消耗"])}
    dimensions.update({key: _weighted(heroes, key) for key in ("mobility", "flank", "independence", "team_utility")})
    dimensions["roles"] = _distribution(heroes, "role", total)
    dimensions["subroles"] = _distribution(heroes, "subrole", total)
    top_one = _pct(heroes[0]["hours"], total) if heroes else None
    top_three_hours = sum(hero["hours"] for hero in heroes[:3])
    top_three = _pct(top_three_hours, total)
    pool = "暂无分布" if not total else "本命专精" if top_one >= 50 else "三核轮转" if top_three >= 70 else "广谱英雄池"
    dimensions["concentration"] = {"title": pool, "top_one_pct": top_one,
                                   "top_one_hero": heroes[0]["name"] if heroes else None,
                                   "top_three_hours": top_three_hours, "top_three_pct": top_three,
                                   "heroes": [hero["name"] for hero in heroes[:3]]}
    dimensions["concentration"].update(pool_depth(heroes, total))
    dimensions["mechanics"] = tool_coverage(heroes, total)
    if any(not hero["tagged"] for hero in heroes):
        report_notes.append("存在未标注英雄；它们保留在总时长中，各维度单独展示标签覆盖率。")
    if input_issues:
        report_notes.append("部分英雄记录缺失、重复或格式异常，未纳入累计；请核实上游数据后再生成组合称号。")
    if seasonal:
        report_notes.extend([
            "本赛季按所选预设职责模式的出场秒数汇总，每位英雄按一类机制计入一次。",
            "技能标签表示英雄具备的工具。实战取本赛季每 10 分钟和场均特色记录，同一项优先用每 10 分钟值。",
        ])
    else:
        report_notes.extend([
            "时长为小程序取整小时；零小时可能仍有少量游玩记录，本报告只按返回的正时长计算。",
            "当前英雄标签用于解释生涯累计偏好，不能还原历史版本中的英雄机制与阵容。",
            "小程序中位数和前20%线与同英雄、同模式的每10分钟个人值核对。存活和协防单独使用雷达原值。",
        ])
    report_notes.extend([
        "打法构成是英雄标签按时长加权；机动、侧翼、自主和协同工具分不代表实际打法或玩家排名。",
        "当前标签按常规英雄机制维护；角斗领域的强化组合可能改变实际打法。" if mode.startswith("stadium") else "长短枪仅在输出英雄内计算，飞行物、光束与近战等归其他。",
        "个人同职责均值按其他同职责英雄的时长加权，每项至少需5小时。英雄技能的实际施放频率无法由时长推断。",
        "描述游戏偏好，不推断现实性格；团队与独狼需要对局层面的配合证据。"])
    identity = ({key: player[key] for key in ("display_name", "bnet_id") if key in player}
                if isinstance(player, dict) else {"display_name": str(player)})
    complete = not input_issues and all(
        _complete(dimensions[key]) for key in ("tactics", "mobility", "flank", "roles")
    )
    persona = build_persona(heroes, total, pool, complete=complete, seasonal=seasonal)
    relevant_tags = {a["key"]: a["matched_tags"] for a in persona["evidence"]}
    statistics = []
    for hero in heroes:
        raw = raw_by_name[hero["name"]]
        radar = {} if seasonal else indexed_radar(raw)
        hero["record"] = basic_record(raw)
        hero["objective_seconds"] = objective_times(raw)
        averages = raw.get("season_averages") if seasonal else None
        if averages:
            hero["per_game_totals"] = averages["totals"]
        hero["specialties"] = collect_specialties(raw, hero, relevant_tags, averages=averages)
        hero["radar_axes"] = radar_axes(radar)
        statistics.extend(_statistics(raw, hero, radar))
    combat = analyze_combat(heroes, statistics, persona, total, focus=focus, seasonal=seasonal)
    combat["role_radar"] = [] if seasonal else role_radar(role_charts, dimensions["roles"]["hours"])
    combat["sample"] = sample_info()
    result = {"ok": True, "schema_version": 1, "is_demo": False, "data_source": "mini_program",
            "scope": "total", "mode": mode, "mode_label": MODE_NAMES[mode],
            "player": identity, "display_name": identity.get("display_name") or "玩家",
            "tag_version": catalog.get("version", "unknown"), "catalog_hero_count": len(tag_map),
            "time_unit": "取整小时", "total_hours": total, "hero_count": len(heroes),
            "heroes": heroes, "persona": persona, "combat": combat,
            "dimensions": dimensions, "statistics": statistics,
            "data_overlay": _overlay(statistics, heroes, total),
            "team_vs_solo": {"value": None, "status": "证据不足",
                             "explanation": "自主与协同工具偏好可以并存；累计数据无法识别实际集火、保护时机或脱离团队行为。"},
            "excluded": excluded, "notes": list(dict.fromkeys(report_notes))}
    if seasonal:
        result.update(scope="season", season_id=season_id, data_source="dashen", time_unit="小时",
                      mode_label=f"S{season_id} · {MODE_NAMES[mode]}",
                      source_scope={"mode": mode, "season_id": season_id, "queue": "presets",
                                    "time_precision": "seconds"})
        combat["sample"]["status"] = "different_scope"
        result["data_overlay"].update(status="different_scope", rule=None, rule_note=None,
                                      scope_note="赛季卡按全英雄时长和本赛季实战判定。",
                                      reference_note="没有同赛季、同模式的同英雄中位数。")
    finalize_persona(result)
    return result
