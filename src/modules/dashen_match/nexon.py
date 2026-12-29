"""Nexon Team Builder, Korean competitive queue, all tiers."""
import asyncio
import json
import logging
import math
import os
import time
from itertools import combinations, product
from pathlib import Path
from statistics import fmean
from tempfile import NamedTemporaryFile

from curl_cffi.requests import AsyncSession
from .enhanced_render import match_performance
from .render import _find_map, _load_ow_config, _resolve_player_hero

_CACHE_DIR = Path(__file__).resolve().parents[3] / "cache" / "nexon"
_cache = {}


def _store(path, rows):
    # Multiple workers can refresh a map at once. Publish only complete files.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(json.dumps(rows, ensure_ascii=False).encode("utf8"))
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


_METRICS = ("kills", "damage", "healB", "assists", "deaths")


async def _rows(client, resource, map_id="all"):
    key = (resource, map_id)
    path = _CACHE_DIR / f"{resource}-{map_id}.json"
    timestamp, previous = _cache.get(key, (0, None))
    if previous is None:
        try:
            timestamp = path.stat().st_mtime
            previous = json.loads(path.read_bytes())
            if not isinstance(previous, list):
                previous = None
            else:
                _cache[key] = timestamp, previous
        except (OSError, ValueError):
            pass
    age = time.time() - timestamp
    if previous and age < 3600:
        return previous
    try:
        response = await client.get(
            f"https://overwatch-api.nexon.com/Labs/{resource}",
            params={"queueType": 2, "tier": 0, "map": map_id},
        )
        response.raise_for_status()
        rows = response.json()["data"]["list"]
        if not rows or not isinstance(rows, list):
            raise ValueError("Empty Nexon statistics")
    except Exception:
        if previous and age < 86400:
            return previous
        raise
    _cache[key] = time.time(), rows
    try:
        await asyncio.to_thread(_store, path, rows)
    except OSError:
        logging.getLogger("overstats").debug("Nexon disk cache unavailable")
    return rows


def evaluate(teams, catalog, heroes, pairs, mapped, competitive):
    base = {int(h["heroHex"], 16): h for h in heroes}
    pool = {int(h["heroHex"], 16): h for h in mapped or heroes if h["nEff"] > 0}
    ally, enemy = teams
    if not pool.keys() >= set(ally + enemy):
        if mapped:
            return evaluate(teams, catalog, heroes, pairs, None, competitive)
        return None

    effects = {}
    for row in pairs:
        a, b = int(row["h1Hex"], 16), int(row["h2Hex"], 16)
        weight, relation = row["w"], row["rel"]
        if weight <= 0:
            continue
        # Shrink small samples towards an even matchup.
        value = (100 * row["h1Win"] / weight - 50) * (weight / (weight + 200) if weight < 200 else 1)
        effects[relation, a, b] = value
        effects[relation, b, a] = -value if relation == 2 else value

    def map_bonus(key):
        h, ref = pool[key], base.get(key)
        if not mapped or h["nEff"] < 30 or not ref or not ref["wrW"] or not h["wrW"]:
            return 0
        return 100 * (h["wrWin"] / h["wrW"] - ref["wrWin"] / ref["wrW"])

    def synergy(team):
        if len(team) < 2:
            return 0
        return fmean(effects.get((1, a, b), 0) for a, b in combinations(team, 2))

    def counter(team, opponents):
        return fmean(effects.get((2, a, b), 0) for a, b in product(team, opponents))

    coverage = .45 + .55 * (len(ally) + len(enemy)) / 10

    def predict(team):
        factors = (counter(team, enemy), synergy(team) - synergy(enemy),
                   sum(map(map_bonus, team)) - sum(map(map_bonus, enemy)))
        rate = 100 / (1 + math.exp(-sum(factors) * coverage / 25))
        return max(10, min(90, rate)), factors

    rate, factors = predict(ally)
    stats = [[fmean(pool[k][metric] / pool[k]["nEff"] for k in team)
              for metric in _METRICS] for team in teams]
    swaps = []
    threats = []
    candidates = [k for k in pool if k in catalog and k not in ally]
    for index, current in enumerate(ally):
        options = []
        for k in candidates:
            if catalog[k]["roleType"] == catalog[current]["roleType"]:
                gain = predict(ally[:index] + [k] + ally[index + 1:])[0] - rate
                if gain >= .05:
                    options.append((catalog[k]["name"], gain))
        swaps.append((catalog[current]["name"], sorted(options, key=lambda x: -x[1])[:3]))
    if competitive:
        for k in candidates:
            if k not in enemy:
                threat = -counter(ally, [k]) * pool[k]["nEff"]
                if threat > 0:
                    threats.append((catalog[k]["name"], threat))
    return dict(rate=rate, factors=factors, stats=stats, swaps=swaps, mapped=bool(mapped),
                bans=[name for name, _ in sorted(threats, key=lambda x: -x[1])[:5]] if competitive else None)


