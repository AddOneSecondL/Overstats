"""Current-season preset queues. Never supplement these rows with lifetime data."""
from __future__ import annotations

from collections import defaultdict
import math

import httpx

from ...client.apiclient import dashen_api_client
from ..bnet_search import bnet_search_module
from ..dashen_hero_treemap.requests import hero_queue_keys
from ..dashen_profile.requests import get_live_dashen_season
from ..dashen_summary.runtime.season_baseline import stat_values
from ..dashen_summary.runtime.stat_reference import is_hero_avg_percent_stat
from ..errors import ModuleError
from ..query_tool import read_query_tool
from .averages import CORE_IDS


_MODES = {"quick": "leisure", "competitive": "sport"}
_FIELDS = {
    "消灭": ("kill", "aveKill"),
    "助攻": ("assist", "aveAssist"),
    "阵亡": ("death", "aveDeath"),
    "最后一击": ("finalHit", "finalBlows", "aveFinalHit", "aveFinalBlows"),
    "单独消灭": ("individualKill", "aveIndividualKill"),
    "伤害": ("heroDamage", "aveHeroDamage", "damage"),
    "治疗": ("603482350067647479", "cure", "healing", "aveCure"),
}


def _specialty_index(config):
    labels = defaultdict(set)
    for attr in config.get("heroAttrList", ()):
        if not isinstance(attr, dict) or attr.get("valueType") != "特色数据":
            continue
        hero, stat, text = (str(attr.get(k) or "").strip() for k in ("heroGuid", "valueGuid", "valueText"))
        if hero and stat and text:
            labels[hero, stat].add(text)
    return {pair: next(iter(names)) for pair, names in labels.items() if len(names) == 1}


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if not isinstance(value, bool) and math.isfinite(result) and result >= 0 else None


def _convert(row, guid, seconds, tags, labels):
    """Use the same measurement units as the career engine, retaining sub-hour picks."""
    tag = tags.get(guid, {})
    simple = [{"item_name": "游戏时间", "item_value": seconds / 3600, "item_unit": "小时"}]
    games = _number(row.get("matchSum"))
    if games and games.is_integer():
        simple[0]["item_comment"] = f"{int(games)} 场"
    for key, name in (("winRate", "胜率"), ("kda", "KDA")):
        value = _number(row.get(key))
        if value is not None:
            simple.append({"item_name": name, "item_value": value})
    # statAveCount, global summaries and recent matches have different units
    # or populations. No fallback to them when a per-ten stat is missing.
    rates = stat_values(row.get("statPerTenMinCount"))
    summary, special = [], []
    for axis, aliases in _FIELDS.items():
        value = next((rates[k] for k in (CORE_IDS[axis], *aliases) if k in rates), None)
        if value is not None:
            label = {"伤害": "对英雄伤害量", "治疗": "治疗量"}.get(axis, axis)
            summary.append({"item_name": label, "item_type": 3, "item_value": value})
    for key, value in rates.items():
        label = labels.get((guid, key))
        if not label or is_hero_avg_percent_stat(label):
            continue
        special.append({"item_name": label, "item_type": 3, "item_value": value})
    return {"hero_id": guid, "hero_name": tag.get("name") or row.get("heroName") or guid,
            "hero_role_type": row.get("roleType") or tag.get("role"),
            "simple_summary": simple, "summary": summary, "hero_specific_summary": special}


def _hero_rows(data, mode, catalog, config):
    raw = next((data[k] for k in hero_queue_keys(mode) if k in data), [])
    if not isinstance(raw, list):
        raise ModuleError("invalid_season_pool", "赛季英雄列表格式异常。", 502)
    labels = _specialty_index(config)
    tags = {h["hero_id"]: h for h in catalog["heroes"].values()}
    heroes, seen = [], set()
    for row in raw:
        if not isinstance(row, dict):
            raise ModuleError("invalid_season_pool", "赛季英雄记录格式异常。", 502)
        seconds = _number(row.get("gameTime"))
        if seconds == 0:
            continue
        guid = str(row.get("heroGuid") or row.get("heroId") or "").strip()
        if seconds is None or not guid or guid in seen:
            raise ModuleError("invalid_season_pool", "赛季英雄时长缺失或记录重复，无法核算全池占比。", 502)
        seen.add(guid)
        heroes.append(_convert(row, guid, seconds, tags, labels))
    if not heroes:
        raise ModuleError("season_pool_empty", "本赛季所选模式暂无英雄出场记录。", 404)
    return heroes


class SeasonReader:
    def __init__(self, *, search_module=None, api_client=None):
        self.search = search_module or bnet_search_module
        self.client = api_client or dashen_api_client

    async def fetch(self, target, mode, catalog):
        if mode not in _MODES:
            raise ModuleError("unsupported_season_mode", "赛季人格卡支持快速或竞技的预设职责模式。")
        season = get_live_dashen_season()
        queue = _MODES[mode]
        try:
            identity = (await self.search.search(target, render=False)).result
            if not identity or not identity.customer_token or not identity.bnet_id:
                raise ModuleError("bnet_not_found", "未找到该玩家，请检查战网名称。", 404)
            if target.isdecimal() and str(identity.bnet_id) != target:
                raise ModuleError("season_target_mismatch", "赛季统计与目标玩家不符。", 502)
            # Dashen defines an omitted season as current. Never walk back
            # to a previous season when this queue has no play time.
            payload = await self.client.query_count_info(identity.customer_token, queue, season=None)
        except (httpx.HTTPError, ValueError, TimeoutError):
            raise ModuleError("season_pool_unavailable", "本赛季英雄统计暂不可用。", 502) from None
        if (not isinstance(payload, dict) or str(payload.get("code")) != "0"
                or payload.get("success") is False or not isinstance(payload.get("data"), dict)):
            raise ModuleError("season_pool_unavailable", "未能读取本赛季英雄统计。", 502)
        data = payload["data"]
        if str(data.get("bnetId") or "") != str(identity.bnet_id):
            raise ModuleError("season_target_mismatch", "赛季统计与目标玩家不符。", 502)
        if (any(str(data[k]) != str(season) for k in ("season", "seasonId") if data.get(k) not in ("", None))
                or data.get("gameMode") not in ("", None, queue)):
            raise ModuleError("season_scope_mismatch", "返回的英雄统计与本赛季或所选模式不符。", 502)
        return {"player": {"display_name": identity.full_id, "bnet_id": identity.bnet_id},
                "season_id": season, "heroes_raw": _hero_rows(data, mode, catalog, read_query_tool(default={}))}
