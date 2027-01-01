from __future__ import annotations

import asyncio
import base64
import copy
from collections import OrderedDict
from dataclasses import dataclass, field
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

try:
    from overstats.config import config as app_config
    from overstats.src.client.apiclient import DashenAPIClient
    from overstats.src.constants.ranks import get_rank_score
    from overstats.src.modules.bnet_search import BnetSearchModule, BnetSearchResult, bnet_search_module
    from overstats.src.modules.errors import ModuleError
    from overstats.src.modules.risk_status import RiskStatus, parse_risk_status
except ModuleNotFoundError:
    from config import config as app_config
    from src.client.apiclient import DashenAPIClient
    from src.constants.ranks import get_rank_score
    from src.modules.bnet_search import BnetSearchModule, BnetSearchResult, bnet_search_module
    from src.modules.errors import ModuleError
    from src.modules.risk_status import RiskStatus, parse_risk_status
from ..analysis_common import build_async_client as build_analysis_async_client
from ..analysis_common import get_analysis_proxy

from ..match_performance import with_score_context
from .nexon import team_report
from .review import assemble_review, checked_comments, prepare_review
from .scoreboard import active_match, result_code
from .enhanced_render import (
    build_carry_index_data,
    build_target_hero_icons,
    calculate_match_scores,
    decorate_rendered_image_header,
    map_name_for_match,
    render_all_players_waterfall,
    render_analysis_report,
    render_player_hero_detail,
)
from .render import (
    RenderedImage,
    _extract_match_detail_data,
    _load_ow_config,
    _sort_players,
    render_match_detail,
    render_match_list,
)
from .requests import DashenMatchDetail, DashenMatchQuery, DashenMatchRequests


PLAYER_TOKEN_CACHE_TTL = 600
PLAYER_TOKEN_CACHE_MAX = 512
PLAYER_DETAIL_CACHE_TTL = 1800
PLAYER_DETAIL_CACHE_MAX = 512
PLAYER_CARD_CACHE_TTL = 1800
PLAYER_CARD_CACHE_MAX = 512
REPLY_CONTEXT_CACHE_TTL = 1800
REPLY_CONTEXT_CACHE_MAX = 256
UNKNOWN_PLAYER_LABEL = "未知玩家"

_CACHE_LOCK = threading.RLock()
_PLAYER_TOKEN_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_PLAYER_DETAIL_CACHE: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()
_PLAYER_CARD_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_REPLY_CONTEXT_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_REVIEW_CACHE = OrderedDict()


def _cache_get(cache: OrderedDict, key: Any) -> Any:
    with _CACHE_LOCK:
        item = cache.get(key)
        if not isinstance(item, dict):
            return None
        if time.time() >= float(item.get("expiry", 0) or 0):
            cache.pop(key, None)
            return None
        try:
            cache.move_to_end(key)
        except Exception:
            pass
        return item.get("value")


def _cache_put(cache: OrderedDict, key: Any, value: Any, *, ttl: int, max_size: int) -> None:
    with _CACHE_LOCK:
        now = time.time()
        cache[key] = {"value": value, "created_at": now, "expiry": now + max(1, int(ttl))}
        try:
            cache.move_to_end(key)
        except Exception:
            pass
        while len(cache) > max_size:
            cache.popitem(last=False)


def _sanitize_api_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text or "replace-with-your" in text.lower():
        return ""
    return text


def _analysis_model_for_base_url(base_url: str) -> str:
    normalized = str(base_url or "").strip().lower()
    if "generativelanguage.googleapis.com" in normalized or "googleapis.com" in normalized:
        return str(getattr(app_config, "ANALYSIS_GOOGLE_MODEL", "gemini-3.1-flash-lite-preview") or "gemini-3.1-flash-lite-preview")
    if "deepseek" in normalized:
        return str(getattr(app_config, "ANALYSIS_DEEPSEEK_MODEL", "deepseek-chat") or "deepseek-chat")
    return str(getattr(app_config, "ANALYSIS_OPENAI_MODEL", "gpt-4o-mini") or "gpt-4o-mini")


def _resolved_payload(resolved: Optional[BnetSearchResult]) -> Optional[Dict[str, Any]]:
    if not resolved:
        return None
    return {
        "query": resolved.query,
        "full_id": resolved.full_id,
        "bnet_id": resolved.bnet_id,
        "has_customer_token": bool(resolved.customer_token),
    }


def _safe_display_identity(value: Any) -> str:
    """Return a player label only when it cannot be a rendered token label."""

    text = str(value or "").strip()
    lowered = text.casefold()
    if lowered.startswith(("token:", "ctoken:", "customer_token:", "customer-token:", "customer:")):
        return ""
    return text


def _image_reply(rendered: RenderedImage) -> Dict[str, Any]:
    return {
        "type": "image",
        "media_type": rendered.media_type,
        "base64": base64.b64encode(rendered.content).decode("ascii"),
    }


def _text_reply(text: str) -> Dict[str, Any]:
    return {"type": "text", "data": str(text or "")}


def _meta_reply(meta_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "meta", "meta_type": meta_type, "data": data}


