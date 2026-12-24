"""Local calendar ranges for the interactive summary only."""
from datetime import date, datetime, time, timedelta

from ..errors import ModuleError
from ..season_config import parse_dashen_season_time, read_local_query_tool


def invalid(message):
    raise ModuleError(error="invalid_summary_date", message=message, status_code=400)


def resolve_period(scope, selected, today=None, *, end_date=None):
    today = today or date.today()
    start = end = today
    if scope == "date":
        try:
            start = date.fromisoformat(selected)
            end = start if end_date is None else date.fromisoformat(end_date)
        except (ValueError, TypeError):
            invalid("请选择有效日期")
        if selected != start.isoformat() or (end_date is not None and end_date != end.isoformat()):
            invalid("请选择有效日期")
        if end < start:
            invalid("结束日期不能早于开始日期")
        if end > today:
            invalid("请选择今天或更早的日期")
    elif scope == "week":
        start -= timedelta(days=today.weekday())
    elif scope == "yesterday":
        start = end = today - timedelta(days=1)
    elif scope != "today":
        invalid("请选择总结范围")
    return start, end


def seasons_for_period(start, end, live):
    # Some season entries have identical month-only start dates.
    starts = {}
    for key, info in read_local_query_tool().get("seasonList", {}).items():
        if not str(key).isdigit() or int(key) > live or not isinstance(info, dict):
            continue
        stamp = parse_dashen_season_time(info.get("startTime"))
        if stamp:
            starts[int(key)] = stamp.date()
    if not starts:
        return [live]
    if start < min(starts.values()):
        invalid("所选日期早于可查询赛季")
    candidates = []
    for season, first in starts.items():
        following = min((d for d in starts.values() if d > first), default=date.max)
        if first <= end and following >= start:
            candidates.append(season)
    return sorted(candidates, reverse=True)


async def calendar_matches(runtime, token, period):
    from ..preview_history import season_rows as load_season
    from ..preview_progress import report

    start, end = map(date.fromisoformat, period)
    seasons = seasons_for_period(start, end, int(runtime.dashen.season))
    lower = datetime.combine(start, time.min).timestamp() * 1000
    upper = datetime.combine(end + timedelta(days=1), time.min).timestamp() * 1000
    matches = {}
    season_rows = []
    for season in seasons:
        report(f"正在读取第 {season} 赛季战绩", 3)
        rows = await load_season(runtime, token, season)
        subset = [m for m in rows if lower <= int(m.get("beginTs") or 0) < upper]
        if subset and not season_rows:
            season_rows = rows
        for match in subset:
            matches.setdefault(match["matchId"], match)
    report("正在筛选所选日期的对局", 4)
    return sorted(matches.values(), key=lambda m: int(m["beginTs"]), reverse=True), season_rows
