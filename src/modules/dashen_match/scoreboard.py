"""Per-player rankings from the two teams' match totals."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any


@dataclass(frozen=True)
class PersonalRank:
    key: str
    label: str
    value: float | None
    rank: int | None
    total: int
    tied: bool
    team_share: float | None = None


_METRICS = (
    ("kill", "消灭"), ("assist", "助攻"), ("death", "阵亡"),
    ("heroDamage", "伤害"), ("cure", "治疗"), ("resistDamage", "抵挡"),
    ("damageTaken", "伤害规避"), ("healingTaken", "治疗资源获取"), ("finalHit", "最后一击"),
)
_LOWER_FIRST = {"death", "damageTaken"}
SIDES = ("teammateList", "enemyList")


def result_code(match: dict[str, Any]) -> int | None:
    return {"1": 1, "0": 0, "-1": -1, "2": -1}.get(str(match.get("matchRet")))


def verified_score(match: dict[str, Any]) -> tuple[int, int] | None:
    """Some modes return progress or round scores, not the match result."""
    try:
        home, away = int(match["teamScore"]), int(match["opponentScore"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if min(home, away) < 0 or (home > away) - (home < away) != result_code(match):
        return None
    return home, away


def likely_departure(row: dict[str, Any]) -> bool:
    # Use the full match line. A late backfill can still contribute with 0/0/0.
    try:
        return all(float(row[k]) == 0 for k in ("kill", "assist", "death")) and all(
            float(row.get(k) or 0) == 0 for k in ("heroDamage", "cure", "resistDamage", "finalHit", "finalBlows", "targetCompetingTime")
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def active_match(match: dict[str, Any]) -> dict[str, Any]:
    """Filter ranking inputs without losing the original roster for team healing shares."""
    return {**match, **{
        side: [p for p in match.get(side) or [] if isinstance(p, dict) and not likely_departure(p)]
        for side in SIDES
    }}


def _amount(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) and value >= 0 else None


def match_stat(player: dict[str, Any], key: str) -> Any:
    value = player.get(key)
    if key == "finalHit" and value in (None, ""):
        return player.get("finalBlows")
    return value


def _healing_share(team: list[dict[str, Any]], received: float) -> float | None:
    # Leavers don't rank, but the healing they received still belongs to the team total.
    total = 0.0
    for player in team:
        amount = _amount(player.get("healingTaken"))
        if amount is None:
            return None
        total += amount
    return received / total if total else None


def personal_ranks(match: dict[str, Any], player_id: str, bnet_id: Any = None) -> list[PersonalRank]:
    """Rank each available metric among active players, with shared places for ties."""
    teams = [[p for p in match.get(side) or [] if isinstance(p, dict)]
             for side in SIDES]
    players = [(p, team) for team in teams for p in team if not likely_departure(p)]
    uid = str(bnet_id or "").strip()
    tag = str(player_id or "").strip().casefold()
    # Web reviews only carry aliases (e.g. 本人). Never match a partial BattleTag.
    focus = [i for i, (p, _) in enumerate(players)
             if uid and uid != "0" and str(p.get("bnetId") or "").strip() == uid]
    if not focus and tag:
        focus = [i for i, (p, _) in enumerate(players)
                 if tag == str(p.get("name") or p.get("bnetId") or "").strip().casefold()]
    if len(focus) != 1:
        return []

    index = focus[0]
    own_team = players[index][1]
    ranks = []
    for key, label in _METRICS:
        amounts = [_amount(match_stat(p, key)) for p, _ in players]
        value = amounts[index]
        values = [v for v in amounts if v is not None]
        rank = None
        share = None
        if value is not None:
            better = sum(v < value for v in values) if key in _LOWER_FIRST else sum(v > value for v in values)
            rank = 1 + better
            if key == "healingTaken":
                share = _healing_share(own_team, value)
        ranks.append(PersonalRank(key, label, value, rank, len(values), values.count(value) > 1, share))
    return ranks
