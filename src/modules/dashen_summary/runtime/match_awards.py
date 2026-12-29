"""Deterministic, sample-aware awards. Scores describe visible statistics only."""
from math import isfinite
from statistics import mean

from ...match_performance import grade as grade

METRICS = {
    "finalHit": ("最后一击", 1), "heroDamage": ("伤害", 1),
    "death": ("死亡", -1), "cure": ("治疗", 1),
    "resistDamage": ("阻挡", 1), "assist": ("助攻", 1),
}
WEIGHTS = {
    "Damage": {"finalHit": .35, "heroDamage": .30, "death": .25, "assist": .10},
    "Tank": {"finalHit": .20, "heroDamage": .20, "death": .30, "resistDamage": .20, "assist": .10},
    "Support": {"finalHit": .10, "heroDamage": .10, "death": .25, "cure": .40, "assist": .15},
}

def rates(player, seconds):
    if seconds < 180:
        return {}
    result = {}
    for key in METRICS:
        raw = player.get(key)
        if raw is None and key == "finalHit":
            raw = player.get("finalBlows")
        try:
            value = float(raw)
        except (ValueError, TypeError):
            continue
        if isfinite(value) and value >= 0:
            result[key] = value * 600 / seconds
    return result


# Minimum comparison scales in per-10-minute units, to damp near-zero gaps.
LOBBY_SCALES = {"finalHit": 4, "heroDamage": 3000, "death": 4,
                "cure": 3000, "resistDamage": 3000, "assist": 4}


def lobby_metric_score(key, current, values):
    scores = []
    for peer in values:
        scale = max(LOBBY_SCALES[key], (current + peer) / 2)
        gap = METRICS[key][1] * (current - peer) / scale
        # Half the maximum adjustment at a gap of 25% of the comparison scale.
        scores.append(50 + 35 * gap / (.25 + abs(gap)))
    return sum(scores) / len(scores)


def compare(record, references, minimum, *, lobby=False):
    """Compare lobby margins or rank against a personal reference sample."""
    weighted, mass, evidence = 0., 0., []
    weights = WEIGHTS.get(record["role"], {})
    for key, weight in weights.items():
        if key not in record["rates"]:
            continue
        values = [r["rates"][key] for r in references if key in r["rates"]]
        if len(values) < minimum:
            continue
        current = record["rates"][key]
        direction = METRICS[key][1]
        if lobby:
            percentile = lobby_metric_score(key, current, values)
        else:
            wins = sum(direction * (current - v) > 0 for v in values)
            ties = sum(current == v for v in values)
            percentile = 100 * (wins + .5 * ties + 2) / (len(values) + 4)
        weighted += percentile * weight
        mass += weight
        evidence.append({"key": key, "value": current, "baseline": mean(values), "score": percentile})
    if len(evidence) < 3 or "death" not in {e["key"] for e in evidence} or mass < .6:
        return None
    return weighted / mass, sorted(evidence, key=lambda e: e["score"], reverse=True)


def team_strength(allies, opponents):
    """Return own share and whether only team totals were usable. Never use the result."""
    players = allies + opponents
    if min(len(allies), len(opponents)) < 5:
        return None

    def share(a, b):
        return 100 * a / (a + b) if a + b else 50

    # Per-10 rates have the same denominator within this match.
    def total(team, key):
        return sum(player["rates"][key] for player in team)

    if any(not {"finalHit", "heroDamage"} <= player["rates"].keys() for player in players):
        return None
    if not any(p["rates"]["heroDamage"] or p["rates"]["finalHit"] for p in players):
        return None
    team = sum(weight * share(total(allies, key), total(opponents, key))
               for key, weight in (("finalHit", .6), ("heroDamage", .4)))
    if len(allies) != len(opponents) or len(allies) > 6:
        return team, True
    scores = []
    for player in players:
        peers = [other for other in players if other is not player and other["role"] == player["role"]]
        comparison = compare(player, peers, 1, lobby=True)
        if comparison is None:
            return team, True
        scores.append(comparison[0])
    split = len(allies)
    personal = share(sum(scores[:split]), sum(scores[split:]))
    return .7 * team + .3 * personal, False


def strength_label(own, imbalance):
    if 47 <= own < 53:
        if imbalance >= 12:
            return "正反手教育"
        if imbalance >= 8:
            return "强弱交替"
        if imbalance >= 4:
            return "互有胜负"
        return "势均力敌"
    for threshold, label in ((60, "全面碾压"), (56, "整体碾压"), (53, "占据上风"),
                             (44, "不敌强手"), (40, "整体受压")):
        if own >= threshold:
            return label
    return "全面溃败"


