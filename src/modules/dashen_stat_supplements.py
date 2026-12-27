"""Missing Dashen hero attributes confirmed against .062 stats in build 156318."""

# statMap supplies these derived values as count (or damage) / seconds.
# Only match data needs conversion. Season statPerTenMinCount is already scaled.
_PER_SECOND_STATS = {
    # Hanzo's numerator is 603482350067647041 (竜), despite the game's 斩 label.
    "603482350067647691": ("207165582859042821", "半藏", "每10分钟“竜”消灭", "603482350067647041"),
    "603482350067649973": ("207165582859043626", "弗蕾娅", "每10分钟流星索伤害量", "603482350067649971"),
    "603482350067650145": ("207165582859043954", "斩仇", "每10分钟锋锐剑气消灭", "603482350067650143"),
    "603482350067650154": ("207165582859043954", "斩仇", "每10分钟斩地巨剑消灭", "603482350067650152"),
    "603482350067650161": ("207165582859043954", "斩仇", "每10分钟暴击", "603482350067650157"),
    "603482350067650231": ("207165582859044061", "安燃", "每10分钟点燃敌人", "603482350067650229"),
}


def is_per_second_stat(value_guid: object) -> bool:
    return str(value_guid) in _PER_SECOND_STATS


def match_total_guid(value_guid: str) -> str:
    """Resolve a derived rate to its single-match total for highlight cards."""
    stat = _PER_SECOND_STATS.get(value_guid)
    return stat[3] if stat else value_guid


def supplement_hero_attrs(config: dict) -> dict:
    """Keep upstream entries authoritative and leave the remote cache untouched."""
    rows = config.get("heroAttrList")
    if not isinstance(rows, list):
        return config
    present = {(str(row.get("heroGuid")), str(row.get("valueGuid")))
               for row in rows if isinstance(row, dict)}
    missing = [
        dict(heroGuid=hero, heroName=name, valueGuid=key, valueText=label, valueType="特色数据")
        for key, (hero, name, label, _) in _PER_SECOND_STATS.items()
        if (hero, key) not in present
    ]
    return {**config, "heroAttrList": rows + missing} if missing else config
