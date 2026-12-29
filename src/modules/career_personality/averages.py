"""Optional anonymous means from precomputed per-hero stat summaries only."""
from __future__ import annotations

import asyncio
from collections import defaultdict
import sqlite3

from .combat import finalize_persona
from .specialties import clean_label, positive_or_zero, relative_delta

CORE_IDS = {
    "消灭": "603482350067646495", "助攻": "603482350067648392", "阵亡": "603482350067646506",
    "伤害": "603482350067647671", "治疗": "603482350067646913", "单独消灭": "603482350067646509",
    "最后一击": "603482350067646507",
}
MIN_COMPARE = 5
DURATION_ID = "603482350067646497"  # 累计游戏时间 is recorded in seconds, unscaled.
MIN_TYPICAL_SECONDS = 180
SAMPLE_SCOPE = "本地同英雄匿名记录的算术均值，混合模式、赛季和段位。样本数为记录条数。"


def sample_info():
    return {"status": "not_requested", "scope": SAMPLE_SCOPE, "min_compare": MIN_COMPARE,
            "min_hero_median_seconds": MIN_TYPICAL_SECONDS}


def skill_contrast(hero):
    """The largest measured difference, with both sides and sample size attached."""
    eligible = [r for r in hero["specialties"]
                if (r.get("sample_mean") or {}).get("delta_pct") is not None]
    if not eligible:
        return None
    row = max(eligible, key=lambda r: (abs(r["sample_mean"]["delta_pct"]), r["sample_mean"]["sample_count"]))
    sample = row["sample_mean"]
    return {"label": row["label"], "skill": row["skill"], "personal": row["per_ten"],
            "sample_mean": sample["value"], "sample_count": sample["sample_count"],
            "delta_pct": sample["delta_pct"], "difference": round(row["per_ten"] - sample["value"], 3),
            "compared_count": len(eligible)}


def _skill_examples(data):
    """One high-coverage example per unfeatured hero, not the most extreme gap."""
    if data["combat"]["pinned"]:
        return []
    examples = []
    for hero in data["heroes"]:
        if hero["name"] in data["combat"]["featured"]:
            continue
        eligible = [r for r in hero["specialties"]
                    if (r.get("sample_mean") or {}).get("delta_pct") is not None]
        if eligible:
            row = max(eligible, key=lambda r: r["sample_mean"]["sample_count"])
            examples.append({"hero": hero["name"], "hours": hero["hours"], "label": row["label"],
                             "per_ten": row["per_ten"], "sample_mean": row["sample_mean"]})
    return sorted(examples, key=lambda r: -r["sample_mean"]["sample_count"])[:3]


def _index(config):
    labels = defaultdict(set)
    for item in config.get("heroAttrList", ()):
        if not isinstance(item, dict) or item.get("valueType") != "特色数据":
            continue
        name = str(item.get("heroName") or "")
        label = clean_label(name, str(item.get("valueText") or ""))
        guid, stat = str(item.get("heroGuid") or ""), str(item.get("valueGuid") or "")
        if guid and stat and label and not any(token in label for token in ("率", "占比", "平均", "时间")):
            labels[guid, label].add(stat)
    # A name can denote two distinct GUIDs. Never silently choose the first.
    return {k: next(iter(v)) for k, v in labels.items() if len(v) == 1}


def _load(heroes, statistics, db=None, config=None, decision=None):
    if db is None:
        from ...db.match_stats import IDPoolDB
        db = IDPoolDB()
    if config is None:
        from ..query_tool import read_query_tool
        config = read_query_tool(default={})
    mapping = _index(config)
    summaries = db.get_hero_stat_means(
        [h["style"].get("hero_id") for h in heroes if h["tagged"] and not h["role_mismatch"]])
    results = _match(heroes, statistics, mapping, summaries)
    if decision is not None:
        # A pinned detail may contain one extra hero's measurements. Resolve the
        # unpinned voters from the same database snapshot.
        results.extend(_match(decision["heroes"], decision["statistics"], mapping, summaries))
    return results


