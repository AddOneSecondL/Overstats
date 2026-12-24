"""Rank history for the local account picker. Keep credentials and raw responses server-side."""
import asyncio
from ..modules.preview_progress import report as progress
import re

from ..constants.rank_queues import rank_queue_key
from ..constants.ranks import display_rank_label, rank_name_to_icon_level, stadium_rank
from ..modules.dashen_summary.season_report import fetch_report
from ..modules.dashen_summary.season_report_fields import number
from ..client.apiclient import DashenAPIClient
from ..modules.dashen_rank_history import DashenRankHistoryQuery
from ..modules.dashen_rank_history.service import DashenRankHistoryModule
from ..modules.season_config import get_dashen_current_season, get_dashen_history_start_season


class HistoryClient:
    # Reuse the standard per-season aggregation, bound to the selected account.
    query_historical_count_info = DashenAPIClient.query_historical_count_info
    query_historical_fight_count = DashenAPIClient.query_historical_fight_count

    def __init__(self, client, done):
        self.client = client
        self.done = done

    async def query_count_info(self, token, game_mode, season):
        try:
            return await self.client.query_count_info(token, game_mode, season)
        finally:
            self.done("竞技", season)

    async def fight_query_count(self, token, season):
        try:
            return await self.client.fight_query_count(token, season)
        finally:
            self.done("角斗领域", season)


def _report_rank(value, stadium):
    label = display_rank_label(value)
    suffix = re.search(r"([1-5])$", label)
    base = re.sub(r"\s*\d+$", "", label).strip()
    level = stadium_rank(base)[0] if stadium else rank_name_to_icon_level(base)
    return {"rank_level": level, "rank_sub_tier": int(suffix[1]) if suffix and level else 0}


# Gaps in the S16–S21 report GUID series. Only use these hints when the
# shared classifier has no stronger evidence, and mark the result in the UI.
_ARCHIVE_HINTS = {
    16: {813: "preset", 814: "open"},
    17: {815: "preset", 816: "open", 849: "stadium"},
    19: {819: "preset", 820: "open", 851: "stadium"},
    21: {860: "preset", 861: "open", 862: "stadium"},
}


def _merge_report(seasons, season, report):
    if str(report["season"].get("season")) != str(season):
        return
    for row in report["ranks"]:
        key = row.get("queue_key")
        inferred = row.get("queue_source") == "report_hint"
        if not key and row.get("queue_type") == "unknown":
            guid = str(row.get("ruleset_queue_guid") or "")
            hints = _ARCHIVE_HINTS.get(season, {})
            queue = next((q for n, q in hints.items() if guid == f"445856363109679{n}"), None)
            key = rank_queue_key(queue, row.get("role_type"))
            inferred = True
        if not key:
            continue
        stadium = key.startswith("stadium:")
        group = "stadium" if stadium else "competitive"
        record = seasons.setdefault(season, {"season": season, "competitive": None, "stadium": None})
        if not record[group]:
            record[group] = {"roles": []}
        roles = record[group]["roles"]
        old = next((r for r in roles if r["queue_key"] == key), None)
        if inferred and old is not None:
            continue
        if old is None:
            count = number(row.get("match_cnt"))
            old = {"queue_key": key, "match_sum": int(count) if count is not None else None,
                   "win_rate": number(row.get("win_rate")), "source": "report"}
            old["inferred"] = inferred
            roles.append(old)
        for name, field in (("current", "final_rank_level"), ("peak", "max_rank_level")):
            if not (old.get(name) or {}).get("rank_level"):
                rank = _report_rank(row.get(field), stadium)
                if rank["rank_level"]:
                    old[name] = rank
                    old["source"] = "report"
        if not old.get("match_sum") and number(row.get("match_cnt")):
            old.update(match_sum=int(number(row["match_cnt"])), win_rate=number(row.get("win_rate")), source="report")


async def preview_rank_history(body, client):
    live = get_dashen_current_season()
    start = body.get("start_season", get_dashen_history_start_season())
    end = body.get("end_season", live)
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= live:
        return {"ok": False, "message": f"请选择第 1 至 {live} 赛季内的有效范围"}
    older = range(max(16, start), min(end, live - 5) + 1)
    total = 2 * (end - start + 1) + len(older)
    completed = 0

    def done(kind, season):
        nonlocal completed
        completed += 1
        progress(f"赛季请求 {completed}/{total} · S{season} {kind}", 2 + 5 * completed / total)

    module = DashenRankHistoryModule(api_client=HistoryClient(client, done))
    # The report endpoint requires the selected account's own role and login token.
    limit = asyncio.Semaphore(3)

    async def archive(season):
        async with limit:
            try:
                return await fetch_report(client.account.token, client.account.role_id, season)
            finally:
                done("赛季总结", season)

    result, reports = await asyncio.gather(
        module.query_rank_history(DashenRankHistoryQuery(
            customer_token="local-self", start_season=start, end_season=end)),
        asyncio.gather(*(archive(season) for season in older), return_exceptions=True),
    )
    progress("正在合并历史段位和赛季总结", 8)
    seasons = {s["season"]: {k: s[k] for k in ("season", "competitive", "stadium")}
               for s in result.seasons}
    failed = []
    for season, report in zip(older, reports):
        if isinstance(report, Exception):
            if getattr(report, "error", None) != "season_report_empty":
                failed.append(season)
            continue
        _merge_report(seasons, season, report)
    return {"ok": True, "season_range": {"start_season": start, "end_season": end},
            "unavailable_reports": failed, "seasons": [seasons[i] for i in sorted(seasons)]}
