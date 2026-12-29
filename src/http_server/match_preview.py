"""Browser-only match views. Keep upstream player records on the server."""
import asyncio
from dataclasses import replace
import base64
import logging
import math
import re
import time

from ..modules.stat_icons import stat_icon_key, stat_icon_png
from ..modules.errors import ModuleError
from ..modules.dashen_match import DashenMatchQuery
from ..modules.dashen_match import service as matches
from ..modules.dashen_match.render import (
    _format_duration, _role_label, _sort_players, _rank_label, _role_type, _find_map,
    MATCH_LIST_STAT_KEYS, MATCH_LIST_MAX_FLAGS, _match_list_baselines, _match_stat_number,
    _extract_match_detail_data, _load_ow_config, _mode_label, _resolve_player_hero,
)
from ..modules.dashen_match.enhanced_render import GAME_TIME_GUID, KILL_GUID, ASSIST_GUID, DEATH_GUID, FINAL_HIT_GUID, _hero_stat_rows, _match_stat
from ..modules.preview_progress import report


def _row(match, config):
    hero = _resolve_player_hero(config, match)
    map_info = _find_map(config, match.get("mapGuid") or match.get("mapId"))
    rank = match.get("rankInfo") or match.get("rank_info")
    kind = "fight" if "fight" in str(match.get("gameMode")).lower() else "normal"
    return {
        "stats": {key: _match_stat_number(match, key) for key in MATCH_LIST_STAT_KEYS},
        "best": [key for key, flag in MATCH_LIST_MAX_FLAGS.items() if match.get(flag) is True],
        "role": _role_type(match, hero), "mapMode": map_info.get("mode") or "",
        "rank": _rank_label(rank, mode=kind) if rank else "",
        "id": str(match.get("matchId") or ""),
        "map": matches.map_name_for_match(match),
        "mode": _mode_label(match)[0],
        "hero": hero.get("name") or "",
        "time": match.get("beginTs"),
        "result": {"1": "胜利", "0": "平局", "-1": "失败", "2": "失败"}.get(str(match.get("matchRet")), "—"),
    }


def _image(rendered):
    return "data:" + rendered.media_type + ";base64," + base64.b64encode(rendered.content).decode("ascii")


def _number(value):
    try:
        number = float(value)
        return round(number) if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _interactive_match(root, focus, personal):
    config = _load_ow_config()
    icons = {}

    def icon(label, guid="", hero=""):
        key = stat_icon_key(label, guid=guid, hero=hero) or "generic"
        if key not in icons:
            icons[key] = "data:image/png;base64," + base64.b64encode(stat_icon_png(None if key == "generic" else key)).decode("ascii")
        return key

    columns = {"kill": ("消灭", KILL_GUID), "assist": ("助攻", ASSIST_GUID),
               "death": ("阵亡", DEATH_GUID), "finalHit": ("最后一击", FINAL_HIT_GUID),
               "heroDamage": ("伤害",), "cure": ("治疗",), "resistDamage": ("抵挡",),
               "soloKills": ("单独消灭",), "damageTaken": ("承受伤害",),
               "healingTaken": ("受到治疗",), "targetCompetingTime": ("目标争夺时间",)}
    column_icons = {key: icon(*args) for key, args in columns.items()}
    teams = []
    for key in ("teammateList", "enemyList"):
        rows = []
        for player in _sort_players(root.get(key) or [], config):
            hero = _resolve_player_hero(config, player)
            # Explicit display fields only. Never serialize the upstream player object.
            rows.append({
                "name": str(player.get("name") or player.get("battletag") or "匿名玩家").split("#")[0],
                "hero": hero.get("name") or "",
                "role": _role_label(player, hero),
                "focus": bool(focus and player == focus),
                "stats": {k: _number(_match_stat(player, k)) for k in (
                    "kill", "assist", "death", "heroDamage", "cure", "resistDamage",
                    "finalHit", "soloKills", "damageTaken", "healingTaken", "targetCompetingTime",
                )},
            })
        teams.append(rows)
    heroes = []
    for hero in personal["heroList"]:
        rows = _hero_stat_rows(config, hero, rank_info=personal["rankInfo"])
        metrics = []
        for row in rows:
            if row["label"] == row["guid"]:
                continue
            metric = {key: row[key] for key in ("label", "value_text", "avg_text", "avg_ratio")}
            metric["icon"] = icon(row["label"], row["guid"], row.get("hero_guid"))
            metric["lowerIsBetter"] = row.get("lower_is_better", False)
            if row["guid"] == GAME_TIME_GUID:
                metric["value_text"] = _format_duration(_number(hero["statMap"][GAME_TIME_GUID]))
            metrics.append(metric)
        heroes.append({
            "name": _resolve_player_hero(config, hero).get("name") or "未知英雄",
            "seconds": _number((hero.get("statMap") or {}).get(GAME_TIME_GUID)) or 0,
            "metrics": metrics,
        })
    return {
        "icons": icons, "columnIcons": column_icons,
        "teams": teams, "heroes": sorted(heroes, key=lambda h: -h["seconds"]),
        "score": [_number(root.get(k)) for k in ("teamScore", "opponentScore")],
        "duration": _format_duration(root.get("gameTimeSec")),
    }