def _extract_llm_message_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            message = first.get("message")
            if isinstance(message, dict):
                return str(message.get("content") or "")
    data = payload.get("data")
    if isinstance(data, dict):
        return _extract_llm_message_content(data)
    return ""


def _clean_llm_text(text: Any) -> str:
    cleaned = str(text or "")
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"^```json\s*", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    return cleaned


def _parse_analysis_json(text: Any) -> Optional[Dict[str, Any]]:
    cleaned = _clean_llm_text(text)
    if not cleaned:
        return None
    candidates = [cleaned]
    candidates.extend(re.findall(r"\{.*\}", cleaned, flags=re.DOTALL))
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except Exception:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


@dataclass(frozen=True)
class DashenMatchListOutput:
    matches: List[Dict[str, Any]]
    customer_token: str
    resolved_bnet: Optional[BnetSearchResult] = None
    image: Optional[RenderedImage] = None


@dataclass(frozen=True)
class DashenMatchDetailOutput:
    detail: DashenMatchDetail
    customer_token: str
    resolved_bnet: Optional[BnetSearchResult] = None
    image: Optional[RenderedImage] = None


@dataclass(frozen=True)
class DashenMatchRepliesOutput:
    customer_token: str
    resolved_bnet: Optional[BnetSearchResult] = None
    replies: List[Dict[str, Any]] = field(default_factory=list)
    match_id: str = ""
    match_kind: str = ""