def _match(heroes, statistics, mapping, summaries):
    general = defaultdict(list)
    for row in statistics:
        if row["axis"] in CORE_IDS and row["personal"] is not None:
            general[row["hero"]].append((CORE_IDS[row["axis"]], row["personal"], row))
    results = []
    for hero in heroes:
        guid = hero["style"].get("hero_id")
        if not guid or hero["role_mismatch"]:
            continue
        # We have marginal summaries, not matched per-game data. Screen the
        # whole hero's reference pool before trusting per-ten extrapolations.
        durations = summaries.get((guid, DURATION_ID)) or {}
        time_n = positive_or_zero(durations.get("count"))
        typical = (positive_or_zero(durations.get("median"))
                   if time_n and time_n.is_integer() and time_n >= 2 else None)
        targets = general[hero["name"]]
        for row in hero["specialties"]:
            stat = mapping.get((guid, row["key"]))
            if stat and row.get("per_ten") is not None and not row.get("rate_caution"):
                targets.append((stat, row["per_ten"], row))
        if not targets:
            continue
        for stat, value, row in targets:
            summary = summaries.get((guid, stat))
            if not summary:
                continue
            n = positive_or_zero(summary.get("count"))
            mean = positive_or_zero(summary.get("avg"))
            if not n or not n.is_integer() or (n >= 2 and mean is None):
                continue
            # Do not reproduce single observation values from sparse summaries.
            status = ("single" if n < 2 else "unknown_duration" if typical is None
                      else "short_duration" if typical < MIN_TYPICAL_SECONDS else "small" if n < MIN_COMPARE
                      else "zero_mean" if mean == 0 else "comparable")
            delta = relative_delta(value, mean) if status == "comparable" else None
            show = status in ("small", "zero_mean", "comparable")
            results.append((row, {"hero_guid": guid, "stat_guid": stat, "sample_count": int(n),
                                  "value": mean if show else None, "status": status,
                                  "hero_median_seconds": typical,
                                  "delta_pct": delta, "source": "comp_data_summary"}))
    return results


async def attach_means(data, *, db=None, config=None, enabled=None, decision=None):
    """Keep optional DB access outside pure analysis and off the event loop."""
    info = data["combat"]["sample"]
    refresh = bool(info.get("specialty_compared"))
    info.update(means=0, compared=0, specialty_compared=0, examples=[])
    for row in data["statistics"]:
        row.pop("sample_mean", None)
    for hero in data["heroes"]:
        hero["skill_contrast"] = None
        for row in hero["specialties"]:
            row.pop("sample_mean", None)
    if refresh:
        finalize_persona(data)
    if data.get("is_demo"):
        info["status"] = "demo"
        return
    if data["mode"].startswith("stadium"):
        info["status"] = "different_mode"
        return
    if enabled is None:
        try:
            from ....config import is_database_write_enabled
        except ImportError:
            from config import is_database_write_enabled
        enabled = is_database_write_enabled()
    if not enabled:
        info["status"] = "disabled"
        return
    if not any(r["personal"] is not None for r in data["statistics"]) and not any(
            r.get("per_ten") is not None and not r.get("rate_caution")
            for h in data["heroes"] for r in h["specialties"]):
        info["status"] = "no_metrics"
        return
    try:
        results = await asyncio.wait_for(asyncio.to_thread(_load, data["heroes"], data["statistics"],
                                                          db, config, decision), timeout=3)
    except (TimeoutError, OSError, RuntimeError, KeyError, TypeError, ValueError, AttributeError, sqlite3.Error):
        # An unavailable optional comparison must not hide the player's own career.
        info["status"] = "unavailable"
        return
    for row, mean in results:
        row["sample_mean"] = mean
    for hero in data["heroes"]:
        hero["skill_contrast"] = skill_contrast(hero)
    if any(h["skill_contrast"] for h in data["heroes"]):
        finalize_persona(decision if decision is not None else data)
    means = [r["sample_mean"] for r in data["statistics"] if "sample_mean" in r]
    means.extend(r["sample_mean"] for h in data["heroes"] for r in h["specialties"] if "sample_mean" in r)
    info.update(status=("available" if any(m["value"] is not None for m in means)
                        else "suppressed" if means else "missing"),
                examples=_skill_examples(data),
                specialty_compared=sum((h["skill_contrast"] or {}).get("compared_count", 0) for h in data["heroes"]),
                compared=sum(m["delta_pct"] is not None for m in means),
                means=sum(m["value"] is not None for m in means))
