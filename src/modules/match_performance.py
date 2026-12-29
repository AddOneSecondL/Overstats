"""Overstats match-relative performance and paired carry. No historical data or I/O."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import floor, isfinite
from typing import Any, Callable

SIDES = ("teammateList", "enemyList")
FIELDS = ("heroDamage", "cure", "kill", "finalHit", "assist", "death", "resistDamage", "targetCompetingTime")
ROLES = {"tank": "tank", "dps": "damage", "damage": "damage", "offense": "damage",
         "support": "support", "healer": "support"}
# (maximum point adjustment, minimum scale per 10 minutes)
DIMENSIONS = ((45, 1000), (40, 300), (15, 30))

GRADE_LIMITS = ((125, "S"), (110, "A"), (90, "B"), (75, "C"))
GRADE_HINT = "   ".join([f"{label} ≥{limit}" for limit, label in GRADE_LIMITS] + [f"D <{GRADE_LIMITS[-1][0]}"])
SCORE_GUIDE = (
    "全场表现和今日总结共用对位分。100 分为基准，可以超过 100。"
    "逐项比较本人和对方同职责，全场均值占半人权重。持续贡献看伤害与治疗（45），"
    "团战贡献看消灭参与、最后一击、助攻与阵亡（40），防护与目标看抵挡和争夺时间（15）。"
    "胜负、承伤、受到治疗均不直接加减分。字母由对位分分档，从高到低取首个满足的等级。"
    f"{GRADE_HINT}。不足三分钟不评级，参考分不能用于评优。"
    "尽力局仅标记完整对局中败方队内对位分第一且达到 A 或 S 的玩家，不加分。"
    "只解释程序给定的分数、评级和标记，不自行评定，不归咎队友，不将其等同于官方 MVP、团队属性或带飞指数。"
)


def grade(score: float | None) -> str:
    if score is None or not isfinite(score):
        return "—"
    return next((label for limit, label in GRADE_LIMITS if score >= limit), "D")


def score_text(score: float | None) -> str:
    if score is None or not isfinite(score):
        return "—"
    # Avoid displaying e.g. 125.0 A for an unrounded 124.97.
    rounded = round(score, 1)
    if grade(rounded) != grade(score):
        rounded = floor(score * 10) / 10
    return f"{rounded:.1f}"


def display_adjustments(score: float, deltas: tuple[float, ...]) -> tuple[float, ...]:
    """Round the three contributions together so they add up to the shown score."""
    scaled = [x * 10 for x in deltas]
    units = [floor(x) for x in scaled]
    remaining = round((float(score_text(score)) - 100) * 10) - sum(units)
    order = sorted(range(len(units)), key=lambda i: scaled[i] - units[i], reverse=True)
    for index in order[:remaining]:
        units[index] += 1
    return tuple(value / 10 for value in units)


def with_score_context(detail: dict, source: dict | None) -> dict:
    """Resolve the same mode and result on both pages without altering cached input."""
    source = source or {}
    mode = (detail.get("gameMode") or detail.get("game_mode") or source.get("gameMode")
            or source.get("game_mode") or source.get("_seasonSummaryMode") or "")
    match = dict(detail, gameMode=mode)
    if match.get("matchRet") is None and source.get("matchRet") is not None:
        match["matchRet"] = source["matchRet"]
    return match


@dataclass(frozen=True)
class MatchScores:
    # Object identity also works for anonymous reviews and duplicate display names.
    by_player: dict[int, float]
    complete: bool
    adjustments: dict[int, tuple[float, ...]]
    can_grade: bool
    effort: frozenset[int]

    def grade_for(self, player: dict) -> str:
        return grade(self.by_player.get(id(player))) if self.can_grade else "—"

    @property
    def provisional(self) -> bool:
        return not (self.complete and self.can_grade)


def _effort_leaders(teams, scores, result):
    # Results are reported from teammateList's perspective. A real tie shares first.
    side = {"-1": 0, "2": 0, "1": 1}.get(str(result))
    if side is None:
        return frozenset()
    team = teams[side]
    best = max(scores[id(player)] for player in team)
    if grade(best) not in ("S", "A"):
        return frozenset()
    return frozenset(id(player) for player in team if scores[id(player)] == best)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if isfinite(value) and value >= 0 else None


def _expected_size(mode: str, size: int) -> int:
    mode = mode.casefold()
    if "fight" in mode or "stadium" in mode or "角斗" in mode:
        return 0
    if "6v6" in mode or "v6" in mode:
        return 6
    if "5v5" in mode or mode.endswith(("preset", "open")):
        return 5
    return size if size in (5, 6) else 0


def _scoreboard(match: dict, role_of: Callable[[dict], str], mode: str):
    """Share roster, role and stat validation between grading and paired carry."""
    seconds = _number(match.get("gameTimeSec"))
    rosters = [match.get(side) or [] for side in SIDES]
    # Generic modes can be 5v5 or 6v6. Infer from the smaller original roster,
    # never downgrade two six-player rosters to 5v5 because of empty rows.
    size = _expected_size(str(mode or match.get("gameMode") or ""), min(map(len, rosters)))
    complete = bool(seconds and size)
    teams = [[], []]
    rows = []
    for side, team in enumerate(rosters):
        for player in team:
            if not isinstance(player, dict):
                complete = False
                continue
            raw = [player.get(key) for key in FIELDS]
            if raw[3] in (None, ""):
                raw[3] = player.get("finalBlows")
            values = [_number(value) for value in raw]
            # Only explicit zeros may be ignored as surplus scoreboard rows.
            if None in values:
                complete = False
            if not any(values):
                continue
            role = ROLES.get(str(role_of(player)).lower())
            if role is None:
                complete = False
            teams[side].append(player)
            rows.append((player, side, role, [v or 0.0 for v in values]))
    complete = complete and all(len(team) == size for team in teams)
    complete = complete and len({(side, role) for _, side, role, _ in rows}) == 6
    return seconds, teams, rows, complete


def score_match(match: dict[str, Any], role_of: Callable[[dict], str], *, mode: str = "") -> MatchScores:
    """Score both sides once. Partial scoreboards give estimates only, never carry credit."""
    seconds, teams, rows, complete = _scoreboard(match, role_of, mode)
    if not rows:
        return MatchScores({}, False, {}, False, frozenset())

    # Elimination participation is shared. Estimate its conversion from this lobby only.
    total_kills = sum(v[2] for _, _, _, v in rows)
    q = sum(v[3] for _, _, _, v in rows) / max(1, total_kills)
    per_ten = 600 / (seconds or 600)
    grouped = defaultdict(list)
    entries = []
    for player, side, role, (damage, healing, kills, final, assists, deaths, blocked, objective) in rows:
        parts = (
            (.35 * damage + .30 * healing) * per_ten,
            (100 * q * kills + 60 * final + 50 * assists - 50 * deaths) * per_ten,
            (.006 * blocked + .7 * objective) * per_ten,
        )
        entries.append((player, side, role, parts))
        if role:
            grouped[side, role].append(parts)

    averages = [sum(values) / len(rows) for values in zip(*(row[3] for row in entries))]
    scores, adjustments = {}, {}
    for player, side, role, parts in entries:
        rivals = grouped.get((1 - side, role), ())
        score = 100.0
        deltas = []
        for i, (weight, floor) in enumerate(DIMENSIONS):
            baseline = (parts[i] + sum(r[i] for r in rivals) + .5 * averages[i]) / (len(rivals) + 1.5)
            gap = parts[i] - baseline
            delta = weight * gap / (max(abs(baseline), floor) + abs(gap))
            deltas.append(delta)
            score += delta
        scores[id(player)] = score
        adjustments[id(player)] = tuple(deltas)
    can_grade = bool(seconds and seconds >= 180)
    effort = _effort_leaders(teams, scores, match.get("matchRet")) if complete and can_grade else frozenset()
    return MatchScores(scores, complete, adjustments, can_grade, effort)


def _carry_contribution(values: list[float], seconds: float) -> float:
    damage, healing, kills, final, assists, deaths, blocked, objective = values
    core = damage + .8 * healing + 100 * kills + 300 * final + 75 * assists
    # Scale defensive credit with actual production. A shield alone cannot
    # dominate the index. Damage taken and healing received earn no credit.
    defense = min(.05 * blocked + 5 * objective, .05 * core)
    # Penalize deaths per ten minutes without subtracting a flat amount that
    # could turn a small but positive contribution into a zero denominator.
    return (core + defense) / (1 + .03 * deaths * 600 / seconds)


def carry_points(match: dict, role_of: Callable[[dict], str], mode: str, result: Any) -> dict[str, float]:
    """Duration-weighted contribution relative to the lobby's role baseline."""
    if str(result) not in {"1", "0", "-1", "2"}:
        return {}
    seconds, _, rows, complete = _scoreboard(match, role_of, mode)
    if not complete or not seconds:
        return {}
    contributions = {}
    by_role = defaultdict(list)
    for player, _, role, values in rows:
        uid = str(player.get("bnetId") or "").strip()
        if not uid or uid == "0" or uid in contributions:
            return {}
        value = _carry_contribution(values, seconds)
        contributions[uid] = (role, value)
        by_role[role].append(value)

    # Both teams share a reference for each role. One lobby-average player
    # stabilizes small groups, especially the two tanks in a 5v5.
    mean = sum(value for _, value in contributions.values()) / len(rows)
    if not mean or not isfinite(mean):
        return {}
    reference = {role: (sum(group) + mean) / (len(group) + 1) for role, group in by_role.items()}
    return {uid: value / reference[role] * (seconds / 600)
            for uid, (role, value) in contributions.items()}


def add_carry_game(contact: dict, points: dict[str, float], me: str, partner: str) -> None:
    if me not in points or partner not in points or me == partner:
        return
    contact["carry_games"] = contact.get("carry_games", 0) + 1
    contact["carry_self"] = contact.get("carry_self", 0.0) + points[me]
    contact["carry_partner"] = contact.get("carry_partner", 0.0) + points[partner]


def carry_ratio(contact: dict) -> float | None:
    """No finite ratio exists when the target has no measured contribution."""
    if contact.get("ambiguous_id") or not contact.get("carry_self"):
        return None
    return 100 * contact["carry_partner"] / contact["carry_self"]


def carry_text(ratio: float | None) -> str:
    """Keep the summary column compact without capping large percentages."""
    if ratio is None or not isfinite(ratio):
        return "—"
    if 0 < ratio < .1:
        return "<0.1%"
    if ratio >= 100000:
        return f"{ratio:.2e}%"
    return f"{ratio:.1f}".removesuffix(".0") + "%"