class DashenMatchModule:
    def __init__(
        self,
        api_client: Optional[DashenAPIClient] = None,
        search_module: Optional[BnetSearchModule] = None,
    ) -> None:
        self.requests = DashenMatchRequests(api_client)
        self.search_module = search_module or bnet_search_module

    async def query_match_list(self, query: DashenMatchQuery, *, render: bool = True) -> DashenMatchListOutput:
        query, resolved_bnet = await self._resolve_query(query)
        matches = await self.requests.list_recent_matches(query)
        full_id = self._display_identity(query, resolved_bnet)
        image = None
        if render:
            risk_status = await self._fetch_player_risk_status(query.customer_token)
            render_kwargs: Dict[str, Any] = {"full_id": full_id}
            if query.filters:
                filter_labels = {
                    "mode": "比赛模式", "map_mode": "地图玩法", "map": "地图",
                    "role": "职责", "hero": "英雄", "search": "筛选", "sort": "排序",
                }
                labels = [f"{label}：{query.filters[key]}" for key, label in filter_labels.items() if query.filters.get(key)]
                season_scope = "最近两个赛季" if query.include_previous_season else "当前赛季"
                render_kwargs["footer_lines"] = [" / ".join(labels), f"检索{season_scope}，最多显示 20 场"]
            if risk_status is not None:
                render_kwargs["risk_status"] = risk_status
            image = render_match_list(matches, **render_kwargs)
        self._store_reply_context(query, resolved_bnet, matches)
        return DashenMatchListOutput(
            matches=matches,
            customer_token=query.customer_token,
            resolved_bnet=resolved_bnet,
            image=image,
        )

    async def query_match_list_replies(self, query: DashenMatchQuery) -> DashenMatchRepliesOutput:
        result = await self.query_match_list(query, render=True)
        full_id = self._display_identity(query, result.resolved_bnet)
        replies = [
            _meta_reply(
                "ds_match_list",
                {
                    "context_type": "ds_match_list",
                    "full_id": full_id,
                    "resolved": _resolved_payload(result.resolved_bnet),
                    "match_entries": result.matches,
                },
            ),
        ]
        if result.image:
            replies.append(_image_reply(result.image))
        return DashenMatchRepliesOutput(
            customer_token=result.customer_token,
            resolved_bnet=result.resolved_bnet,
            replies=replies,
        )

    async def query_match_detail(
        self,
        customer_token: str,
        match: Dict[str, Any] | str,
        *,
        query_full_id: str = "",
        query_bnet_id: str = "",
        render: bool = True,
    ) -> DashenMatchDetailOutput:
        detail = await self.requests.get_match_detail(customer_token, match)
        image = None
        if render:
            enriched_detail = await self._hydrate_match_detail_risk_statuses(detail.payload)
            safe_query_full_id = _safe_display_identity(query_full_id) or UNKNOWN_PLAYER_LABEL
            safe_query_bnet_id = _safe_display_identity(query_bnet_id)
            image = render_match_detail(
                enriched_detail,
                source_match=detail.source_match,
                query_full_id=safe_query_full_id,
                query_bnet_id=safe_query_bnet_id,
                query_customer_token=customer_token,
            )
        return DashenMatchDetailOutput(detail=detail, customer_token=customer_token, image=image)

    async def query_match_detail_by_index(
        self,
        query: DashenMatchQuery,
        index: int,
        *,
        render: bool = True,
    ) -> DashenMatchDetailOutput:
        query, resolved_bnet = await self._resolve_query(query)
        matches = await self._list_matches_for_query(query, resolved_bnet)
        if index < 0 or index >= len(matches):
            raise ModuleError(
                error="match_index_out_of_range",
                message=f"Match index out of range: {index}",
                status_code=400,
                hint=f"Use an index from 0 to {max(len(matches) - 1, 0)}.",
                details={"index": index, "match_count": len(matches)},
            )
        detail = await self.requests.get_match_detail(query.customer_token, matches[index])
        image = None
        if render:
            enriched_detail = await self._hydrate_match_detail_risk_statuses(detail.payload)
            image = render_match_detail(
                enriched_detail,
                source_match=detail.source_match,
                query_full_id=resolved_bnet.full_id if resolved_bnet else query.bnet_id,
                query_bnet_id=resolved_bnet.bnet_id if resolved_bnet else "",
                query_customer_token=query.customer_token,
            )
        return DashenMatchDetailOutput(
            detail=detail,
            customer_token=query.customer_token,
            resolved_bnet=resolved_bnet,
            image=image,
        )

    async def query_match_detail_replies(
        self,
        *,
        query: Optional[DashenMatchQuery] = None,
        customer_token: str = "",
        match_id: str = "",
        index: Optional[int] = None,
        show_all_heroes: bool = False,
        analyze: bool = False,
    ) -> DashenMatchRepliesOutput:
        resolved_query: Optional[DashenMatchQuery] = None
        resolved_bnet: Optional[BnetSearchResult] = None
        source_match: Dict[str, Any] = {}

        if match_id:
            direct_customer_token = str(customer_token or (query.customer_token if query else "")).strip()
            if not direct_customer_token:
                raise ModuleError(
                    error="missing_customer_token",
                    message="customer_token is required when querying detail by match_id directly.",
                    status_code=400,
                    hint='Use {"bnet_id":"Player#12345","index":0} or provide customer_token with match_id.',
                )
            customer_token = direct_customer_token
            identity_query = query or DashenMatchQuery(customer_token=customer_token)
            try:
                resolved_query, resolved_bnet = await self._resolve_query(identity_query)
            except Exception:
                resolved_query = identity_query
                resolved_bnet = None
            detail = await self._get_match_detail_direct(customer_token, match_id)
        else:
            if query is None or index is None:
                raise ModuleError(
                    error="missing_match_selector",
                    message="index or match_id is required for match detail.",
                    status_code=400,
                    hint='Example: {"bnet_id":"Player#12345","index":0}',
                )
            resolved_query, resolved_bnet = await self._resolve_query(query)
            customer_token = resolved_query.customer_token
            matches = await self._list_matches_for_query(resolved_query, resolved_bnet)
            if index < 0 or index >= len(matches):
                raise ModuleError(
                    error="match_index_out_of_range",
                    message=f"Match index out of range: {index}",
                    status_code=400,
                    hint=f"Use an index from 0 to {max(len(matches) - 1, 0)}.",
                    details={"index": index, "match_count": len(matches)},
                )
            source_match = dict(matches[index])
            detail = await self.requests.get_match_detail(customer_token, source_match)

        query_full_id = (
            (resolved_bnet.full_id if resolved_bnet else "")
            or (resolved_query.bnet_id if resolved_query else "")
            or (query.bnet_id if query else "")
            or UNKNOWN_PLAYER_LABEL
        )
        query_full_id = _safe_display_identity(query_full_id) or UNKNOWN_PLAYER_LABEL
        query_bnet_id = _safe_display_identity(
            (resolved_bnet.bnet_id if resolved_bnet else "") or (str(query.bnet_id or "") if query else "")
        )

        target_card = await self._try_fetch_player_card(customer_token)
        target_risk_status = parse_risk_status(target_card)
        detail_root = await self._hydrate_match_detail_risk_statuses(
            detail.payload,
            known_risk_statuses={customer_token: target_risk_status},
        )
        detail_root = with_score_context(detail_root, detail.source_match or source_match)
        main_image = render_match_detail(
            detail_root,
            source_match=detail.source_match or source_match,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=customer_token,
        )
        main_header_kwargs: Dict[str, Any] = {
            "bnet_id": query_bnet_id,
            "subtitle": "角斗对局主战绩" if detail.match_kind == "fight" else "大神对局主战绩",
        }
        if target_risk_status is not None:
            main_header_kwargs["risk_status"] = target_risk_status
        main_image = decorate_rendered_image_header(main_image, query_full_id, **main_header_kwargs)

        ordered_player_ids = self._ordered_player_ids(detail_root)
        is_competitive_match = self._is_competitive_match(detail_root, detail.match_kind, detail.source_match or source_match)
        replies = [
            _meta_reply(
                "ds_match_detail_players",
                {
                    "context_type": "ds_match_detail_players",
                    "player_ids": ordered_player_ids if detail.match_kind != "fight" else [],
                    "players": self._ordered_players(detail_root) if detail.match_kind != "fight" else [],
                    "competitive": bool(is_competitive_match),
                },
            ),
            _image_reply(main_image),
        ]

        if detail.match_kind == "fight":
            if show_all_heroes or analyze:
                replies.append(_text_reply("角斗对局暂不支持全员详细或 AI锐评。"))
            return DashenMatchRepliesOutput(
                customer_token=customer_token,
                resolved_bnet=resolved_bnet,
                replies=replies,
                match_id=detail.match_id,
                match_kind=detail.match_kind,
            )

        focus_player = self._find_focus_player(
            detail_root,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=customer_token,
        )
        focus_detail = {
            "heroList": detail_root.get("heroList") or (focus_player.get("heroList") if focus_player else []) or [],
            "rankInfo": (focus_player.get("rankInfo") if focus_player else {}) or {},
        }
        card_data = target_card.get("data")
        player_header = {
            "player_card": card_data if isinstance(card_data, dict) else {},
            "map_guid": detail_root.get("mapGuid") or (detail.source_match or source_match).get("mapGuid"),
            "bnet_id": query_bnet_id,
            "risk_status": target_risk_status,
        }

        if show_all_heroes:
            player_details, target_id = await self._build_all_player_details(
                detail_root,
                detail.match_id,
                query_full_id=query_full_id,
                query_bnet_id=query_bnet_id,
                query_customer_token=customer_token,
            )
            waterfall = render_all_players_waterfall(
                player_details,
                match_data=detail_root,
                show_accolades=True,
                match_game_time_sec=detail_root.get("gameTimeSec"),
                player_name=query_full_id,
                **player_header,
            )
            replies.append(_image_reply(waterfall))
            if analyze:
                proxy = ((getattr(app_config, "DASHEN_INTERNATIONAL_PROXY", "") or "").strip()
                         or getattr(app_config, "ANALYSIS_PROXY", ""))
                analysis, lineup = await asyncio.gather(
                    self._build_ai_analysis(match_data=detail_root, all_player_details=player_details,
                                            target_id=target_id),
                    team_report(active_match(detail_root), is_competitive_match, proxy, detail.source_match or source_match),
                    return_exceptions=True,
                )
                data = analysis.get("json") if isinstance(analysis, dict) else None
                has_ai = bool(data and not data.get("error") and any(
                    isinstance(data.get(key), str) and data[key].strip()
                    for key in ("general_summary", "summary", "key_to_win_loss", "evaluation")
                ))
                if not has_ai:
                    data = {"player_id": target_id, "attribute_scores": calculate_match_scores(detail_root),
                            "carry_index_data": build_carry_index_data(detail_root)}
                data["has_ai"] = has_ai
                data["lineup"] = lineup if isinstance(lineup, dict) else None
                data["generated_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())
                analysis_image = render_analysis_report(
                    data,
                    match_data=detail_root,
                    target_hero_images=build_target_hero_icons(focus_detail["heroList"], size=64),
                    player_name=query_full_id,
                    **player_header,
                    map_name=map_name_for_match(detail_root),
                    match_result=self._match_result_text(detail_root),
                    footer_source=analysis.get("footer_source") if has_ai else None,
                )
                replies.append(_image_reply(analysis_image))
        else:
            detail_image = render_player_hero_detail(
                query_full_id,
                focus_detail,
                match_game_time_sec=detail_root.get("gameTimeSec"),
                **player_header,
            )
            replies.append(_image_reply(detail_image))

        return DashenMatchRepliesOutput(
            customer_token=customer_token,
            resolved_bnet=resolved_bnet,
            replies=replies,
            match_id=detail.match_id,
            match_kind=detail.match_kind,
        )

    async def query_match_list_by_bnet_id(
        self,
        bnet_id: str,
        *,
        render: bool = True,
        **query_options: Any,
    ) -> DashenMatchListOutput:
        return await self.query_match_list(DashenMatchQuery(bnet_id=bnet_id, **query_options), render=render)

    async def query_match_detail_by_bnet_id(
        self,
        bnet_id: str,
        index: int,
        *,
        render: bool = True,
        **query_options: Any,
    ) -> DashenMatchDetailOutput:
        return await self.query_match_detail_by_index(
            DashenMatchQuery(bnet_id=bnet_id, **query_options),
            index,
            render=render,
        )

    async def _resolve_query(self, query: DashenMatchQuery) -> tuple[DashenMatchQuery, Optional[BnetSearchResult]]:
        if query.customer_token:
            normalized_query = DashenMatchQuery(
                customer_token=str(query.customer_token).strip(),
                bnet_id=_safe_display_identity(query.bnet_id),
                seasons=query.seasons,
                include_previous_season=query.include_previous_season,
                include_fight=query.include_fight,
                target_count=query.target_count,
                filters=query.filters,
            )
            card_payload = await self._try_fetch_player_card(normalized_query.customer_token)
            card_data = card_payload.get("data")
            if not isinstance(card_data, dict):
                return normalized_query, None

            full_id = _safe_display_identity(card_data.get("name")) or normalized_query.bnet_id
            bnet_id = str(card_data.get("bnetId") or "").strip()
            if not full_id and not bnet_id:
                return normalized_query, None

            identity_data = dict(card_data)
            identity_data["customerToken"] = normalized_query.customer_token
            if full_id:
                identity_data["name"] = full_id
            if bnet_id:
                identity_data["bnetId"] = bnet_id
            resolved_bnet = BnetSearchResult(
                query=full_id or bnet_id or "customer_token",
                payload={"data": identity_data},
            )
            resolved_query = DashenMatchQuery(
                customer_token=normalized_query.customer_token,
                bnet_id=full_id,
                seasons=normalized_query.seasons,
                include_previous_season=normalized_query.include_previous_season,
                include_fight=normalized_query.include_fight,
                target_count=normalized_query.target_count,
                filters=normalized_query.filters,
            )
            return resolved_query, resolved_bnet
        if not query.bnet_id:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","limit":20}',
            )
        search_output = await self.search_module.search(query.bnet_id, render=False)
        customer_token = search_output.result.customer_token
        if not customer_token:
            payload = search_output.result.payload
            data = payload.get("data") if isinstance(payload, dict) else None
            raise ModuleError(
                error="bnet_not_found",
                message=f"Could not resolve customerToken from bnet_id: {query.bnet_id}",
                status_code=404,
                hint=(
                    "Check exact letter case and the number after '#'. "
                    "Dashen search is often case-sensitive. "
                    "If you already have customer_token, query with customer_token directly."
                ),
                details={
                    "query": search_output.result.query,
                    "upstream_code": payload.get("code") if isinstance(payload, dict) else None,
                    "upstream_msg": payload.get("msg") if isinstance(payload, dict) else None,
                    "has_data": isinstance(data, dict),
                    "has_customer_token": bool(customer_token),
                    "resolved_name": search_output.result.full_id,
                    "resolved_bnet_id": search_output.result.bnet_id,
                },
            )
        resolved_query = DashenMatchQuery(
            customer_token=customer_token,
            bnet_id=search_output.result.full_id,
            seasons=query.seasons,
            include_previous_season=query.include_previous_season,
            include_fight=query.include_fight,
            target_count=query.target_count,
            filters=query.filters,
        )
        return resolved_query, search_output.result

    def _display_identity(
        self,
        query: DashenMatchQuery,
        resolved_bnet: Optional[BnetSearchResult],
    ) -> str:
        if resolved_bnet is not None:
            resolved_name = _safe_display_identity(resolved_bnet.full_id)
            if resolved_name:
                return resolved_name
        return _safe_display_identity(query.bnet_id) or UNKNOWN_PLAYER_LABEL

    def _reply_context_cache_key(self, query: DashenMatchQuery, resolved_bnet: Optional[BnetSearchResult]) -> str:
        return json.dumps(
            {
                "customer_token": query.customer_token,
                "full_id": resolved_bnet.full_id if resolved_bnet else query.bnet_id,
                "target_count": int(query.target_count),
                "filters": query.filters,
                "seasons": list(query.seasons or []),
                "include_fight": bool(query.include_fight),
                "include_previous_season": bool(query.include_previous_season),
            },
            ensure_ascii=False,
            sort_keys=True,
        )

    def _store_reply_context(
        self,
        query: DashenMatchQuery,
        resolved_bnet: Optional[BnetSearchResult],
        matches: List[Dict[str, Any]],
    ) -> None:
        _cache_put(
            _REPLY_CONTEXT_CACHE,
            self._reply_context_cache_key(query, resolved_bnet),
            {"matches": matches, "resolved_bnet": resolved_bnet},
            ttl=REPLY_CONTEXT_CACHE_TTL,
            max_size=REPLY_CONTEXT_CACHE_MAX,
        )

    async def _list_matches_for_query(self, query: DashenMatchQuery, resolved_bnet: Optional[BnetSearchResult]) -> List[Dict[str, Any]]:
        cached = _cache_get(_REPLY_CONTEXT_CACHE, self._reply_context_cache_key(query, resolved_bnet))
        if isinstance(cached, dict) and isinstance(cached.get("matches"), list):
            return list(cached["matches"])
        matches = await self.requests.list_recent_matches(query)
        self._store_reply_context(query, resolved_bnet, matches)
        return matches

    async def _get_match_detail_direct(self, customer_token: str, match_id: str) -> DashenMatchDetail:
        last_error: Optional[Exception] = None
        try:
            payload = await self.requests.api_client.query_match_info(customer_token, match_id)
            root = _extract_match_detail_data(payload)
            if root.get("teammateList") or root.get("enemyList") or root.get("heroList"):
                return DashenMatchDetail(match_id=match_id, match_kind="normal", payload=payload, source_match={})
        except Exception as exc:
            last_error = exc
        try:
            payload = await self.requests.api_client.fight_query_match_info(customer_token, match_id)
            root = _extract_match_detail_data(payload)
            if root.get("roundCountList") or root.get("totalCount") or root.get("teammateList") or root.get("enemyList"):
                return DashenMatchDetail(match_id=match_id, match_kind="fight", payload=payload, source_match={})
        except Exception as exc:
            last_error = exc
        if last_error is not None:
            raise last_error
        return DashenMatchDetail(match_id=match_id, match_kind="normal", payload={}, source_match={})

    def _ordered_player_ids(self, detail_root: Dict[str, Any]) -> List[str]:
        config = _load_ow_config()
        ordered: List[str] = []
        for team_key in ("teammateList", "enemyList"):
            for player in _sort_players(detail_root.get(team_key, []), config):
                name = str(player.get("name") or "").strip()
                if name:
                    ordered.append(name)
        return ordered

    def _ordered_players(self, detail_root: Dict[str, Any]) -> List[Dict[str, str]]:
        config = _load_ow_config()
        return [{"name": str(player.get("name") or "").strip(),
                 "bnet_id": str(player.get("bnetId") or "").strip()}
                for team_key in ("teammateList", "enemyList")
                for player in _sort_players(detail_root.get(team_key, []), config)]

    def _is_competitive_match(self, detail_root: Dict[str, Any], match_kind: str, source_match: Optional[Dict[str, Any]]) -> bool:
        # Match mode is authoritative: a player can have a rank in a quick match.
        for value in ((source_match or {}).get("gameMode"), detail_root.get("gameMode")):
            mode = str(value or "").lower()
            if any(flag in mode for flag in ("sport", "competitive", "rank")):
                return True
            if any(flag in mode for flag in ("quick", "leisure")):
                return False
        if match_kind == "fight":
            return "sportfight" in str((source_match or {}).get("gameMode") or "").lower()
        for player in list(detail_root.get("teammateList") or []) + list(detail_root.get("enemyList") or []):
            rank_info = player.get("rankInfo") or player.get("rank_info") or {}
            try:
                if int(get_rank_score(rank_info) or 0) > 0:
                    return True
            except (TypeError, ValueError):
                continue
        return "sport" in str((source_match or {}).get("gameMode") or detail_root.get("gameMode") or "").lower()

    def _find_focus_player(
        self,
        detail_root: Dict[str, Any],
        *,
        query_full_id: str,
        query_bnet_id: str,
        query_customer_token: str = "",
    ) -> Dict[str, Any]:
        # Resolve the strongest identity across the whole lobby before trying a nickname.
        players = [p for side in ("teammateList", "enemyList") for p in detail_root.get(side) or []
                   if isinstance(p, dict)]
        full = str(query_full_id or "").strip().casefold()
        token = str(query_customer_token or "").strip()
        uid = str(query_bnet_id or "").strip()
        for wanted, extract in (
            (token, lambda p: str(p.get("customerToken") or p.get("customer_token") or "").strip()),
            (uid if uid != "0" else "", lambda p: str(p.get("bnetId") or "").strip()),
            (full, lambda p: str(p.get("name") or "").strip().casefold()),
            (full if "#" not in full else "", lambda p: str(p.get("name") or "").split("#")[0].strip().casefold()),
        ):
            matches = [p for p in players if wanted and extract(p) == wanted]
            if len(matches) == 1:
                return dict(matches[0])
        return {}

    async def _build_all_player_details(
        self,
        detail_root: Dict[str, Any],
        match_id: str,
        *,
        query_full_id: str,
        query_bnet_id: str,
        query_customer_token: str = "",
    ) -> tuple[List[Dict[str, Any]], str]:
        focus_player = self._find_focus_player(
            detail_root,
            query_full_id=query_full_id,
            query_bnet_id=query_bnet_id,
            query_customer_token=query_customer_token,
        )
        target_id = str(focus_player.get("name") or query_full_id or "").strip() or query_full_id
        all_targets: List[Dict[str, Any]] = []
        for team_key, team_type in (("teammateList", "teammate"), ("enemyList", "enemy")):
            for player in detail_root.get(team_key, []) or []:
                name = str(player.get("name") or "").strip()
                if not name or "#" not in name:
                    continue
                all_targets.append(
                    {
                        "name": name,
                        "team_type": team_type,
                        "rankInfo": player.get("rankInfo") or {},
                        "bnet_id": str(player.get("bnetId") or ""),
                        "customer_token": str(player.get("customerToken") or player.get("customer_token") or "").strip(),
                        "risk_status": player.get("riskStatus") or player.get("risk_status"),
                    }
                )

        def card_fields(payload: Any) -> Dict[str, Any]:
            card = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(card, dict):
                return {"icon": ""}
            return {
                "icon": str(card.get("icon") or "").strip(),
                "appreciation_level": card.get("level"),
                "player_title": str(card.get("title") or "").strip(),
            }

        async def fetch_target(target: Dict[str, Any]) -> Dict[str, Any]:
            full_name = str(target.get("name") or "")
            is_focus = full_name.lower() == target_id.lower()
            token = str(target.get("customer_token") or (query_customer_token if is_focus else "") or "").strip()
            if not token:
                token = await self._resolve_player_customer_token(full_name)
            if is_focus:
                root = detail_root
                card_payload = await self._try_fetch_player_card(token)
            elif not token:
                return {"name": full_name, "team_type": target.get("team_type"), "success": False}
            else:
                detail_payload, card_payload = await asyncio.gather(
                    self._fetch_cached_player_match_detail(token, match_id),
                    self._try_fetch_player_card(token),
                )
                root = _extract_match_detail_data(detail_payload)
            result = {
                "name": full_name,
                "heroList": root.get("heroList") or [],
                "bnet_id": target.get("bnet_id") or (query_bnet_id if is_focus else ""),
                "rankInfo": target.get("rankInfo") or {},
                "team_type": target.get("team_type"),
                **card_fields(card_payload),
                "success": bool(root.get("heroList")),
            }
            risk_status = parse_risk_status(card_payload) or parse_risk_status(target.get("risk_status"))
            if risk_status is not None:
                result["riskStatus"] = risk_status.to_dict()
            return result

        results = await asyncio.gather(*(fetch_target(item) for item in all_targets), return_exceptions=True)
        valid: List[Dict[str, Any]] = []
        for result in results:
            if isinstance(result, Exception) or not isinstance(result, dict):
                continue
            if result.get("success") and result.get("heroList"):
                valid.append(result)

        if not any(str(item.get("name") or "").lower() == target_id.lower() for item in valid) and detail_root.get("heroList"):
            team_type = "teammate"
            focus_name = str(focus_player.get("name") or "").strip()
            for enemy in detail_root.get("enemyList", []) or []:
                if str(enemy.get("name") or "").strip() == focus_name:
                    team_type = "enemy"
                    break
            fallback = {
                "name": target_id,
                "heroList": detail_root.get("heroList") or [],
                "bnet_id": query_bnet_id,
                "rankInfo": focus_player.get("rankInfo") or {},
                "team_type": team_type,
                **card_fields(await self._try_fetch_player_card(query_customer_token)),
                "success": True,
            }
            fallback_risk_status = parse_risk_status(focus_player.get("riskStatus") or focus_player.get("risk_status"))
            if fallback_risk_status is not None:
                fallback["riskStatus"] = fallback_risk_status.to_dict()
            valid.insert(0, fallback)
        ordered_names = {name.lower(): idx for idx, name in enumerate(self._ordered_player_ids(detail_root))}
        valid.sort(
            key=lambda item: (
                ordered_names.get(str(item.get("name") or "").lower(), 10_000),
                0 if item.get("team_type") == "teammate" else 1,
                str(item.get("name") or "").lower(),
            )
        )
        return valid, target_id

    async def _resolve_player_customer_token(self, full_name: str) -> str:
        cache_key = str(full_name or "").strip().lower()
        cached = _cache_get(_PLAYER_TOKEN_CACHE, cache_key)
        if isinstance(cached, str):
            return cached
        try:
            search_output = await self.search_module.search(full_name, render=False)
        except Exception:
            return ""
        customer_token = search_output.result.customer_token
        if customer_token:
            _cache_put(_PLAYER_TOKEN_CACHE, cache_key, customer_token, ttl=PLAYER_TOKEN_CACHE_TTL, max_size=PLAYER_TOKEN_CACHE_MAX)
        return customer_token

    async def _fetch_cached_player_match_detail(self, customer_token: str, match_id: str) -> Dict[str, Any]:
        cache_key = (str(customer_token or ""), str(match_id or ""))
        cached = _cache_get(_PLAYER_DETAIL_CACHE, cache_key)
        if isinstance(cached, dict):
            return cached
        payload = await self.requests.api_client.query_match_info(customer_token, match_id)
        _cache_put(_PLAYER_DETAIL_CACHE, cache_key, payload, ttl=PLAYER_DETAIL_CACHE_TTL, max_size=PLAYER_DETAIL_CACHE_MAX)
        return payload

    async def _fetch_cached_player_card(self, customer_token: str) -> Dict[str, Any]:
        cache_key = str(customer_token or "").strip()
        if not cache_key:
            return {}
        cached = _cache_get(_PLAYER_CARD_CACHE, cache_key)
        if isinstance(cached, dict):
            return cached
        payload = await self.requests.api_client.query_card(cache_key)
        card_data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
        icon_url = str(card_data.get("icon") or "").strip()
        if icon_url:
            try:
                await self.requests.api_client.get_icon(icon_url)
            except Exception:
                pass
        _cache_put(_PLAYER_CARD_CACHE, cache_key, payload, ttl=PLAYER_CARD_CACHE_TTL, max_size=PLAYER_CARD_CACHE_MAX)
        return payload

    async def _try_fetch_player_card(self, customer_token: str) -> Dict[str, Any]:
        try:
            payload = await self._fetch_cached_player_card(customer_token)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    async def _fetch_player_risk_status(self, customer_token: str) -> Optional[RiskStatus]:
        return parse_risk_status(await self._try_fetch_player_card(customer_token))

    async def _hydrate_match_detail_risk_statuses(
        self,
        payload: Dict[str, Any],
        *,
        known_risk_statuses: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Copy match detail and attach queryCard restrictions to rendered players."""

        detail_root = copy.deepcopy(_extract_match_detail_data(payload))
        players: List[Dict[str, Any]] = []

        def collect_from(container: Any) -> None:
            if not isinstance(container, dict):
                return
            for team_key in ("teammateList", "enemyList"):
                for player in container.get(team_key, []) or []:
                    if isinstance(player, dict):
                        players.append(player)

        collect_from(detail_root)
        collect_from(detail_root.get("totalCount"))
        for round_data in detail_root.get("roundCountList", []) or []:
            collect_from(round_data)

        players_by_token: Dict[str, List[Dict[str, Any]]] = {}
        for player in players:
            customer_token = str(player.get("customerToken") or player.get("customer_token") or "").strip()
            if customer_token:
                players_by_token.setdefault(customer_token, []).append(player)

        normalized_known: Dict[str, Optional[RiskStatus]] = {}
        for customer_token, value in (known_risk_statuses or {}).items():
            token = str(customer_token or "").strip()
            if token:
                normalized_known[token] = parse_risk_status(value)

        missing_tokens = [token for token in players_by_token if token not in normalized_known]
        fetched = await asyncio.gather(
            *(self._fetch_player_risk_status(token) for token in missing_tokens),
            return_exceptions=True,
        )
        for token, result in zip(missing_tokens, fetched):
            normalized_known[token] = result if isinstance(result, RiskStatus) else None

        for token, token_players in players_by_token.items():
            risk_status = normalized_known.get(token)
            if risk_status is None:
                continue
            normalized = risk_status.to_dict()
            for player in token_players:
                player["riskStatus"] = dict(normalized)

        return detail_root

    @staticmethod
    def review_model() -> str:
        """Expose readiness without returning the configured endpoint or credentials."""
        url = str(getattr(app_config, "ANALYSIS_BASE_URL", "") or "").strip()
        if url and _sanitize_api_key(getattr(app_config, "ANALYSIS_API_KEY", "")):
            return _analysis_model_for_base_url(url)
        return ""

    async def request_review_json(self, messages: List[Dict[str, str]]) -> Optional[Dict[str, Any]]:
        """Shared transport for match commentary and tactical replay analysis."""
        model = self.review_model()
        if not model:
            raise RuntimeError("未启用 AI 分析")
        base_url = str(app_config.ANALYSIS_BASE_URL).strip()
        api_key = _sanitize_api_key(app_config.ANALYSIS_API_KEY)
        payload = {"model": model, "temperature": 0.2, "messages": messages}
        for attempt in range(2):
            try:
                response = await asyncio.wait_for(
                    self._call_openai_compatible(self._chat_completion_url(base_url), api_key, payload),
                    timeout=75,
                )
                return _parse_analysis_json(_extract_llm_message_content(response))
            except (httpx.HTTPError, asyncio.TimeoutError, OSError, ValueError, RuntimeError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                transient = status in (502, 503, 504) or isinstance(exc, (httpx.TransportError, asyncio.TimeoutError))
                logging.getLogger("overstats").warning(
                    "Review unavailable (attempt %d, %s, status %s)", attempt + 1, type(exc).__name__, status,
                )
                if not transient or attempt:
                    raise
                await asyncio.sleep(1)

    async def _build_ai_analysis(
        self,
        *,
        match_data: Dict[str, Any],
        all_player_details: List[Dict[str, Any]],
        target_id: str,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        model = self.review_model()
        if not model:
            return {}

        scores = calculate_match_scores(match_data)
        carry = build_carry_index_data(match_data)
        focus = next((row for row in carry if row["player_id"] == target_id), {})
        grade = focus.get("grade", "—")
        persona = str(getattr(app_config, "ANALYSIS_PERSONA_PROMPT", "") or "").strip()
        for key, value in {"target_id": "本人", **scores}.items():
            persona = persona.replace("{" + key + "}", str(value))
        review = prepare_review(match_data, all_player_details, target_id, carry, scores, persona)
        # Cache anonymous prose only. Rebuild names, images, ranks and grades on each request.
        key = (model, review.prompt)
        comments = _cache_get(_REVIEW_CACHE, key) if use_cache else None
        if comments is None:
            try:
                parsed = await self.request_review_json([{"role": "user", "content": review.prompt}])
            except (httpx.HTTPError, asyncio.TimeoutError, OSError, ValueError, RuntimeError):
                return {}
            if not parsed:
                logging.getLogger("overstats").warning("Match review returned invalid JSON")
                return {}
            comments = checked_comments(review, parsed)
            if comments and use_cache:
                _cache_put(_REVIEW_CACHE, key, comments, ttl=1800, max_size=128)

        data = assemble_review(review, comments) if comments else {}
        data.update(player_id=target_id, attribute_scores=scores, score=grade,
                    effort=bool(focus.get("effort")), carry_index_data=carry)
        return {"json": data, "footer_source": "AI锐评" if comments else ""}

    def _chat_completion_url(self, base_url: str) -> str:
        base = str(base_url or "").rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        if base.endswith("/v1") or base.endswith("/openai"):
            return f"{base}/chat/completions"
        return f"{base}/chat/completions"

    async def _call_openai_compatible(self, url: str, api_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        proxy_url = get_analysis_proxy(url)
        async with build_analysis_async_client(timeout=300, proxy_url=proxy_url) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            return response.json()

    def _match_result_text(self, match_data: Dict[str, Any]) -> str:
        return {1: "胜利", 0: "平局", -1: "失败"}.get(result_code(match_data), "未知")


dashen_match_module = DashenMatchModule()
