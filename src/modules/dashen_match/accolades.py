"""Simulated post-match nominations for the Dashen all-player report."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Iterator, Sequence

from .accolade_rules import HERO_STATS
from .scoreboard import likely_departure

# Match totals come from the scoreboard, even if the player switched heroes.
FINAL_HIT_GUID = "603482350067646507"
OBJECTIVE_TIME_GUID = "603482350067647261"
CONTEST_TIME_GUID = "603482350067648534"
OBJECTIVE_WEIGHT = 0.7
TOTALS = {
    "resistDamage": ("抵挡伤害量", 0.006, "603482350067648397"),
    "kill": ("消灭", 4.5, "603482350067646495"),
    "finalHit": ("最后一击", 8.5, FINAL_HIT_GUID),
    "cure": ("治疗量", 0.01, "603482350067646913"),
    "heroDamage": ("对英雄伤害量", 0.0075, "603482350067647671"),
}
TEAMS = (("teammateList", "teammate"), ("enemyList", "enemy"))


@dataclass(frozen=True)
class Accolade:
    team: str
    name: str
    hero: str
    stat: str
    guid: str
    value: float
    weight: float
    hero_stat: bool

    @property
    def score(self) -> float:
        # An estimate for comparing individual highlights, not an official score.
        return self.value * self.weight

    @property
    def rank_key(self) -> tuple[float, bool]:
        # Local tie-break only: prefer a hero-specific ability to a shared stat.
        exclusive = self.hero_stat and len(HERO_STATS[self.guid][2]) == 1
        return self.score, exclusive

    @property
    def display(self) -> str:
        if self.guid in (OBJECTIVE_TIME_GUID, CONTEST_TIME_GUID):
            minutes, seconds = divmod(round(self.value), 60)
            return f"{minutes}:{seconds:02d}"
        if self.stat == "关灯开揍遮蔽视野时间":
            return f"{self.value:.1f} 秒"
        return f"{self.value:,.0f}"


def _nonnegative(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number >= 0 else None


def _positive(raw: Any) -> float:
    return _nonnegative(raw) or 0


def _objective_time(heroes: list[dict]) -> float | None:
    """Only total raw objective seconds when every played hero reports them."""
    if not heroes:
        return None
    total = 0.0
    for hero in heroes:
        stats = hero["statMap"]
        seconds = _nonnegative(stats.get(OBJECTIVE_TIME_GUID, stats.get(int(OBJECTIVE_TIME_GUID))))
        if seconds is None:
            return None
        total += seconds
    return total if isfinite(total) else None


def _hero_id(row: dict) -> str:
    hero = str(row.get("heroGuid") or row.get("heroId") or "").strip()
    if hero.lower().startswith("0x"):
        try:
            return str(int(hero, 16))
        except ValueError:
            return ""
    return hero


def _options(team: str, player: dict, heroes: list[dict], include_skills: bool) -> Iterator[Accolade]:
    name = player["name"]
    main = _hero_id(player)
    if not main and heroes:
        main = _hero_id(max(heroes, key=lambda h: _positive(h["statMap"].get("603482350067646497"))))
    for key, (label, weight, guid) in TOTALS.items():
        raw = player.get(key)
        if key == "finalHit" and raw in (None, ""):
            raw = player.get("finalBlows")
        value = _positive(raw)
        if value:
            yield Accolade(team, name, main, label, guid, value, weight, False)
    # Dashen's scoreboard reports contest time. Keep it as a labelled proxy
    # when objective time is unavailable, never sum the two counters.
    objective = _objective_time(heroes) if include_skills else None
    if objective is None:
        if contest := _positive(player.get("targetCompetingTime")):
            yield Accolade(team, name, main, "目标争夺时间", CONTEST_TIME_GUID, contest, OBJECTIVE_WEIGHT, False)
    elif objective:
        yield Accolade(team, name, main, "目标攻防时间", OBJECTIVE_TIME_GUID, objective, OBJECTIVE_WEIGHT, False)
    if include_skills:
        for hero in heroes:
            hero_id = _hero_id(hero)
            for guid, raw in hero["statMap"].items():
                rule = HERO_STATS.get(str(guid))
                if rule and hero_id in rule[2] and (value := _positive(raw)):
                    yield Accolade(team, name, hero_id, rule[0], str(guid), value, rule[1], True)


def _identity(row: dict) -> tuple[str, str]:
    uid = str(row.get("bnetId") or row.get("bnet_id") or "").strip()
    tag = str(row.get("name") or row.get("battletag") or "").strip().casefold()
    return (uid if uid != "0" else ""), tag


def select_accolades(match: dict, details: Sequence[dict]) -> tuple[list[Accolade], bool]:
    """Return two picks per side and whether all active players had usable hero data."""
    by_id, by_name = {}, {}
    for detail in details:
        if not isinstance(detail, dict) or detail.get("success") is False:
            continue
        # Keep empty hero rows so a partial objective time cannot look complete.
        heroes = [
            h if isinstance(h.get("statMap"), dict) else {**h, "statMap": {}}
            for h in detail.get("heroList") or [] if isinstance(h, dict) and _hero_id(h)
        ]
        if not any(h["statMap"] for h in heroes):
            continue
        uid, name = _identity(detail)
        team = detail.get("team_type")
        if uid:
            by_id[team, uid] = (detail.get("name"), heroes)
        if name:
            by_name[team, name] = (uid, heroes)

    seen_ids, seen_tags = set(), set()
    sides = {}
    for key, team in TEAMS:
        sides[team] = []
        for seat, player in enumerate(match.get(key) or [], start=1):
            # The report lists leavers separately. Their missing stats must not
            # disable hero scoring for active players or reserve a returning player's ID.
            if not isinstance(player, dict) or likely_departure(player):
                continue
            uid, name = _identity(player)
            if not (uid or name) or uid in seen_ids or name in seen_tags:
                continue
            if uid:
                seen_ids.add(uid)
            if "#" in name or not uid:
                seen_tags.add(name)
            detail_name, heroes = by_id.get((team, uid), ("", []))
            if not heroes:
                other_id, rows = by_name.get((team, name), ("", []))
                heroes = rows if not uid or not other_id or uid == other_id else []
            label = str(player.get("name") or player.get("battletag") or detail_name or "").strip()
            sides[team].append(({**player, "name": label or f"队员 {seat:02d}"}, heroes))

    # A missing personal report must not give players with public stats an
    # advantage. In that case use skills for display only after picking both sides.
    complete = all(heroes for side in sides.values() for _, heroes in side)
    picks = []
    for team, side in sides.items():
        ranked = []
        for player, heroes in side:
            best = max(_options(team, player, heroes, complete), key=lambda a: a.rank_key, default=None)
            if best:
                ranked.append((best, player, heroes))
        if len(ranked) < 2:
            return [], False
        # Stable sorting preserves scoreboard order when both criteria tie.
        ranked.sort(key=lambda row: row[0].rank_key, reverse=True)
        for best, player, heroes in ranked[:2]:
            if not complete and heroes:
                best = max(_options(team, player, heroes, True), key=lambda a: a.rank_key, default=best)
            picks.append(best)
    return picks, complete