def _review_data(root, focus):
    # The model needs the scoreboard and hero statistics, never the player identities.
    result = {k: root[k] for k in ("mapGuid", "matchRet", "teamScore", "opponentScore", "gameTimeSec") if k in root}
    for side, label in (("teammateList", "队友"), ("enemyList", "对手")):
        result[side] = []
        for index, player in enumerate(root.get(side) or [], 1):
            alias = "本人" if player == focus else f"{label}{index}"
            stats = {k: v for k, v in player.items() if k in {
                "kill", "assist", "death", "finalHit", "finalBlows", "soloKills", "targetCompetingTime",
                "heroDamage", "damageTaken", "cure", "healingTaken", "resistDamage", "roleType",
                "heroGuid", "heroId", "heroList", "role", "position",
            }}
            result[side].append({**stats, "name": alias})
    return result


async def preview_match(body, *, client=None, role="", name=""):
    try:
        return await _load_match(body, client=client, role=role, name=name)
    except ModuleError as exc:
        if exc.error == "invalid_match_filter":
            return {"ok": False, "message": exc.message}
        return {"ok": False, "message": "对局查询失败，请检查账号与网络后重试"}
    except Exception:
        # Upstream errors may include the full authenticated request URL.
        return {"ok": False, "message": "对局查询失败，请检查账号与网络后重试"}


