"""Simulated post-match nominations for the Dashen all-player report."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Iterator, Sequence

from .accolade_rules import HERO_STATS

# Match totals come from the scoreboard, even if the player switched heroes.
FINAL_HIT_GUID = "603482350067646507"
TOTALS = {
    "resistDamage": ("抵挡伤害量", 0.006, "603482350067648397"),
    "kill": ("消灭", 4.5, "603482350067646495"),
    "finalHit": ("最后一击", 8.5, FINAL_HIT_GUID),
    "cure": ("治疗量", 0.01, "603482350067646913"),
    "heroDamage": ("对英雄伤害量", 0.0075, "603482350067647671"),
    "targetCompetingTime": ("目标攻防时间", 0.7, "603482350067647261"),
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
    def display(self) -> str:
        if self.stat == "目标攻防时间":
            minutes, seconds = divmod(round(self.value), 60)
            return f"{minutes}:{seconds:02d}"
        if self.stat == "关灯开揍遮蔽视野时间":
            return f"{self.value:.1f} 秒"
        return f"{self.value:,.0f}"


def _positive(raw: Any) -> float:
    if isinstance(raw, bool):
        return 0
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if isfinite(number) and number > 0 else 0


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
    """Return two picks per side, and whether everyone had usable hero data."""
    by_id, by_name = {}, {}
    for detail in details:
        if not isinstance(detail, dict) or detail.get("success") is False:
            continue
        heroes = [h for h in detail.get("heroList") or [] if isinstance(h, dict) and _hero_id(h)
                  and isinstance(h.get("statMap"), dict) and h["statMap"]]
        if not heroes:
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
            if not isinstance(player, dict):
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
            best = max(_options(team, player, heroes, complete), key=lambda a: a.score, default=None)
            if best:
                ranked.append((best, player, heroes))
        if len(ranked) < 2:
            return [], False
        # Stable sort keeps scoreboard order on tied highlights.
        ranked.sort(key=lambda row: -row[0].score)
        for best, player, heroes in ranked[:2]:
            if not complete and heroes:
                best = max(_options(team, player, heroes, True), key=lambda a: a.score)
            picks.append(best)
    return picks, complete

