"""Shared matches for the web match filter. No cross-account token or result cache."""
import asyncio

from ..modules.dashen_match.requests import (
    DEFAULT_FIGHT_MODES, _match_sort_key, _matches_filters, extract_match_entries,
    resolve_match_filters,
)
from ..modules.dashen_sameplay.service import (
    DashenSameplayModule, ResolvedSameplayPlayer, _SameplayModeCursor, _safe_begin_ts,
)
from ..modules.errors import ModuleError
from ..modules.preview_progress import report


class _PlayerPages:
    """Adapt the sameplay cursor to a single player's client and the selected queues."""

    def __init__(self, client):
        self.client = client
        self.seen = {}

    async def fetch_history_matches_page(self, token, *, page, season, game_modes, fight_modes):
        mode, = game_modes
        fetch = self.client.fight_query_match_list if mode in DEFAULT_FIGHT_MODES else self.client.query_match_list
        payload = await fetch(token, mode, page=page, season=season)
        if not isinstance(payload, (dict, list)) or (isinstance(payload, dict) and (
                payload.get("success") is False or payload.get("ok") is False
                or payload.get("code") not in (None, 0, 200, "0", "200"))):
            raise ModuleError(error="match_search_failed", message="对局读取失败", status_code=502)
        # Some upstream queues repeat the last page instead of returning an empty one.
        seen = self.seen.setdefault((mode, season), set())
        fresh = []
        for item in extract_match_entries(payload):
            key = str(item.get("matchId") or "").strip()
            if key and key not in seen:
                seen.add(key)
                fresh.append(dict(item, matchId=key, gameMode=mode))
        return fresh


async def shared_page(requests, query, role, name, peer_id, peer_token, page):
    filters = resolve_match_filters(query.filters)
    sort = filters.pop("_sort", "")
    modes = filters.pop("_game_modes", ()) or (
        ("sport", "leisure") + (DEFAULT_FIGHT_MODES if query.include_fight else ()))
    report("正在查找同玩玩家", 4)
    # Never use a local self-query client to look up the second player.
    lookup = DashenSameplayModule()
    try:
        peer = await lookup._resolve_player(peer_id, peer_token)
    except ModuleError as exc:
        if exc.error == "bnet_not_found":
            raise ModuleError(error="invalid_match_filter", message="未找到同玩玩家，请检查完整战网 ID。", status_code=400) from None
        raise
    if (query.customer_token == peer.customer_token or (role and str(role) == str(peer.bnet_id))
            or (name and "#" in name and name.casefold() == peer.full_id.casefold())):
        raise ModuleError(error="invalid_match_filter", message="请选择与主玩家不同的同玩玩家。", status_code=400)

    def scanner(player, client):
        module = DashenSameplayModule(requests=_PlayerPages(client))
        cursor = module._build_player_cursor(player, include_previous_season=query.include_previous_season)
        seasons = cursor.modes["sport"].seasons
        cursor.modes = {mode: _SameplayModeCursor(mode=mode, seasons=list(seasons)) for mode in modes}
        return module, cursor

    primary = ResolvedSameplayPlayer(name, name, role, query.customer_token)
    first, a = scanner(primary, requests.api_client)
    second, b = scanner(peer, lookup.requests.api_client)
    report("正在比对双方的对局记录", 5)
    stop = query.target_count * page
    common = {}
    while True:
        left, right = await asyncio.gather(first._advance_player_cursor(a), second._advance_player_cursor(b))
        first._update_common_matches(common, a, b, left)
        first._update_common_matches(common, a, b, right)
        rows = sorted((m for m in common.values() if _matches_filters(m, filters)), key=_safe_begin_ts, reverse=True)
        if any(not cursor.match_by_id and first._all_players_complete(cursor) for cursor in (a, b)):
            return [], False
        if first._all_players_complete(a, b):
            break
        if not sort and first._can_stop_progressive_scan(a, b, rows, required_count=stop+1):
            break
    if sort:
        rows.sort(key=lambda row: _match_sort_key(row, sort))
    return rows[stop-query.target_count:stop], len(rows) > stop