async def _load_match(body, *, client, role, name):
    match_id = body.get("match_id", "")
    review = body.get("review", False)
    if (not isinstance(match_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{0,160}", match_id)
            or type(review) is not bool or (review and not match_id)):
        return {"ok": False, "message": "请检查对局编号"}
    module = matches.DashenMatchModule(api_client=client)
    report("正在读取玩家信息", 1)
    card = {}
    if client is not None:
        query = DashenMatchQuery(customer_token="local-self-" + role)
        try:
            data = (await client.query_card(query.customer_token)).get("data")
            card = data if isinstance(data, dict) else {}
            name = card.get("name") or name
            role = str(card.get("bnetId") or role)
        except Exception:
            pass  # The selected account can still read its own matches.
    else:
        query, player = await module._resolve_query(DashenMatchQuery(
            customer_token=str(body.get("customer_token") or "").strip(),
            bnet_id=str(body.get("bnet_id") or "").strip(),
        ))
        name = (player.full_id if player else "") or query.bnet_id
        role = str(player.bnet_id if player else "")
    if not match_id:
        report("正在获取近期对局", 4)
        limit = body.get("limit", 20)
        page = body.get("page", 1)
        filters = body.get("filters", {})
        if (type(page) is not int or page < 1 or type(limit) is not int or not 1 <= limit <= 20 or not isinstance(filters, dict)
                or set(filters) - {"map", "hero", "role", "mode", "map_mode", "sort", "result", "sameplay", "sameplay_token"}
                or filters.get("result", "") not in ("", "胜利", "失败", "平局")
                or not all(isinstance(v, str) and len(v) <= 256 for v in filters.values())):
            return {"ok": False, "message": "请检查对局默认参数"}
        filters = dict(filters)
        peer_id = filters.pop("sameplay", "").strip().replace("＃", "#")
        peer_token = filters.pop("sameplay_token", "").strip()
        if peer_id and peer_token:
            return {"ok": False, "message": "同玩玩家只需填写一种查询方式"}
        outcome = filters.pop("result", "")
        if outcome:
            filters["_result"] = outcome
        query = replace(query, target_count=limit, filters=filters,
                        include_fight=body.get("include_fight", True) is True,
                        include_previous_season=body.get("include_previous_season", True) is True)
        if peer_id or peer_token:
            from .sameplay_preview import shared_page
            rows, more = await shared_page(module.requests, query, role, name, peer_id, peer_token, page)
        else:
            rows, more = await module.requests.preview_page(query, page)
        config = _load_ow_config()
        return {"ok": True, "page": page, "more": more, "baselines": _match_list_baselines(rows),
                "rows": [_row(m, config) for m in rows if m.get("matchId")]}

    report("正在获取单场对局", 3)
    detail = await module._get_match_detail_direct(query.customer_token, match_id)
    root = _extract_match_detail_data(detail.payload)
    if not detail.payload or not root:
        return {"ok": False, "message": "无法读取这场对局，请检查账号和对局编号"}
    identity = dict(query_full_id=name, query_bnet_id=role, query_customer_token=query.customer_token)
    focus = module._find_focus_player(root, **identity)
    heroes = root.get("heroList") or focus.get("heroList") or []
    personal = {"heroList": heroes, "rankInfo": focus.get("rankInfo") or {}}

    async def load_render_card():
        if client is None:
            data = (await module._try_fetch_player_card(query.customer_token)).get("data")
            return data if isinstance(data, dict) else {}
        if card.get("icon"):
            # Own-account queries bypass the shared player cache.
            try:
                await client.get_icon(card["icon"])
            except Exception:
                pass  # The name and appreciation level still work without a portrait.
        return card

    if review:
        if detail.match_kind == "fight":
            return {"ok": False, "message": "角斗领域暂不支持 AI 锐评"}
        if not focus:
            return {"ok": False, "message": "未识别到本场玩家，无法生成个人锐评"}
        report("正在分析双方表现", 6)
        anonymous = _review_data(root, focus)
        analysis = await module._build_ai_analysis(
            match_data=anonymous, target_id="本人",
            all_player_details=[dict(personal, name="本人", team_type="teammate")],
        )
        data = analysis.get("json") or {}
        sections = [("本场表现", data.get("general_summary") or data.get("summary")),
                    ("胜负关键", data.get("key_to_win_loss")), ("个人评价", data.get("evaluation")),
                    ("下一场", data.get("extra"))]
        parts = [[k, v] for k, v in sections if isinstance(v, str) and v.strip()]
        if not parts or data.get("error"):
            return {"ok": False, "message": "锐评暂不可用，请检查服务端 AI 配置或稍后重试"}
        # Keep the text view available even when artwork is unavailable. Player
        # identity is added locally only after the anonymous model request.
        result = {"ok": True, "sections": parts}
        report("正在绘制锐评战报", 7)
        profile = await load_render_card()

        def render_review():
            review_data = dict(data, generated_at=time.strftime("%Y-%m-%d %H:%M"), has_ai=True)
            review_data.pop("lineup", None)  # Only the bot fetches verified Nexon comparisons.
            return _image(matches.render_analysis_report(
                review_data,
                match_data=anonymous,
                player_card=profile,
                player_name=matches._safe_display_identity(profile.get("name")) or focus.get("name") or "本人",
                target_hero_images=matches.build_target_hero_icons(heroes, size=64),
                map_name=matches.map_name_for_match(root),
                match_result=module._match_result_text(root),
                footer_source=analysis.get("footer_source"),
            ))

        try:
            result["review"] = await asyncio.to_thread(render_review)
        except Exception as exc:
            logging.getLogger("overstats").warning("Review image unavailable (%s)", type(exc).__name__)
        return result

    from ..client.apiclient import dashen_api_client
    recorder = dashen_api_client.match_detail_recorder
    if recorder and heroes and detail.match_kind == "normal":
        await recorder.flush()

    if heroes:
        card = await load_render_card()

    def render():
        regions = {"board": [], "personal": []}
        board = matches.render_match_detail(root, source_match=root, regions=regions["board"], **identity)
        player = matches.render_player_hero_detail(
            matches._safe_display_identity(card.get("name")) or focus.get("name") or name or "本场玩家", personal,
            match_game_time_sec=root.get("gameTimeSec"), regions=regions["personal"],
            player_card=card, map_guid=root.get("mapGuid"),
        ) if heroes else None
        ai_ready = bool(str(getattr(matches.app_config, "ANALYSIS_BASE_URL", "") or "").strip()
                        and matches._sanitize_api_key(getattr(matches.app_config, "ANALYSIS_API_KEY", "")))
        return {"ok": True, "regions": regions, "interactive": _interactive_match(root, focus, personal),
                "board": _image(board), "personal": _image(player) if player else None,
                "ai_ready": ai_ready, "scores": matches.calculate_match_scores(root),
                "fight": detail.match_kind == "fight", "map": matches.map_name_for_match(root),
                "mapId": str(root.get("mapGuid") or "")}

    report("正在绘制战绩与个人数据", 7)
    return await asyncio.to_thread(render)