# Team Builder groups seasonal variants under one ID per map.
_MAP_IDS = {
    "0x080000000000" + suffix for suffix in (
        "00D4 0184 01D4 02AF 02C3 04B7 05BB 0662 066D 068D 069E 0756 075E 07E2 "
        "0827 0871 0938 0A44 0AEB 0B34 0B4C 0C85 0CF2 0D3E 0E13 0D53 0EB2 "
        "0EC0 13BA 102C 0F35"
    ).split()
}


def _current_map(config, match, source):
    guid = match.get("mapGuid") or source.get("mapGuid")
    maps = config.get("mapList", [])
    current = _find_map(config, guid) or next(
        (m for m in maps if guid and m.get("id") == guid), {})
    name = current.get("name") or match.get("mapName") or source.get("mapName")
    canonical = next((m for m in maps if name and m.get("name") == name
                      and m.get("id") in _MAP_IDS), current)
    return canonical.get("id"), name


def _select_team(players, config, scores):
    slots = {"tank": 1, "dps": 2, "healer": 2}
    ranked = sorted(players, key=lambda p: scores.get(id(p), -1), reverse=True) if len(players) > 5 else players
    selected, spare, seen = [], [], set()
    for player in ranked:
        hero = _resolve_player_hero(config, player)
        if not hero.get("id"):
            continue
        key = int(hero["id"], 16)
        if key in seen:
            continue
        seen.add(key)
        role = hero.get("roleType")
        if slots.get(role, 0):
            slots[role] -= 1
            selected.append(key)
        else:
            spare.append(key)
    # For open queue, fill vacancies with real heroes from the same team.
    return selected + spare[:5 - len(selected)]


def _prepare_teams(match, config, source):
    rosters = [match.get(side) or [] for side in ("teammateList", "enemyList")]
    mode = str(source.get("gameMode") or match.get("gameMode") or "").lower()
    known_five = mode.endswith(("preset", "open")) or mode in ("quickplay", "competitive") or "5v5" in mode
    inferred = not known_five and not mode.endswith("v6") and min(map(len, rosters)) >= 6
    six = mode.endswith("v6") or inferred
    notes = []
    if any(len(team) > (6 if six else 5) for team in rosters):
        notes.append("疑似退出或补位：同职责超员时，优先保留全场表现评分更高的玩家。")
    if six:
        prefix = "推定 " if inferred else ""
        notes.append(prefix + "6v6 转 5v5：按 1 坦 2 输出 2 辅助，超员位取高分。")
    scores = match_performance(match, config).by_player if any(len(t) > 5 for t in rosters) else {}
    teams = [_select_team(team, config, scores) for team in rosters]
    if any(len(team) < 5 for team in teams):
        notes.append(f"去重后可识别英雄不足，按我方 {len(teams[0])} 人、敌方 {len(teams[1])} 人估算。")
    return teams, notes


async def team_report(match, competitive, proxy, source=None):
    candidates = (proxy, os.getenv("HTTPS_PROXY"), os.getenv("ALL_PROXY"), os.getenv("HTTP_PROXY"))
    proxy = next((url.strip() for url in candidates if url and url.strip()), None)
    try:
        config = _load_ow_config()
        catalog = {int(h["id"], 16): h for h in config["heroList"] if h.get("id")}
        teams, notes = _prepare_teams(match, config, source or {})
        if not all(teams):
            return None
        map_id, map_name = _current_map(config, match, source or {})
        # Only use a direct connection when no proxy was configured.
        async with AsyncSession(proxy=proxy, impersonate="chrome", timeout=7, trust_env=False) as client:
            calls = [_rows(client, "heroes"), _rows(client, "pairs")]
            if map_id:
                calls.append(_rows(client, "heroes", map_id))
            results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 9)
        for result in results[:2]:
            if isinstance(result, Exception):
                raise result
        mapped = results[2] if map_id and isinstance(results[2], list) else None
        report = evaluate(teams, catalog, *results[:2], mapped, competitive)
        if report:
            report.update(notes=notes, map_name=map_name)
        return report
    except Exception as exc:
        logging.getLogger("overstats").warning("Nexon team builder unavailable (%s)", type(exc).__name__)
        return None
