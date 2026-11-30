from __future__ import annotations

from ...client.apiclient import dashen_api_client
from ..bnet_search import bnet_search_module
from ..dashen_match.requests import is_fight_match
from ..dashen_summary.engine import _load_runtime, get_current_season_matches
from ..errors import ModuleError
from ..query_tool import read_query_tool
from .engine import MatchUsage, build_map_treemap, match_result, used_heroes


DETAIL_BATCH_SIZE = 32


async def _resolve_player(customer_token: str, target: str) -> dict:
    if customer_token:
        try:
            card = await dashen_api_client.query_card(customer_token)
        except Exception:
            card = {}
        data = card.get("data") if isinstance(card, dict) else None
        if not isinstance(data, dict):
            data = {}
        return {
            "customer_token": customer_token,
            "full_id": str(data.get("name") or target or "未知玩家"),
            "bnet_id": str(data.get("bnetId") or ""),
        }
    if not target:
        raise ModuleError(error="missing_target", message="请输入战网名称或玩家 ID。", status_code=400)

    result = (await bnet_search_module.search(target, render=False)).result
    if not result.customer_token:
        raise ModuleError(error="bnet_not_found", message=f"找不到玩家 {target}。", status_code=404)
    return {
        "customer_token": result.customer_token,
        "full_id": result.full_id or target,
        "bnet_id": result.bnet_id,
    }


def _match_usage(match, detail, player, summary) -> MatchUsage:
    root = summary._detail_root(detail)
    stadium = is_fight_match(match)
    detail_heroes = set()
    for container in (root, *((root.get("roundCountList") or ()) if stadium else ())):
        if not isinstance(container, dict):
            continue
        detail_heroes.update(used_heroes(container))
        _, focus, _ = summary._find_me(container, player)
        if focus:
            detail_heroes.update(used_heroes(focus))
            hero = focus.get("heroGuid") or focus.get("heroId")
            if hero:
                detail_heroes.add(str(hero))

    heroes = detail_heroes | used_heroes(match)
    primary = match.get("heroGuid") or match.get("heroId")
    if primary:
        heroes.add(str(primary))

    queue = str(match.get("gameMode") or "").casefold()
    result = match_result(match.get("matchRet"))
    return MatchUsage(
        map_ref=str(match.get("mapGuid") or root.get("mapGuid") or match.get("mapId") or root.get("mapId") or ""),
        map_name=str(match.get("mapName") or root.get("mapName") or ""),
        queue="competitive" if "sport" in queue or queue.startswith("competitive") else "quick",
        stadium=stadium,
        result=match_result(root.get("matchRet")) if result is None else result,
        heroes=frozenset(heroes),
        has_hero_detail=bool(detail_heroes),
    )


async def query_map_treemap(payload: dict, *, render: bool = False) -> dict | bytes:
    token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
    target = str(payload.get("bnet_id") or payload.get("bnetId") or payload.get("bnetID")
                 or payload.get("battle_tag") or payload.get("bnet_name") or payload.get("full_id") or "").strip()
    player = await _resolve_player(token, target)
    token = player["customer_token"]
    season, matches = await get_current_season_matches(token)
    summary = _load_runtime().summary

    usage = []
    for start in range(0, len(matches), DETAIL_BATCH_SIZE):
        details = await summary._fetch_details(token, matches[start:start + DETAIL_BATCH_SIZE], allow_unavailable=True)
        usage.extend(_match_usage(match, detail, player, summary) for match, detail in details)

    report = {
        "ok": True, "data_source": "dashen", "season": season,
        "player": {"full_id": player["full_id"], "bnet_id": player["bnet_id"]},
        **build_map_treemap(usage, read_query_tool()),
    }
    if render:
        from .render import render_map_treemap
        return await render_map_treemap(report, summary)
    return report
