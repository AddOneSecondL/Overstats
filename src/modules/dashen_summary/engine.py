from __future__ import annotations

from ..preview_progress import report

import asyncio
import datetime
import importlib
import os
from pathlib import Path
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

try:
    from overstats.src.modules.errors import ModuleError
    from overstats.src.modules.risk_status import parse_risk_status
except ModuleNotFoundError:
    from src.modules.errors import ModuleError
    from src.modules.risk_status import parse_risk_status

try:
    from overstats.src.client.apiclient import dashen_api_client
except ModuleNotFoundError:
    from src.client.apiclient import dashen_api_client


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MIG_ROOT = Path(__file__).resolve().parents[4]
TITLE_BY_SCOPE = {
    "today": "今日总结",
    "yesterday": "昨日总结",
    "week": "本周总结",
}
DEFAULT_SUMMARY_CONCURRENCY = 2
DEFAULT_MATCH_LOOKBACK_DAYS = 8
DEFAULT_WEATHER_CACHE_TTL = 600
DEFAULT_WEATHER_CACHE_MAX = 256
DEFAULT_FIGHT_PAGE_BATCH = 2

_RUNTIME: "SummaryRuntime | None" = None
_WEATHER_MATCH_CACHE: Dict[Tuple[str, int, str], Dict[str, Any]] = {}


