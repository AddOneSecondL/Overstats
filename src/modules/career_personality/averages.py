"""Optional anonymous means from precomputed per-hero stat summaries only."""
from __future__ import annotations

import asyncio
from collections import defaultdict

from .specialties import clean_label, positive_or_zero, relative_delta

CORE_IDS = {
    "消灭": "603482350067646495", "助攻": "603482350067648392", "阵亡": "603482350067646506",
    "伤害": "603482350067647671", "治疗": "603482350067646913", "单独消灭": "603482350067646509",
    "最后一击": "603482350067646507",
}
MIN_COMPARE = 5
SAMPLE_SCOPE = "本地同英雄匿名记录的算术均值，混合模式、赛季和段位。样本数为记录条数。"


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


def _load(heroes, statistics, db=None, config=None):
    if db is None:
        from ...db.match_stats import IDPoolDB
        db = IDPoolDB()
    if config is None:
        from ..query_tool import read_query_tool
        config = read_query_tool(default={})
    mapping = _index(config)
    general = defaultdict(list)
    for row in statistics:
        if row["axis"] in CORE_IDS and row["personal"] is not None:
            general[row["hero"]].append((CORE_IDS[row["axis"]], row["personal"], row))
    results = []
    summaries = db.get_hero_stat_means(
        [h["style"].get("hero_id") for h in heroes if h["tagged"] and not h["role_mismatch"]])
    for hero in heroes:
        guid = hero["style"].get("hero_id")
        if not guid or hero["role_mismatch"]:
            continue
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
            status = ("single" if n < 2 else "small" if n < MIN_COMPARE
                      else "zero_mean" if mean == 0 else "comparable")
            delta = relative_delta(value, mean) if status == "comparable" else None
            results.append((row, {"hero_guid": guid, "stat_guid": stat, "sample_count": int(n),
                                  "value": mean if n >= 2 else None, "status": status,
                                  "delta_pct": delta, "source": "comp_data_summary"}))
    return results


async def attach_means(data, *, db=None, config=None, enabled=None):
    """Keep optional DB access outside pure analysis and off the event loop."""
    info = data["combat"]["sample"]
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
    if not data["statistics"] and not any(h["specialties"] for h in data["heroes"]):
        info["status"] = "no_metrics"
        return
    try:
        results = await asyncio.wait_for(asyncio.to_thread(_load, data["heroes"], data["statistics"],
                                                          db, config), timeout=3)
    except Exception:
        # An unavailable optional comparison must not hide the player's own career.
        info["status"] = "unavailable"
        return
    for row, mean in results:
        row["sample_mean"] = mean
    info.update(status="available" if results else "missing",
                compared=sum(m["delta_pct"] is not None for _, m in results),
                means=sum(m["value"] is not None for _, m in results))
