from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable

from ..dashen_summary.runtime.season_panels import number


QUEUE_LABELS = {"quick": "快速", "competitive": "竞技"}
HERO_ROLES = {
    "tank": "Tank", "dps": "Damage", "damage": "Damage", "offense": "Damage",
    "healer": "Support", "support": "Support",
}


@dataclass(frozen=True)
class MatchUsage:
    map_ref: str
    map_name: str
    queue: str
    stadium: bool
    result: int | None
    heroes: frozenset[str]
    has_hero_detail: bool


def match_result(value) -> int | None:
    return {1: 1, 0: 0, -1: -1, 2: -1}.get(number(value))


def used_heroes(container: dict) -> set[str]:
    heroes = set()
    for row in container.get("heroList") or ():
        if not isinstance(row, dict):
            continue
        seconds = number(row.get("userTimeSec"))
        hero = row.get("heroGuid") or row.get("heroId")
        if hero and (seconds is None or seconds > 0):
            heroes.add(str(hero))
    return heroes


def _stats(counts: Counter) -> dict:
    wins, losses, draws = counts[1], counts[-1], counts[0]
    completed = wins + losses + draws
    return {
        "match_count": counts.total(),
        "wins": wins, "losses": losses, "draws": draws,
        "unknown_results": counts[None],
        "win_rate": 100 * wins / completed if completed else None,
    }


def _index(rows, fields):
    return {
        str(row[field]).casefold(): row
        for row in rows if isinstance(row, dict)
        for field in fields if row.get(field)
    }


def build_map_treemap(usage: Iterable[MatchUsage], config: dict) -> dict:
    maps_by_ref = _index(config.get("mapList") or [], ("guid", "id"))
    map_artwork = {
        (row.get("mode"), row.get("name")): row["icon"]
        for row in maps_by_ref.values() if row.get("icon")
    }
    heroes_by_ref = _index(config.get("heroList") or [], ("heroGuid", "id", "guid"))
    mode_counts = defaultdict(Counter)
    queue_counts = defaultdict(Counter)
    maps = {}
    total = Counter()

    for game in usage:
        map_info = maps_by_ref.get(game.map_ref.casefold(), {})
        name = map_info.get("name") or game.map_name or (f"地图 {game.map_ref}" if game.map_ref else "未知地图")
        mode = map_info.get("mode") or ("角斗领域" if game.stadium else "未知玩法")
        # The catalog uses different GUIDs for some lighting and event variants.
        entry = maps.setdefault((mode, name), {
            "name": name, "mode": mode, "icon_url": "", "map_guids": set(),
            "results": Counter(), "queues": defaultdict(Counter),
            "heroes": defaultdict(Counter), "hero_detail_match_count": 0,
        })
        entry["icon_url"] = entry["icon_url"] or map_info.get("icon") or map_artwork.get((mode, name), "")
        map_guid = map_info.get("guid") or game.map_ref
        if map_guid:
            entry["map_guids"].add(str(map_guid))
        entry["hero_detail_match_count"] += game.has_hero_detail
        entry["results"][game.result] += 1
        entry["queues"][game.queue][game.result] += 1
        queue_counts[game.queue][game.result] += 1
        mode_counts[mode][game.result] += 1
        total[game.result] += 1

        # A hero can appear in both the list and detail, or multiple Stadium rounds.
        canonical_heroes = {str(heroes_by_ref.get(ref.casefold(), {}).get("heroGuid") or ref) for ref in game.heroes}
        for hero in canonical_heroes:
            entry["heroes"][hero][game.result] += 1

    total_matches = total.total()
    map_rows = []
    for entry in maps.values():
        results = entry["results"]
        heroes = []
        for hero, counts in sorted(entry["heroes"].items(), key=lambda pair: (-pair[1].total(), pair[0])):
            info = heroes_by_ref.get(hero.casefold(), {})
            heroes.append({
                "hero_guid": hero, "name": info.get("name") or "未知英雄",
                "role": HERO_ROLES.get(str(info.get("roleType") or "").casefold(), "Unknown"),
                "icon_url": info.get("smallIconUrl") or info.get("icon") or info.get("ddHeroIcon") or "",
                **_stats(counts),
            })
        map_rows.append({
            "name": entry["name"], "mode": entry["mode"], "icon_url": entry["icon_url"],
            "map_guids": sorted(entry["map_guids"]),
            **_stats(results), "pick_rate": 100 * results.total() / total_matches,
            "queues": {queue: _stats(entry["queues"][queue]) for queue in QUEUE_LABELS},
            "hero_detail_match_count": entry["hero_detail_match_count"], "heroes": heroes,
        })
    map_rows.sort(key=lambda row: (-row["match_count"], row["name"], row["mode"]))

    return {
        **_stats(total),
        "queues": {queue: _stats(queue_counts[queue]) for queue in QUEUE_LABELS},
        "map_modes": [
            {"name": mode, **_stats(counts), "pick_rate": 100 * counts.total() / total_matches}
            for mode, counts in sorted(mode_counts.items(), key=lambda pair: (-pair[1].total(), pair[0]))
        ],
        "maps": map_rows,
        "hero_detail_match_count": sum(row["hero_detail_match_count"] for row in map_rows),
    }
