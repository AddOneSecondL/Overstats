"""Render a fictional player with the same layout as a live profile."""
import base64
import json
import time
from functools import lru_cache

from ..modules.dashen_profile.engine import (
    HeroBillboardEntry, HeroUsageRow, ProfileRenderContext, RolePanelEntry,
)
from ..modules.dashen_profile.render import _load_ow_config, render_profile_summary
from ..modules.query_tool import get_cached_asset_path


@lru_cache(maxsize=1)
def sample_bytes():
    config = _load_ow_config()
    heroes = {h["name"]: h for h in config.get("heroList", []) if h.get("name")}
    maps = {m["name"]: m.get("guid") for m in config.get("mapList", []) if m.get("name")}
    rows = []
    for i, name in enumerate(("安娜", "源氏", "猎空", "天使", "温斯顿", "半藏", "黑百合", "死神", "禅雅塔", "法老之鹰")):
        guid = str(heroes.get(name, {}).get("heroGuid") or name)
        games = 93 - i * 9
        wins = round(games * (0.48 + (i * 7 % 13) / 100))
        rows.append(HeroUsageRow({"heroName": name}, guid, 95 - 8 * i, games * 586,
                                 games, wins, round(wins * 100 / games, 1)))
    roles = tuple(RolePanelEntry(role, score, tier, peak, "1", games, wins)
                  for role, score, tier, peak, games, wins in (
                      ("tank", 397, "3", 449, 42, 21), ("dps", 448, "2", 499, 96, 54),
                      ("healer", 496, "4", 499, 186, 103), ("open", 297, "3", 399, 14, 6)))
    now = int(time.time())
    matches = []
    names = ("国王大道", "漓江塔", "尼泊尔", "好莱坞", "多拉多", "花村", "努巴尼", "伊利奥斯")
    for i in range(24):
        name = names[i % len(names)]
        won = i % 5 in (0, 2, 3)
        matches.append(dict(mapGuid=maps.get(name), mapName=name, heroGuid=rows[i % 10].hero_guid,
                            gameMode="leisure" if i % 3 else "sport", beginTs=now - 1340 * (i + 1),
                            matchRet=1 if won else -1, teamScore=3 if won else 1, opponentScore=1 if won else 3))
    data = dict(
        presetsSummaryData=dict(aveKill=18.4, aveHeroDamage=8120, aveCure=4210, aveResistDamage=1860,
                                aveDeath=5, serverMapCountData=dict(kill=15, damage=6100, cure=3320,
                                resistDamage=2250, death=7, maxKill=30, maxDamage=13000, maxCure=9000, maxResistDamage=6000)),
        recentMatchCount=dict(aveKill=21.1, aveDamage=9250, aveCure=3600, aveResistDamage=2200, aveDeath=6),
        gameAction=dict(comment="优秀", getHonorsCnt=37, sendHonorsCnt=52, reportedCnt=1),
        userProvinceRankList=[dict(roleType=r.role_type, province="上海", rankNum=12 + 9*i) for i, r in enumerate(roles)],
    )
    avatar = get_cached_asset_path(heroes.get("安娜", {}).get("icon") or "", category="heroes")
    context = ProfileRenderContext(
        profile_card={}, sport_payload={}, leisure_payload={}, resolved_name="Player",
        battletag="Player", battlenum="12345", title="示例数据", level=3, game_time=836.5,
        logical_season=22, quick_mode=True, avatar_bytes=avatar.read_bytes() if avatar else None,
        selected_payload=data, role_entries=roles, hero_title="英雄使用榜（休闲）",
        hero_rows=tuple(rows), top_heroes=tuple(rows[:3]), recent_matches=tuple(matches),
        leftover_open_billboards=tuple(HeroBillboardEntry(r.hero_guid, "上海", 24+i) for i,r in enumerate(rows[:5])),
        leftover_preset_billboards=tuple(HeroBillboardEntry(r.hero_guid, "上海", 40+i) for i,r in enumerate(rows[5:])),
    )
    regions = []
    image = render_profile_summary(context, regions=regions)
    return json.dumps(dict(ok=True, image=base64.b64encode(image.content).decode("ascii"), regions=regions)).encode()
