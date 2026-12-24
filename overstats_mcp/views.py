"""Small, explicitly allowlisted views of the HTTP API, including nested rows."""
import json
import math
from functools import lru_cache
from pathlib import Path

from mcp.server.fastmcp.exceptions import ToolError


def obj(value):
    return value if isinstance(value, dict) else {}


def rows(value, limit):
    if not isinstance(value, list):
        raise ToolError("Overstats 返回的列表格式异常。")
    selected = value[:limit]
    if any(not isinstance(item, dict) for item in selected):
        # Dropping a malformed row would change the index used to request detail.
        raise ToolError("Overstats 返回的列表条目格式异常。")
    return selected


def pick(source, fields):
    result = {}
    for key in fields.split():
        value = obj(source).get(key)
        if isinstance(value, str):
            if len(value) > 96 or "self-query-v1." in value.lower() or value.strip().lower().startswith((
                "token:", "customer:", "customer_token:", "customer-token:", "ctoken:", "bearer ", "http:", "https:"
            )):
                continue
        elif not isinstance(value, (bool, int, float)) or (isinstance(value, float) and not math.isfinite(value)):
            continue
        result[key] = value
    return result


def identity(data):
    return pick(data.get("resolved"), "full_id bnet_id")


@lru_cache(maxsize=1)
def names():
    root = Path(__file__).resolve().parents[1] / "res"
    result = {}
    for filename in ("query_tool.json", "query_tool.runtime.json"):
        try:
            config = json.loads((root / filename).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for collection, guid in (("mapList", "guid"), ("heroList", "heroGuid")):
            for row in obj(config).get(collection) or []:
                if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                    continue
                for key in (guid, "id"):
                    if row.get(key):
                        result[str(row[key]).casefold()] = row["name"]
    return result


STATS = "kill assist death heroDamage cure resistDamage"
RANK = "rankScore rank_score rankName rank_name rankSubTier rank_sub_tier rank_level"


def match(row):
    item = pick(row, "matchId beginTs gameTimeSec matchRet instanceType gameMode _dashenSeason "
                     "teamScore opponentScore roleType mapGuid mapId heroGuid heroId heroName mapName " + STATS)
    for field in ("map", "hero"):
        guid = item.get(field + "Guid") or item.get(field + "Id")
        if name := names().get(str(guid).casefold()):
            item[field + "Name"] = name
    if isinstance(obj(row).get("heroList"), list):
        heroes = []
        for hero in row["heroList"][:20]:
            if isinstance(hero, dict):
                hero = hero.get("heroGuid") or hero.get("heroId") or hero.get("id")
            name = names().get(str(hero).casefold())
            if name and name not in heroes:
                heroes.append(name)
        if heroes:
            item["heroes"] = heroes
    if "matchRet" in item:
        item["result"] = {"1": "胜利", "0": "平局", "-1": "战败", "2": "战败"}.get(str(item["matchRet"]), "未知")
    return item


def scoreboard(data):
    result = match(data)
    for team in ("teammateList", "enemyList"):
        if isinstance(data.get(team), list):
            result[team] = [
                pick(player, "name battletag") | match(player) for player in rows(data[team], 12)
            ]
    return result


def detail(data):
    raw = obj(data.get("detail"))
    payload = obj(raw.get("data", raw))
    # Some backend versions put the scoreboard inside a match-info wrapper.
    pending = [payload]
    while pending:
        candidate = pending.pop()
        if any(k in candidate for k in ("teammateList", "enemyList", "totalCount", "roundCountList")):
            payload = candidate
            break
        pending.extend(v for v in candidate.values() if isinstance(v, dict))
    result = pick(data, "match_id match_kind")
    result["source_match"] = match(data.get("source_match"))
    result["scoreboard"] = scoreboard(payload | obj(payload.get("totalCount")))
    if isinstance(payload.get("roundCountList"), list):
        result["rounds"] = [match(row) for row in rows(payload["roundCountList"], 12)]
    return result


def ranked(row):
    result = pick(row, "queue_type queue_key role_type match_sum win_rate win_sum roleType matchSum winRate winSum "
                       "gameTime aveKill aveDeath aveAssist aveCure aveHeroDamage aveResistDamage")
    for key in ("current", "peak", "lastRankInfo", "maxRankInfo"):
        if row.get(key):
            result[key] = pick(row[key], RANK)
    return result


def profile(data):
    card = obj(data.get("profile_card"))
    result = {
        "player": identity(data),
        "season": pick(data.get("season"), "logical request include_previous_season"),
        "card": pick(card.get("data", card), "bnetId name title level gameTime"),
    }
    for key in ("sport", "leisure"):
        bundle = obj(data.get(key))
        stats = obj(bundle.get("data", bundle))
        section = {}
        for field in ("presetsSummaryData", "openSummaryData", "v6SummaryData"):
            if stats.get(field):
                section[field] = ranked(obj(stats[field]))
        if stats.get("guideCountData"):
            section["roles"] = [ranked(row) for row in rows(stats["guideCountData"], 8)]
        for field, aliases in (
            ("presetsHeroUseSummaryList", ("presetsHeroList", "presetsyList")),
            ("openHeroUseSummaryList", ("openHeroList",)),
            ("v6HeroUseSummaryList", ()),
        ):
            for source in (field, *aliases):
                if stats.get(source):
                    section[field] = [match(row) | ranked(row) for row in rows(stats[source], 5)]
                    break
        result[key] = section
    return result


def history(data):
    seasons = []
    for row in rows(data.get("seasons"), 100):
        item = pick(row, "season has_competitive has_stadium")
        for mode in ("competitive", "stadium"):
            if section := obj(row.get(mode)):
                item[mode] = [ranked(role) for role in rows(section.get("roles", []), 8)]
        seasons.append(item)
    return {"player": identity(data), "season_range": pick(data.get("season_range"), "start_season end_season"),
            "seasons": seasons}


def summary(data):
    stats = obj(data.get("summary"))
    result = pick(stats, "match_count wins losses draws unknown")
    if "match_count" not in result:
        raise ToolError("总结接口未返回场次。")
    if "wins" not in result:
        result["notice"] = "旧版后端仅提供对局场次，升级 Overstats 后可获取胜负和场均数据。"
    else:
        averages = obj(stats.get("averages"))
        result["averages"] = {k: pick(averages[k], "mean samples") for k in STATS.split() if k in averages}
    return pick(data, "scope title") | {"summary": result}