def standout_match_keys(evaluated):
    """Reserve rainbow borders for exceptional scores in this report."""
    scores = {record_key(entry): entry["score"] for entry in evaluated
              if not entry.get("provisional") and entry.get("score") is not None}
    if not scores:
        return set()
    ordered = sorted(scores.values(), reverse=True)
    limit = max(1, len(ordered) // 25)
    cutoff = ordered[limit] if len(ordered) > limit else float("-inf")
    # A tie across the quota boundary has no unique standout.
    return {key for key, score in scores.items() if score >= 135 and score > cutoff}


def compare_season(record):
    baseline = record.get("season_baseline")
    if not baseline or not record.get("single_hero"):
        return None
    weights = WEIGHTS.get(record["role"], {})
    for unit in ("per10", "per_game"):
        values = baseline["units"][unit]["core"]
        evidence, weighted, mass = [], 0., 0.
        for key, weight in weights.items():
            if key not in record["rates"] or key not in values:
                continue
            reference = values[key]
            current = record["rates"][key] * (record["seconds"] / 600 if unit == "per_game" else 1)
            if reference <= 0:
                continue
            change = METRICS[key][1] * (current - reference) / reference
            score = max(10, min(90, 50 + 40 * change))
            weighted += score * weight
            mass += weight
            evidence.append({"key":key, "value":current, "baseline":reference, "score":score, "unit":unit})
        if len(evidence) >= 3 and any(e["key"] == "death" for e in evidence) and mass >= .6:
            score = weighted / mass
            # Hero-specific improvements contribute, capped so one skill cannot dominate.
            features = record.get("feature_evidence", [])[:3]
            if features:
                feature_score = sum(e["score"] for e in features)/len(features)
                score = .8 * score + .2 * feature_score
            return score, sorted(evidence, key=lambda e:e["score"], reverse=True)
    return None


def record_key(record):
    return str(record["match"].get("matchId") or record["match"].get("beginTs") or "")


def _best_comparison(best, evaluated):
    """Pick comparison rows for the card after the match score has chosen the winner."""
    peers = best.get("peers") or []
    if peers:
        result = compare(best, peers, 1, lobby=True)
        if result:
            return "lobby", len(peers), result[1]
    result = compare_season(best)
    if result:
        return "season", best["season_baseline"]["sample_count"], result[1]
    if best.get("single_hero"):
        refs = [r for r in evaluated if r is not best and r.get("single_hero")
                and r["hero_guid"] == best["hero_guid"] and r["mode"] == best["mode"]]
        if len(refs) >= 2:
            result = compare(best, refs, 2)
            if result:
                return "session", len(refs), result[1]
    return None, 0, []


def select_awards(records, history):
    best, breakthrough, session_progress = None, None, None
    evaluated = []
    # Keep every timeline record, but exclude estimates from awards and comparisons.
    eligible = [r for r in records if not r.get("provisional") and r.get("match_score") is not None]
    history = [r for r in history if not r.get("provisional")]
    for record in eligible:
        # History can explain a breakthrough, never replace the match score.
        score = record["match_score"]
        candidate = dict(record, score=score, source="match")
        evaluated.append(candidate)
        if best is None or score > best["score"]:
            best = candidate
        if not record.get("single_hero"):
            continue
        refs = [r for r in history if r.get("single_hero") and r["hero_guid"] == record["hero_guid"]
                and r["mode"] == record["mode"] and r["timestamp"] < record["period_start"]]
        result = compare(record, refs, 5)
        if result and result[0] > 55:
            score, evidence = result
            candidate = dict(record, score=score, evidence=evidence, sample_count=len(refs), source="history")
            if breakthrough is None or score > breakthrough["score"]:
                breakthrough = candidate
        if result is None:
            season_result = compare_season(record)
            if season_result and season_result[0] > 55:
                score, evidence = season_result
                candidate = dict(record, score=score, evidence=evidence, sample_count=record["season_baseline"]["sample_count"], source="season")
                if breakthrough is None or score > breakthrough["score"]:
                    breakthrough = candidate
            refs = [r for r in eligible if r.get("single_hero") and r["hero_guid"] == record["hero_guid"]
                    and r["mode"] == record["mode"] and r["timestamp"] < record["timestamp"]]
            local_result = compare(record, refs, 3)
            if local_result and local_result[0] > 55:
                score, evidence = local_result
                candidate = dict(record, score=score, evidence=evidence, sample_count=len(refs), source="session_progress")
                if session_progress is None or score > session_progress["score"]:
                    session_progress = candidate
    if best:
        best["evaluation_source"], best["sample_count"], best["evidence"] = _best_comparison(best, evaluated)
    # Never pretend a session standout is a historical breakthrough.
    fallback = dict(best, source="spotlight") if best else None
    return {"best": best, "breakthrough": breakthrough or session_progress or fallback,
            "evaluated": evaluated, "records": records}