def _read_env_int(name: str, default: int) -> int:
    raw = str(os.getenv(name, "") or "").strip()
    if not raw:
        return int(default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return int(default)


SUMMARY_CONCURRENCY = max(
    1,
    _read_env_int("OVERSTATS_SUMMARY_CONCURRENCY", DEFAULT_SUMMARY_CONCURRENCY),
)
SUMMARY_SEMAPHORE = asyncio.Semaphore(SUMMARY_CONCURRENCY)
SUMMARY_MATCH_FETCH_LOOKBACK_DAYS = max(
    8,
    _read_env_int("OVERSTATS_SUMMARY_MATCH_LOOKBACK_DAYS", DEFAULT_MATCH_LOOKBACK_DAYS),
)
SUMMARY_WEATHER_MATCH_CACHE_TTL = max(
    60,
    _read_env_int("OVERSTATS_SUMMARY_WEATHER_CACHE_TTL", DEFAULT_WEATHER_CACHE_TTL),
)
SUMMARY_WEATHER_MATCH_CACHE_MAX_SIZE = max(
    32,
    _read_env_int("OVERSTATS_SUMMARY_WEATHER_CACHE_MAX", DEFAULT_WEATHER_CACHE_MAX),
)
FIGHT_PAGE_BATCH = max(
    1,
    _read_env_int("OVERSTATS_SUMMARY_FIGHT_PAGE_BATCH", DEFAULT_FIGHT_PAGE_BATCH),
)


@dataclass(frozen=True)
class SummaryRuntime:
    dashen: Any
    summary: Any


class StageTimer:
    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.last = self.started
        self.rows: List[Dict[str, Any]] = []

    def mark(self, stage: str, extra: Optional[str] = None) -> None:
        now = time.perf_counter()
        self.rows.append(
            {
                "stage": stage,
                "delta_ms": int((now - self.last) * 1000),
                "total_ms": int((now - self.started) * 1000),
                "extra": extra or "",
            }
        )
        self.last = now


def title_for_scope(scope: str) -> str:
    normalized = str(scope or "today").strip().lower()
    if normalized not in TITLE_BY_SCOPE:
        raise ModuleError(
            error="invalid_summary_scope",
            message=f"Unsupported summary scope: {normalized}",
            status_code=400,
            hint='Supported scopes: "today", "yesterday", "week".',
            details={"scope": normalized},
        )
    return TITLE_BY_SCOPE[normalized]


def _load_runtime() -> SummaryRuntime:
    global _RUNTIME
    if _RUNTIME is not None:
        return _RUNTIME

    for candidate_root in (PROJECT_ROOT, MIG_ROOT):
        candidate_text = str(candidate_root)
        if candidate_text not in sys.path:
            sys.path.insert(0, candidate_text)

    runtime_prefixes = (
        "src.modules.dashen_summary.runtime",
        "overstats.src.modules.dashen_summary.runtime",
        "Overstats.src.modules.dashen_summary.runtime",
    )
    import_failures: List[Dict[str, str]] = []
    for prefix in runtime_prefixes:
        try:
            dashen = importlib.import_module(f"{prefix}.dashen")
            summary = importlib.import_module(f"{prefix}.season_conclusion")
            _RUNTIME = SummaryRuntime(dashen=dashen, summary=summary)
            return _RUNTIME
        except Exception as exc:
            import_failures.append(
                {
                    "prefix": prefix,
                    "exception": type(exc).__name__,
                    "message": str(exc),
                }
            )

    primary_failure = import_failures[0] if import_failures else {}
    raise ModuleError(
        error="summary_runtime_import_failed",
        message="Failed to load local summary runtime.",
        status_code=500,
        details={
            "exception": primary_failure.get("exception", "ImportError"),
            "message": primary_failure.get("message", "Unknown import failure."),
            "attempted_prefixes": list(runtime_prefixes),
            "import_failures": import_failures,
            "sys_path_roots": [str(PROJECT_ROOT), str(MIG_ROOT)],
        },
    )


def _resolved_target_from_query(query: Any) -> Dict[str, Any]:
    full_id = str(getattr(query, "full_id", "") or "").strip()
    bnet_id = str(getattr(query, "bnet_id", "") or "").strip()
    customer_token = str(getattr(query, "customer_token", "") or "").strip()
    battletag = full_id
    battlenum = "0"
    if "#" in full_id:
        battletag, battlenum = full_id.rsplit("#", 1)
    elif "#" in bnet_id:
        battletag, battlenum = bnet_id.rsplit("#", 1)
        if not full_id:
            full_id = bnet_id
    if not full_id:
        full_id = bnet_id or battletag or "Unknown"
    query_risk_status = parse_risk_status(getattr(query, "risk_status", None))
    return {
        "full_id": full_id,
        "bnet_id": bnet_id,
        "customer_token": customer_token,
        "battletag": battletag.strip() or full_id,
        "battlenum": str(battlenum).strip() or "0",
        "icon_url": str(getattr(query, "icon_url", "") or "").strip(),
        "risk_status": query_risk_status.to_dict() if query_risk_status else None,
    }


async def _ensure_target_icon_url(resolved_target: Dict[str, Any]) -> Dict[str, Any]:
    customer_token = str(resolved_target.get("customer_token") or "").strip()
    if not customer_token:
        return resolved_target

    try:
        payload = await _load_runtime().dashen.request_client().query_card(customer_token)
    except Exception:
        return resolved_target

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return resolved_target

    resolved_target["appreciation_level"] = data.get("level")
    risk_status = parse_risk_status(data)
    resolved_target["risk_status"] = risk_status.to_dict() if risk_status else None

    icon_url = str(data.get("icon") or "").strip()
    if icon_url:
        resolved_target["icon_url"] = icon_url

    full_id = str(resolved_target.get("full_id") or "").strip()
    if not full_id:
        resolved_target["full_id"] = str(data.get("name") or "").strip()

    # The card belongs to the queried token. Its numeric ID is authoritative;
    # search/binding input can contain a BattleTag or an outdated ID instead.
    card_bnet_id = str(data.get("bnetId") or "").strip()
    if card_bnet_id:
        resolved_target["bnet_id"] = card_bnet_id

    return resolved_target


def _extract_match_entries(payload: Any, *preferred_keys: str) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    data = payload.get("data", payload)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    for key in preferred_keys or ("matchList", "recentMatchList"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _merge_unique_match_entries(existing_entries: List[Dict[str, Any]], new_entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged = []
    seen = set()
    for source in (existing_entries or [], new_entries or []):
        for match in source:
            if not isinstance(match, dict):
                continue
            item = dict(match)
            match_id = str(item.get("matchId") or "").strip()
            if match_id:
                if match_id in seen:
                    continue
                seen.add(match_id)
            merged.append(item)
    merged.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    return merged


def _summary_match_begin_ts(match: Dict[str, Any]) -> int:
    try:
        return int((match or {}).get("beginTs") or 0)
    except (TypeError, ValueError):
        return 0


def _summary_recent_fetch_min_ts(days: Optional[int] = None) -> int:
    lookback_days = SUMMARY_MATCH_FETCH_LOOKBACK_DAYS if days is None else int(days)
    return int((time.time() - lookback_days * 24 * 3600) * 1000)


def _should_include_previous_season(runtime: SummaryRuntime, title_text: str, reference_time: Optional[datetime.datetime] = None) -> bool:
    rollover = getattr(runtime.dashen, "DASHEN_SEASON_ROLLOVER_AT", None)
    if not isinstance(rollover, datetime.datetime):
        return True
    ref_time = reference_time or datetime.datetime.now()
    if title_text in {TITLE_BY_SCOPE["today"], TITLE_BY_SCOPE["yesterday"]}:
        return ref_time <= (rollover + datetime.timedelta(days=2))
    if title_text == TITLE_BY_SCOPE["week"]:
        return ref_time <= (rollover + datetime.timedelta(days=7))
    return True


async def _get_summary_fight_match_list(
    runtime: SummaryRuntime,
    customer_token: str,
    game_mode: str,
    include_previous_season: bool = True,
    min_begin_ts: Optional[int] = None,
) -> List[Dict[str, Any]]:
    match_list: List[Dict[str, Any]] = []
    season_candidates = (
        runtime.dashen.get_recent_dashen_fill_seasons()
        if include_previous_season
        else runtime.dashen.get_recent_dashen_seasons(include_previous=False)
    )
    for match_season in season_candidates:
        season_match_list = []
        page = 1
        while True:
            batch_tasks = [
                runtime.dashen.get_fight_match_list(customer_token, game_mode, page + offset, match_season)
                for offset in range(FIGHT_PAGE_BATCH)
            ]
            batch_payloads = await asyncio.gather(*batch_tasks)
            batch_has_data = False
            batch_max_begin_ts = 0
            for payload in batch_payloads:
                fight_matches = _extract_match_entries(payload, "matchList", "recentMatchList")
                if not fight_matches:
                    continue
                batch_has_data = True
                for match in fight_matches:
                    item = dict(match)
                    item["gameMode"] = game_mode
                    item["_summaryFightOnly"] = True
                    item["_dashenSeason"] = match_season
                    begin_ts = _summary_match_begin_ts(item)
                    batch_max_begin_ts = max(batch_max_begin_ts, begin_ts)
                    if min_begin_ts is not None and begin_ts < int(min_begin_ts):
                        continue
                    season_match_list.append(item)
            if not batch_has_data:
                break
            if min_begin_ts is not None and batch_max_begin_ts and batch_max_begin_ts < int(min_begin_ts):
                break
            page += FIGHT_PAGE_BATCH
        if season_match_list:
            match_list = _merge_unique_match_entries(match_list, season_match_list)
    return match_list


async def _get_summary_match_lists_with_fight(
    runtime: SummaryRuntime,
    customer_token: str,
    include_previous_season: bool = True,
    min_begin_ts: Optional[int] = None,
) -> List[Dict[str, Any]]:
    tasks = [
        runtime.dashen.get_history_leis_matchK(
            customer_token,
            merge_all_recent_seasons=include_previous_season,
            min_begin_ts=min_begin_ts,
        ),
        runtime.dashen.get_history_comp_matchK(
            customer_token,
            merge_all_recent_seasons=include_previous_season,
            min_begin_ts=min_begin_ts,
        ),
        _get_summary_fight_match_list(runtime, customer_token, "QuickFight", include_previous_season, min_begin_ts),
        _get_summary_fight_match_list(runtime, customer_token, "LeisureFight", include_previous_season, min_begin_ts),
        _get_summary_fight_match_list(runtime, customer_token, "SportFight", include_previous_season, min_begin_ts),
    ]
    result_lists = await asyncio.gather(*tasks)
    all_matches = []
    seen = set()
    for idx, result in enumerate(result_lists):
        for match in result or []:
            if not isinstance(match, dict) or not match.get("beginTs"):
                continue
            item = dict(match)
            match_id = item.get("matchId")
            if match_id and match_id in seen:
                continue
            if idx >= 2:
                item["_summaryFightOnly"] = True
            if match_id:
                seen.add(match_id)
            all_matches.append(item)
    all_matches.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    return all_matches


async def _fetch_weather_season_matches(
    runtime: SummaryRuntime, customer_token: str, *, logical_season: int | None = None, previous=None,
) -> List[Dict[str, Any]]:
    """Fetch only the selected current season, without a date cutoff or prior-season fallback."""
    if logical_season is None:
        logical_season = int(runtime.dashen.season)
    live_season = int(runtime.dashen.get_live_dashen_season())
    season_candidates = (None, logical_season) if logical_season == live_season else (logical_season,)

    async def fetch_mode(mode: str, fight: bool) -> List[Dict[str, Any]]:
        batch_size = FIGHT_PAGE_BATCH if fight else runtime.dashen.SUMMARY_NORMAL_PAGE_BATCH
        client = runtime.dashen.request_client() if hasattr(runtime.dashen, "request_client") else dashen_api_client
        method = client.fight_query_match_list if fight else client.query_match_list
        prior = [m for m in previous or () if m.get("_seasonSummaryMode") == mode]
        newest = str(prior[0]["matchId"]) if prior else None
        for request_season in season_candidates:
            rows, seen = [], set()
            page = 1
            while True:
                payloads = await asyncio.gather(*(
                    runtime.dashen._run_summary_request(method(
                        customer_token, game_mode=mode, page=page + offset, season=request_season,
                    )) for offset in range(1 if newest and page == 1 else batch_size)
                ))
                batch_has_data = False
                added = 0
                for payload in payloads:
                    if not isinstance(payload, dict) or payload.get("code") != 0:
                        raise ValueError("Season match page failed")
                    entries = _extract_match_entries(payload, "matchList", "recentMatchList")
                    batch_has_data |= bool(entries)
                    for match in entries:
                        item = dict(match)
                        key = str(item.get("matchId") or "")
                        if not key:
                            raise ValueError("Season match page has no match identity")
                        if key in seen:
                            continue
                        seen.add(key)
                        item["_dashenSeason"] = logical_season
                        item["_seasonSummaryMode"] = mode
                        if fight:
                            item["gameMode"] = mode
                            item["_summaryFightOnly"] = True
                        else:
                            item.setdefault("gameMode", mode)
                        rows.append(item)
                        added += 1
                if newest in seen:
                    rows.extend(m for m in prior if str(m["matchId"]) not in seen)
                    return rows
                if not batch_has_data:
                    break
                if not added:
                    raise ValueError("Season match pagination did not advance")
                page += len(payloads)
            if rows:
                return rows
        return []

    lists = await asyncio.gather(fetch_mode("leisure", False), fetch_mode("sport", False),
                                 *(fetch_mode(mode, True) for mode in ("QuickFight", "LeisureFight", "SportFight")))
    merged = {}
    for rows in lists:
        for row in rows:
            merged.setdefault(str(row["matchId"]), row)
    return sorted(merged.values(), key=_summary_match_begin_ts, reverse=True)


async def _get_weather_matches(
    runtime: SummaryRuntime,
    customer_token: str,
    include_previous_season: bool,
    fallback_matches: List[Dict[str, Any]],
    *,
    logical_season: int | None = None,
) -> List[Dict[str, Any]]:
    # Period selection may cross a rollover; the season chart must not do so.
    now_ts = time.time()
    if logical_season is None:
        logical_season = int(runtime.dashen.season)
    cache_key = (str(customer_token), logical_season, "full-season")
    cached = _WEATHER_MATCH_CACHE.get(cache_key)
    if cached and cached.get("expiry", 0) > now_ts:
        return [dict(match) for match in cached.get("matches", [])]
    try:
        weather_matches = await _fetch_weather_season_matches(runtime, customer_token, logical_season=logical_season)
    except Exception:
        # Never label a recent/partial fallback as a complete season.
        raise ModuleError(error="summary_season_history_unavailable",
                          message="赛季比赛概览获取不完整，请稍后重试。", status_code=502) from None
    _WEATHER_MATCH_CACHE[cache_key] = {
        "expiry": time.time() + SUMMARY_WEATHER_MATCH_CACHE_TTL,
        "matches": [dict(match) for match in weather_matches],
    }
    while len(_WEATHER_MATCH_CACHE) > SUMMARY_WEATHER_MATCH_CACHE_MAX_SIZE:
        _WEATHER_MATCH_CACHE.pop(next(iter(_WEATHER_MATCH_CACHE)), None)
    return weather_matches


async def get_current_season_matches(customer_token: str) -> tuple[int, List[Dict[str, Any]]]:
    runtime = _load_runtime()
    season_id = runtime.dashen.get_live_dashen_season()
    matches = await _get_weather_matches(runtime, customer_token, False, [], logical_season=season_id)
    return season_id, matches


def _today_period(all_matches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not all_matches:
        return []
    today_matches = []
    now_ts = time.time() * 1000
    last_match_ts = int(all_matches[0].get("beginTs") or 0)
    if now_ts - last_match_ts > 24 * 3600 * 1000:
        return []
    for match in all_matches:
        begin_ts = int(match.get("beginTs") or 0)
        if (last_match_ts - begin_ts > 5 * 3600 * 1000) or (now_ts - begin_ts > 24 * 3600 * 1000):
            break
        today_matches.append(match)
        last_match_ts = begin_ts
    return today_matches


def _yesterday_period(all_matches: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], datetime.datetime]:
    now = datetime.datetime.now()
    today_start = datetime.datetime(now.year, now.month, now.day)
    yesterday_start = today_start - datetime.timedelta(days=1)
    yesterday_end = today_start - datetime.timedelta(seconds=1)
    start_ts = yesterday_start.timestamp() * 1000
    end_ts = yesterday_end.timestamp() * 1000
    matches = [m for m in all_matches if start_ts <= int(m.get("beginTs") or 0) <= end_ts]
    matches.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    return matches, yesterday_end


def _week_period(all_matches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    now_ts = time.time() * 1000
    seven_days_ago = now_ts - 7 * 24 * 3600 * 1000
    matches = [m for m in all_matches if int(m.get("beginTs") or 0) >= seven_days_ago]
    matches.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
    return matches


async def _build_image_base64(
    runtime: SummaryRuntime,
    resolved_target: Dict[str, Any],
    matches: List[Dict[str, Any]],
    title_text: str,
    all_matches: List[Dict[str, Any]],
    timer: StageTimer,
    *,
    theme: str,
) -> str:
    customer_token = resolved_target["customer_token"]
    timer.mark("REQUEST_READY", f"title={title_text}; match_count={len(matches)}; all_match_count={len(all_matches or [])}")
    detail_pairs = await runtime.summary._fetch_details(customer_token, matches)
    report("正在评选本场表现和突破", 6)
    match_awards = await runtime.summary._build_match_awards(customer_token, matches, detail_pairs, resolved_target, all_matches)
    timer.mark("DETAIL_AND_AWARDS_DONE", f"detail_count={len(detail_pairs)}")
    report("正在汇总英雄、地图和组队数据", 6)
    stats = runtime.summary._build_stats(matches, detail_pairs, resolved_target)
    timer.mark("STATS_DONE")

    report("正在准备总结素材", 7)
    image = await runtime.summary._render_period_image(
        stats,
        resolved_target,
        matches,
        detail_pairs,
        title_text,
        all_matches=all_matches,
        match_awards=match_awards,
        render_stage_log=lambda stage, extra=None: timer.mark(f"RENDER_{stage}", extra),
        theme=theme,
    )
    timer.mark("RENDER_DONE")
    report("正在编码总结图片", 8)
    image_b64 = runtime.summary._summary_png_b64(image)
    timer.mark("ENCODE_DONE", f"payload_kb={runtime.summary._base64_payload_kb(image_b64)}")
    return image_b64


def period_stats(matches: List[Dict[str, Any]]) -> Dict[str, Any]:
    outcomes = {"1": "wins", "-1": "losses", "2": "losses", "0": "draws"}
    stats = dict.fromkeys(("wins", "losses", "draws", "unknown"), 0)
    for match in matches:
        stats[outcomes.get(str(match.get("matchRet")), "unknown")] += 1
    # Missing stats are common for stadium games. Never count them as zero.
    averages = {}
    for key in ("kill", "assist", "death", "heroDamage", "cure", "resistDamage"):
        values = []
        for match in matches:
            try:
                value = float(match.get(key))
            except (TypeError, ValueError, OverflowError):
                continue
            if 0 <= value < float("inf"):
                values.append(value)
        if values:
            averages[key] = {"mean": round(sum(values) / len(values), 2), "samples": len(values)}
    return {"match_count": len(matches), **stats, "averages": averages}


async def render_summary_payload(query: Any, *, stats_only: bool = False) -> Dict[str, Any]:
    runtime = _load_runtime()
    scope = str(getattr(query, "scope", "today") or "today").strip().lower()
    period = getattr(query, "preview_period", None)
    if period and scope == "date":
        title_text = "当日总结" if period[0] == period[1] else "区间总结"
    else:
        title_text = title_for_scope(scope)
    timer = StageTimer()
    timer.mark("REQUEST_START")
    if SUMMARY_SEMAPHORE.locked():
        timer.mark("MODULE_BUSY", f"summary_concurrency={SUMMARY_CONCURRENCY}")
        raise ModuleError(
            error="summary_busy",
            message="Summary module is busy. Please retry later.",
            status_code=429,
            details={"summary_concurrency": SUMMARY_CONCURRENCY},
        )

    async with SUMMARY_SEMAPHORE:
        resolved = _resolved_target_from_query(query)
        if not stats_only:
            report("正在获取玩家名片", 2)
            resolved = await _ensure_target_icon_url(resolved)
        customer_token = resolved["customer_token"]
        if not customer_token:
            raise ModuleError(
                error="missing_customer_token",
                message="customer_token is required after summary target resolution.",
                status_code=400,
            )
        timer.mark("TARGET_RESOLVED", f"full_id={resolved.get('full_id')}")

        if period:
            from .preview_period import calendar_matches
            period_matches, weather_matches = await calendar_matches(runtime, customer_token, period)
            label = period[0] if period[0] == period[1] else " 至 ".join(period)
            if scope == "date":
                resolved["preview_range"] = label
            empty_message = f"{label} 没有对局记录。"
        else:
            reference_time = None
            if scope == "yesterday":
                reference_time = _yesterday_period([])[1]
            include_previous = _should_include_previous_season(runtime, title_text, reference_time=reference_time)
            report("正在获取近期对局列表", 3)
            all_raw_matches = await _get_summary_match_lists_with_fight(
                runtime,
                customer_token,
                include_previous_season=include_previous,
                min_begin_ts=_summary_recent_fetch_min_ts(),
            )
            all_raw_matches.sort(key=lambda item: item.get("beginTs") or 0, reverse=True)
            timer.mark("MATCH_LIST_FETCHED", f"raw_count={len(all_raw_matches)}")
            if not all_raw_matches:
                raise ModuleError(
                    error="summary_empty",
                    message="近期没有找到对局记录。",
                    status_code=404,
                    details={"scope": scope},
                )

            if scope == "today":
                report("正在筛选今日对局", 3)
                period_matches = _today_period(all_raw_matches)
                empty_message = "你在过去的 24 小时内没有对局记录。"
            elif scope == "yesterday":
                period_matches, reference_time = _yesterday_period(all_raw_matches)
                empty_message = "你在昨日没有对局记录。"
            else:
                period_matches = _week_period(all_raw_matches)
                empty_message = "你在过去 7 天内没有对局记录。"

        timer.mark("PERIOD_FILTER_DONE", f"period_count={len(period_matches)}")
        if not period_matches:
            raise ModuleError(
                error="summary_empty",
                message=empty_message,
                status_code=404,
                details={"scope": scope},
            )

        if stats_only:
            return {"ok": True, "scope": scope, "title": title_text, "summary": period_stats(period_matches)}

        if not period:
            report("正在读取赛季战绩", 4)
            weather_matches = await _get_weather_matches(runtime, customer_token, include_previous, all_raw_matches)
            timer.mark("WEATHER_MATCH_LIST_FETCHED", f"weather_count={len(weather_matches)}; fallback_count={len(all_raw_matches)}")
        image_b64 = await _build_image_base64(
            runtime, resolved, period_matches, title_text, weather_matches, timer,
            theme=getattr(query, "theme", "auto"),
        )

    return {
        "ok": True,
        "scope": scope,
        "title": title_text,
        "full_id": resolved.get("full_id"),
        "worker_url": "local-module",
        "match_count": len(period_matches),
        "all_match_count": len(weather_matches or []),
        "payload_kb": runtime.summary._base64_payload_kb(image_b64),
        "image_base64": image_b64,
        "timings": timer.rows,
    }
