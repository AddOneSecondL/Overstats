from __future__ import annotations

import asyncio
import os
import logging
import sys
import time
import base64
from collections.abc import Awaitable, Callable
import locale
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Dict, Iterable, List, Optional, TypeVar

try:
    from overstats.config import APIConfig
    from overstats.src.client.apiclient import dashen_api_client
    from overstats.src.db.match_detail_recorder import MatchDetailRecorder
    from overstats.src.db.player_identity import PlayerIdentityRecorder
    from overstats.src.db.request_metrics import RequestMetricsRecorder, normalize_request_metric_url
    from overstats.src.modules.errors import ModuleError
    from overstats.src.modules.blizzard_player_search import (
        BlizzardPlayerSearchQuery,
        blizzard_player_search_module,
    )
    from overstats.src.modules.blizzard_profile import BlizzardProfileQuery, blizzard_profile_module
    from overstats.src.modules.dashen_profile import DashenProfileQuery, dashen_profile_module
    from overstats.src.modules.dashen_hero_compare import DashenHeroCompareQuery, dashen_hero_compare_module
    from overstats.src.modules.dashen_hero_treemap import (
        DashenHeroTreemapQuery,
        dashen_hero_treemap_module,
        normalize_treemap_mode,
    )
    from overstats.src.modules.query_tool import start_query_tool_asset_warmup, load_query_tool
    from overstats.src.modules.dashen_match import DashenMatchQuery, dashen_match_module
    from overstats.src.modules.dashen_match.requests import MATCH_FILTER_KEYS
    from overstats.src.modules.dashen_sameplay import DashenSameplayQuery, dashen_sameplay_module
    from overstats.src.modules.dashen_rank_history import DashenRankHistoryQuery, dashen_rank_history_module
    from overstats.src.modules.dashen_team_overview import team_overview_module
    from overstats.src.modules.dashen_team_overview.render import render_overview
    from overstats.src.modules.dashen_quick_strength import DashenQuickStrengthQuery, dashen_quick_strength_module
    from overstats.src.modules.dashen_competitive_strength import (
        DashenCompetitiveStrengthQuery,
        dashen_competitive_strength_module,
    )
    from overstats.src.modules.dashen_rank_leaderboard import (
        DashenRankLeaderboardQuery,
        dashen_rank_leaderboard_module,
    )
    from overstats.src.modules.dashen_hero_leaderboard import (
        DashenHeroLeaderboardQuery,
        dashen_hero_leaderboard_module,
    )
    from overstats.src.modules.dashen_summary import DashenSummaryQuery, dashen_summary_module
    from overstats.src.modules.ow_hero_perk import OWHeroPerkQuery, ow_hero_perk_module
    from overstats.src.modules.ow_hero_wiki import ow_hero_wiki_module
    from overstats.src.modules.ow_hero_wiki.render import render_hero_wiki_error
    from overstats.src.modules.ow_hero_wiki.requests import OWHeroWikiQuery
    from overstats.src.modules.ow_hero_pick_rate import OWHeroPickRateQuery, ow_hero_pick_rate_module
    from overstats.src.modules.ow_esports import ow_esports_module
    from overstats.src.modules.ow_guess import OWGuessQuery, ow_guess_module
    from overstats.src.modules.ow_shop import ow_shop_module
    from overstats.src.modules.ow_hero_leaderboard import OWHeroLeaderboardSyncService
    from overstats.src.modules.patch_notes import patch_notes_module
    from overstats.src.modules.player_identity_search import (
        PlayerIdentitySearchQuery,
        player_identity_search_module,
    )
    from overstats.src.modules.internal_rank_distribution import (
        RankDistributionQuery,
        internal_rank_distribution_module,
    )
    from overstats.src.modules.auto_route import auto_route_module
    from overstats.src.http_server import resolve_http_ui_asset
except ModuleNotFoundError:
    from config import APIConfig
    from src.client.apiclient import dashen_api_client
    from src.db.match_detail_recorder import MatchDetailRecorder
    from src.db.player_identity import PlayerIdentityRecorder
    from src.db.request_metrics import RequestMetricsRecorder, normalize_request_metric_url
    from src.modules.errors import ModuleError
    from src.modules.blizzard_player_search import (
        BlizzardPlayerSearchQuery,
        blizzard_player_search_module,
    )
    from src.modules.blizzard_profile import BlizzardProfileQuery, blizzard_profile_module
    from src.modules.dashen_profile import DashenProfileQuery, dashen_profile_module
    from src.modules.dashen_hero_compare import DashenHeroCompareQuery, dashen_hero_compare_module
    from src.modules.dashen_hero_treemap import (
        DashenHeroTreemapQuery,
        dashen_hero_treemap_module,
        normalize_treemap_mode,
    )
    from src.modules.query_tool import start_query_tool_asset_warmup, load_query_tool
    from src.modules.dashen_match import DashenMatchQuery, dashen_match_module
    from src.modules.dashen_match.requests import MATCH_FILTER_KEYS
    from src.modules.dashen_sameplay import DashenSameplayQuery, dashen_sameplay_module
    from src.modules.dashen_rank_history import DashenRankHistoryQuery, dashen_rank_history_module
    from src.modules.dashen_team_overview import team_overview_module
    from src.modules.dashen_team_overview.render import render_overview
    from src.modules.dashen_quick_strength import DashenQuickStrengthQuery, dashen_quick_strength_module
    from src.modules.dashen_competitive_strength import (
        DashenCompetitiveStrengthQuery,
        dashen_competitive_strength_module,
    )
    from src.modules.dashen_rank_leaderboard import (
        DashenRankLeaderboardQuery,
        dashen_rank_leaderboard_module,
    )
    from src.modules.dashen_hero_leaderboard import (
        DashenHeroLeaderboardQuery,
        dashen_hero_leaderboard_module,
    )
    from src.modules.dashen_summary import DashenSummaryQuery, dashen_summary_module
    from src.modules.ow_hero_perk import OWHeroPerkQuery, ow_hero_perk_module
    from src.modules.ow_hero_wiki import ow_hero_wiki_module
    from src.modules.ow_hero_wiki.render import render_hero_wiki_error
    from src.modules.ow_hero_wiki.requests import OWHeroWikiQuery
    from src.modules.ow_hero_pick_rate import OWHeroPickRateQuery, ow_hero_pick_rate_module
    from src.modules.ow_esports import ow_esports_module
    from src.modules.ow_guess import OWGuessQuery, ow_guess_module
    from src.modules.ow_shop import ow_shop_module
    from src.modules.ow_hero_leaderboard import OWHeroLeaderboardSyncService
    from src.modules.patch_notes import patch_notes_module
    from src.modules.player_identity_search import (
        PlayerIdentitySearchQuery,
        player_identity_search_module,
    )
    from src.modules.internal_rank_distribution import (
        RankDistributionQuery,
        internal_rank_distribution_module,
    )
    from src.modules.auto_route import auto_route_module
    from src.http_server import resolve_http_ui_asset


def _coerce_bool(value: object, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _dashen_match_filters(payload: Dict[str, object]) -> Dict[str, str]:
    return {key: value for key in MATCH_FILTER_KEYS if (value := str(payload.get(key) or "").strip())}


def _coerce_profile_render_mode(payload: Dict[str, object], *, default: str = "quick") -> str:
    if _coerce_bool(payload.get("competitive"), False):
        return "competitive"
    raw_mode = str(payload.get("mode") or payload.get("render_mode") or "").strip().lower()
    if raw_mode in {"competitive", "comp", "ranked"}:
        return "competitive"
    return "quick" if raw_mode in {"quick", "unranked", "overview"} else default


def _coerce_optional_int(payload: Dict[str, object], *keys: str) -> Optional[int]:
    for key in keys:
        if key not in payload:
            continue
        value = payload.get(key)
        if value in (None, "", "auto", "AUTO", "Auto"):
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ModuleError(
                error="invalid_integer",
                message=f"{key} must be an integer when provided.",
                status_code=400,
                details={key: value},
            ) from exc
    return None


def _build_internal_rank_distribution_query(payload: Dict[str, object]) -> RankDistributionQuery:
    raw_rows = payload.get("rows")
    raw_mode_summary = payload.get("mode_summary", payload.get("modeSummary", {}))
    return RankDistributionQuery(
        season=payload.get("season", 0),
        total_count=payload.get("total_count", payload.get("totalCount", 0)),
        rows=raw_rows if isinstance(raw_rows, list) else [],
        mode_summary=raw_mode_summary if isinstance(raw_mode_summary, dict) else {},
    )


def _is_success_status(status: HTTPStatus) -> bool:
    return 200 <= int(status) < 300


def _image_reply_from_binary(body: bytes, content_type: str) -> Dict[str, object]:
    return {
        "type": "image",
        "media_type": str(content_type or "image/png"),
        "base64": base64.b64encode(body).decode("ascii"),
    }


def _build_ow_hero_pick_rate_query(payload: Dict[str, object]) -> OWHeroPickRateQuery:
    return OWHeroPickRateQuery(
        view=str(payload.get("view") or "").strip(),
        game_mode=str(payload.get("game_mode") or payload.get("gameMode") or "").strip(),
        mmr=str(payload.get("mmr") or "").strip(),
        hero=str(payload.get("hero") or "").strip(),
        history_limit=payload.get("history_limit", payload.get("historyLimit")),
    )


def _build_ow_hero_perk_query(payload: Dict[str, object]) -> OWHeroPerkQuery:
    return OWHeroPerkQuery(
        hero=str(payload.get("hero") or "").strip(),
    )


def _build_dashen_hero_treemap_query(payload: Dict[str, object]) -> DashenHeroTreemapQuery:
    try:
        from overstats.src.modules.dashen_hero_treemap.mini_program import get_hero_module_mode
    except ModuleNotFoundError:
        from src.modules.dashen_hero_treemap.mini_program import get_hero_module_mode
    raw_mode = str(payload.get("mode") or "").strip()
    try:
        mode = normalize_treemap_mode(raw_mode, allow_stadium=get_hero_module_mode() == 1)
    except ValueError as exc:
        raise ModuleError(
            error="invalid_treemap_query",
            message=str(exc),
            status_code=400,
            details={"mode": raw_mode},
        ) from exc
    return DashenHeroTreemapQuery(
        bnet_id=str(payload.get("bnet_id") or payload.get("bnetId") or payload.get("bnetID") or payload.get("battle_tag") or payload.get("bnet_name") or "").strip(),
        customer_token=str(payload.get("customer_token") or payload.get("customerToken") or "").strip(),
        xcxtoken=str(payload.get("xcxtoken") or payload.get("xcxToken") or "").strip(),
        season=_coerce_optional_int(payload, "season", "season_c"),
        include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
        mode=mode,
    )


def _build_blizzard_profile_query(payload: Dict[str, object]) -> BlizzardProfileQuery:
    return BlizzardProfileQuery(
        player_id=str(
            payload.get("player_id")
            or payload.get("playerId")
            or payload.get("name")
            or payload.get("query")
            or payload.get("target")
            or ""
        ).strip(),
        blizzard_id=str(payload.get("blizzard_id") or payload.get("blizzardId") or "").strip(),
        locale=str(payload.get("locale") or "").strip(),
        mode=_coerce_profile_render_mode(payload),
    )


def _build_ow_hero_wiki_query(payload: Dict[str, object]) -> OWHeroWikiQuery:
    return OWHeroWikiQuery(
        hero=str(payload.get("hero") or "").strip(),
        question=str(payload.get("question") or "").strip(),
    )


def _build_ow_guess_query(payload: Dict[str, object]) -> OWGuessQuery:
    raw_question_type = payload.get("question_type")
    if raw_question_type is None:
        raw_question_type = payload.get("questionType")
    return OWGuessQuery(question_type=str(raw_question_type or "").strip())


def _build_dashen_rank_leaderboard_query(payload: Dict[str, object]) -> DashenRankLeaderboardQuery:
    return DashenRankLeaderboardQuery(
        province=str(payload.get("province") or payload.get("region") or "").strip(),
        role=str(payload.get("role") or "").strip(),
    )


def _build_dashen_hero_leaderboard_query(payload: Dict[str, object]) -> DashenHeroLeaderboardQuery:
    return DashenHeroLeaderboardQuery(
        province=str(payload.get("province") or payload.get("region") or "").strip(),
        hero=str(payload.get("hero") or "").strip(),
        mode=str(payload.get("mode") or "").strip(),
    )


def _build_dashen_sameplay_query(payload: Dict[str, object]) -> DashenSameplayQuery:
    limit = _coerce_optional_int(payload, "limit")
    if limit is None:
        limit = 20
    return DashenSameplayQuery(
        player1_bnet_id=str(payload.get("player1_bnet_id") or payload.get("player1BnetId") or "").strip(),
        player1_customer_token=str(payload.get("player1_customer_token") or payload.get("player1CustomerToken") or "").strip(),
        player2_bnet_id=str(payload.get("player2_bnet_id") or payload.get("player2BnetId") or "").strip(),
        player2_customer_token=str(payload.get("player2_customer_token") or payload.get("player2CustomerToken") or "").strip(),
        include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
        limit=limit,
    )


def _validate_dashen_sameplay_query(query: DashenSameplayQuery) -> None:
    if not (query.player1_bnet_id or query.player1_customer_token):
        raise ModuleError(
            error="missing_player1_target",
            message="player1_bnet_id or player1_customer_token is required.",
            status_code=400,
            hint='Example: {"player1_bnet_id":"PlayerA#12345","player2_bnet_id":"PlayerB#67890"}',
        )
    if not (query.player2_bnet_id or query.player2_customer_token):
        raise ModuleError(
            error="missing_player2_target",
            message="player2_bnet_id or player2_customer_token is required.",
            status_code=400,
            hint='Example: {"player1_bnet_id":"PlayerA#12345","player2_bnet_id":"PlayerB#67890"}',
        )


_T = TypeVar("_T")


class DashenRequestQueue:
    def __init__(self, max_concurrent_requests: int, max_accepted_requests: Optional[int] = None) -> None:
        self.max_concurrent_requests = max(1, int(max_concurrent_requests or 1))
        accepted_limit = self.max_concurrent_requests if max_accepted_requests is None else int(max_accepted_requests)
        self.max_accepted_requests = max(1, accepted_limit)
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._active_requests = 0
        self._queued_requests = 0

    def _get_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self.max_concurrent_requests)
        return self._semaphore

    def _pending_requests(self) -> int:
        return self._active_requests + self._queued_requests

    async def run(self, label: str, factory: Callable[[], Awaitable[_T]]) -> _T:
        pending_requests = self._pending_requests()
        if pending_requests >= self.max_accepted_requests:
            logger.warning(
                "Queue full "
                f"label={label} pending={pending_requests} active={self._active_requests} "
                f"queued={self._queued_requests} max_accepted={self.max_accepted_requests}"
            )
            raise ModuleError(
                error="too_many_requests",
                message="Too many requests. Please retry later.",
                status_code=429,
                details={
                    "label": label,
                    "active_requests": self._active_requests,
                    "queued_requests": self._queued_requests,
                    "pending_requests": pending_requests,
                    "max_accepted_requests": self.max_accepted_requests,
                },
            )

        semaphore = self._get_semaphore()
        self._queued_requests += 1
        try:
            await semaphore.acquire()
        finally:
            self._queued_requests -= 1

        self._active_requests += 1
        if self._queued_requests > 0:
            logger.debug(
                "Dequeued "
                f"label={label} active={self._active_requests} queued={self._queued_requests}"
            )
        try:
            return await factory()
        finally:
            self._active_requests -= 1
            semaphore.release()


class OverstatsCoreService:
    """Core request facade used by every downstream client."""

    def __init__(
        self,
        dashen_max_concurrent_requests: int = 2,
        dashen_max_accepted_requests: Optional[int] = None,
    ) -> None:
        self.dashen_request_queue = DashenRequestQueue(
            dashen_max_concurrent_requests,
            max_accepted_requests=dashen_max_accepted_requests,
        )

    async def handle_internal_rank_distribution_image(self, payload: Dict[str, object]) -> bytes:
        result = await internal_rank_distribution_module.query_rank_distribution(
            _build_internal_rank_distribution_query(payload),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Rank distribution image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_profile(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "profile",
            lambda: self._handle_dashen_profile(payload),
        )

    async def handle_dashen_profile_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "profile_image",
            lambda: self._handle_dashen_profile_image(payload),
        )

    async def handle_blizzard_profile(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "blizzard_profile",
            lambda: self._handle_blizzard_profile(payload),
        )

    async def handle_blizzard_profile_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "blizzard_profile_image",
            lambda: self._handle_blizzard_profile_image(payload),
        )

    async def handle_career_personality(self, payload, *, render=False):
        from .modules.career_personality import CareerPersonalityQuery, career_personality_module

        query = CareerPersonalityQuery(
            player=str(payload.get("player") or payload.get("player1") or payload.get("bnetID")
                       or payload.get("bnet_id") or payload.get("bnetId") or payload.get("battle_tag")
                       or payload.get("bnet_name") or payload.get("target") or ""),
            mode=str(payload.get("mode") or "quick"),
            hero=str(payload.get("hero") or ""),
            view=str(payload.get("view") or ""),
            season=payload.get("season"),
            xcxtoken=str(payload.get("xcxtoken") or payload.get("xcxToken") or ""),
        )

        async def run():
            result = await career_personality_module.query_personality(query, render=render)
            return result.image.content if render else result.to_dict()

        return await self.dashen_request_queue.run("career_personality", run)

    async def handle_career_compare(self, payload, *, render=False):
        from .modules.career_compare import CareerCompareQuery, career_compare_module

        if payload.get("season") not in (None, "", "total"):
            raise ModuleError(error="unsupported_career_season", message="生涯对比仅支持累计数据，请省略 season。", status_code=400)
        query = CareerCompareQuery(
            player1=str(payload.get("player1") or ""),
            player2=str(payload.get("player2") or ""),
            hero=str(payload.get("hero") or ""),
            mode=str(payload.get("mode") or "quick"),
            xcxtoken=str(payload.get("xcxtoken") or payload.get("xcxToken") or ""),
        )

        async def run():
            result = await career_compare_module.query_compare(query, render=render)
            return result.image.content if render else result.to_dict()

        return await self.dashen_request_queue.run("career_compare", run)

    async def handle_dashen_hero_compare(self, payload, *, render=False):
        async def run():
            try:
                season=_coerce_optional_int(payload, "season", "season_c")
                query=DashenHeroCompareQuery(player1=str(payload.get("player1") or ""),player2=str(payload.get("player2") or ""),hero=str(payload.get("hero") or ""),mode=str(payload.get("mode") or "quick"),season=season)
            except (ValueError,TypeError) as exc:
                raise ModuleError(error="invalid_compare_query",message=str(exc),status_code=400) from exc
            result=await dashen_hero_compare_module.query_compare(query,render=render)
            return result.image.content if render else result.to_dict()
        return await self.dashen_request_queue.run("hero_compare",run)

    async def handle_dashen_hero_compare_image(self, payload):
        return await self.handle_dashen_hero_compare(payload,render=True)

    async def handle_dashen_map_treemap(self, payload, *, render=False):
        from .modules.dashen_map_treemap.service import query_map_treemap

        return await self.dashen_request_queue.run(
            "map_treemap_image" if render else "map_treemap",
            lambda: query_map_treemap(payload, render=render),
        )

    async def handle_dashen_hero_treemap(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "hero_treemap",
            lambda: self._handle_dashen_hero_treemap(payload),
        )

    async def handle_dashen_hero_treemap_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "hero_treemap_image",
            lambda: self._handle_dashen_hero_treemap_image(payload),
        )

    async def handle_match_preview(self, payload):
        from .http_server.match_preview import preview_match
        return await self.dashen_request_queue.run("match_preview", lambda: preview_match(payload))

    async def handle_today_preview(self, payload):
        query = DashenSummaryQuery(customer_token=str(payload.get("customer_token") or "").strip(),
                                   bnet_id=str(payload.get("bnet_id") or "").strip())
        return await self.dashen_request_queue.run(
            "today_preview", lambda: dashen_summary_module.preview_summary(query, payload))

    async def handle_profile_preview(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "profile_preview", lambda: self._handle_dashen_profile(payload, preview=True),
        )

    async def _handle_dashen_profile(self, payload: Dict[str, object], *, preview=False) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        season_value = payload.get("season")
        if season_value is None:
            season_value = payload.get("season_c")

        season = None
        if season_value not in (None, "", 0, "0", "auto", "AUTO", "Auto"):
            try:
                season = int(season_value)
            except (TypeError, ValueError) as exc:
                raise ModuleError(
                    error="invalid_season",
                    message="season must be an integer when provided.",
                    status_code=400,
                    hint='Example: {"bnet_id":"Player#12345","season":22}',
                    details={"season": season_value},
                ) from exc

        include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)

        render = preview or _coerce_bool(payload.get("render"), False)
        regions = []
        result = await dashen_profile_module.query_profile(
            DashenProfileQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                season=season,
                include_previous_season=include_previous_season,
            ),
            render=render,
            render_mode=_coerce_profile_render_mode(payload, default="auto"),
            **({"regions": regions} if preview else {}),
        )
        resolved = result.resolved_bnet
        bundle = result.bundle
        if render:
            if not result.image:
                raise ModuleError(error="render_failed", message="Dashen profile image was not generated.", status_code=500)
            if preview:
                return {"ok": True, "regions": regions, "image": base64.b64encode(result.image.content).decode("ascii")}
            card = bundle.profile_card.get("data") or {}
            identity = str(card.get("bnetId") or (resolved.bnet_id if resolved else "") or "").strip()
            name = str(card.get("name") or (resolved.full_id if resolved else "") or identity)
            return {"ok": True, "replies": [
                {"type": "meta", "meta_type": "ds_profile_player", "data": {"bnet_id": identity, "name": name}},
                {"type": "image", "base64": base64.b64encode(result.image.content).decode("ascii")},
            ]}
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": resolved.query,
                "full_id": resolved.full_id,
                "bnet_id": resolved.bnet_id,
                "has_customer_token": bool(resolved.customer_token),
            } if resolved else None,
            "season": {
                "logical": bundle.logical_season,
                "request": bundle.request_season,
                "include_previous_season": include_previous_season,
            },
            "profile_card": bundle.profile_card,
            "sport": bundle.sport,
            "leisure": bundle.leisure,
        }

    async def _handle_dashen_profile_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        season_value = payload.get("season")
        if season_value is None:
            season_value = payload.get("season_c")

        season = None
        if season_value not in (None, "", 0, "0", "auto", "AUTO", "Auto"):
            try:
                season = int(season_value)
            except (TypeError, ValueError) as exc:
                raise ModuleError(
                    error="invalid_season",
                    message="season must be an integer when provided.",
                    status_code=400,
                    hint='Example: {"bnet_id":"Player#12345","season":22}',
                    details={"season": season_value},
                ) from exc

        include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)
        render_mode = _coerce_profile_render_mode(payload, default="auto")

        result = await dashen_profile_module.query_profile_image(
            DashenProfileQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                season=season,
                include_previous_season=include_previous_season,
            ),
            render_mode=render_mode,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen profile image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def _handle_dashen_hero_treemap(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_hero_treemap_query(payload)
        result = await dashen_hero_treemap_module.query_treemap(query, render=False)
        return result.to_dict()

    async def _handle_dashen_hero_treemap_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_dashen_hero_treemap_query(payload)
        result = await dashen_hero_treemap_module.query_treemap(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Hero treemap image was not generated.",
                status_code=500,
            )
        return result.image.content

    def handle_query(
        self,
        route: str,
        text: str,
        stream: bool,
        extra: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        replies: List[Dict[str, object]] = [
            {
                "type": "meta",
                "data": {
                    "route": route,
                    "stream": stream,
                },
            },
            {
                "type": "text",
                "data": f"overstats core received: {text or route}",
            },
        ]
        return {
            "ok": True,
            "route": route,
            "text": text,
            "stream": stream,
            "extra": extra or {},
            "replies": replies,
        }

    async def handle_player_identity_search(self, payload: Dict[str, object]) -> Dict[str, object]:
        lookup_bnet_id = str(
            payload.get("bnet_id")
            or payload.get("bnetId")
            or payload.get("query")
            or payload.get("target")
            or ""
        ).strip()
        limit = _coerce_optional_int(payload, "limit")
        if limit is None:
            limit = 10
        exact_only_value = payload.get("exact_only")
        if exact_only_value is None:
            exact_only_value = payload.get("exactOnly")
        exact_only = _coerce_bool(exact_only_value, False)
        result = await player_identity_search_module.search(
            PlayerIdentitySearchQuery(
                bnet_id=lookup_bnet_id,
                limit=limit,
                exact_only=exact_only,
            )
        )
        matches = [item.to_dict() for item in result.matches]
        return {
            "ok": True,
            "query": {
                "bnet_id": result.query.bnet_id,
                "limit": result.query.limit,
                "exact_only": result.query.exact_only,
            },
            "count": len(matches),
            "candidates": [str(item["battletag"]) for item in matches if item.get("battletag")],
            "matches": matches,
        }

    async def handle_blizzard_player_search(self, payload: Dict[str, object]) -> Dict[str, object]:
        lookup_name = str(
            payload.get("name")
            or payload.get("player_id")
            or payload.get("playerId")
            or payload.get("query")
            or payload.get("target")
            or ""
        ).strip()
        limit = _coerce_optional_int(payload, "limit")
        if limit is None:
            limit = 20
        offset = _coerce_optional_int(payload, "offset")
        if offset is None:
            offset = 0
        query = BlizzardPlayerSearchQuery(
            name=lookup_name,
            locale=str(payload.get("locale") or "").strip(),
            order_by=str(payload.get("order_by") or payload.get("orderBy") or "").strip(),
            offset=offset,
            limit=limit,
            blizzard_id=str(payload.get("blizzard_id") or payload.get("blizzardId") or "").strip(),
        )
        result = await blizzard_player_search_module.search(query)
        entries = [item.to_dict() for item in result.results]
        return {
            "ok": True,
            "query": {
                "name": result.query.name,
                "locale": result.query.locale,
                "order_by": result.query.order_by,
                "offset": result.query.offset,
                "limit": result.query.limit,
                "blizzard_id": result.query.blizzard_id,
            },
            "total": result.total,
            "count": len(entries),
            "results": entries,
            "resolved": result.resolved.to_dict() if result.resolved else None,
        }

    async def _handle_blizzard_profile(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_blizzard_profile_query(payload)
        result = await blizzard_profile_module.query_profile(query, render=False)
        return {
            "ok": True,
            "query": {
                "player_id": result.query.player_id,
                "blizzard_id": result.query.blizzard_id,
                "locale": result.query.locale,
                "mode": result.query.mode,
            },
            "resolved": {
                "player_id": result.resolved_player_id,
                "battletag": result.battletag,
                "battlenum": result.battlenum,
                "display_name": result.parsed.summary.display_name,
                "blizzard_id": result.resolved_blizzard_id,
                "career_url": result.career_url,
            },
            "search": {
                "count": len(result.search_results),
                "results": [item.to_dict() for item in result.search_results],
                "resolved": result.resolved_entry.to_dict() if result.resolved_entry else None,
            } if (result.search_results or result.resolved_entry) else None,
            "profile": result.parsed.to_dict(),
        }

    async def _handle_blizzard_profile_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_blizzard_profile_query(payload)
        result = await blizzard_profile_module.query_profile_image(query)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Blizzard profile image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_auto_route(self, payload: Dict[str, object]) -> Dict[str, object]:
        text = str(payload.get("text") or "").strip()
        if not text:
            raise ModuleError(
                error="missing_text",
                message="text is required.",
                status_code=400,
            )

        selection = await auto_route_module.select(text)
        dispatch_map = {
            "/api/v2/dashen-profile/image": lambda: self.handle_dashen_profile_image(selection.payload),
            "/api/v2/dashen-match/replies": lambda: self.handle_dashen_match_replies(selection.payload),
            "/api/v2/dashen-match/detail/replies": lambda: self.handle_dashen_match_detail_replies(selection.payload),
            "/api/v2/dashen-sameplay/replies": lambda: self.handle_dashen_sameplay_replies(selection.payload),
            "/api/v2/dashen-sameplay/detail/replies": lambda: self.handle_dashen_sameplay_detail_replies(selection.payload),
            "/api/v2/dashen-summary/today/image": lambda: self.handle_dashen_summary_image(selection.payload, scope="today"),
            "/api/v2/dashen-summary/yesterday/image": lambda: self.handle_dashen_summary_image(selection.payload, scope="yesterday"),
            "/api/v2/dashen-summary/week/image": lambda: self.handle_dashen_summary_image(selection.payload, scope="week"),
            "/api/v2/dashen-team-overview/image": lambda: self.handle_dashen_team_overview_image(selection.payload),
            "/api/v2/dashen-rank-history/image": lambda: self.handle_dashen_rank_history_image(selection.payload),
            "/api/v2/dashen-quick-strength/image": lambda: self.handle_dashen_quick_strength_image(selection.payload),
            "/api/v2/dashen-competitive-strength/image": lambda: self.handle_dashen_competitive_strength_image(selection.payload),
            "/api/v2/dashen-hero-compare/image": lambda: self.handle_dashen_hero_compare_image(selection.payload),
            "/api/v2/career-compare/image": lambda: self.handle_career_compare(
                {**selection.payload, "xcxtoken": payload.get("xcxtoken") or payload.get("xcxToken") or ""}, render=True),
            "/api/v2/dashen-hero-treemap/image": lambda: self.handle_dashen_hero_treemap_image(selection.payload),
            "/api/v2/dashen-map-treemap/image": lambda: self.handle_dashen_map_treemap(selection.payload, render=True),
            "/api/v2/ow-hero-perk/image": lambda: self.handle_ow_hero_perk_image(selection.payload),
            "/api/v2/ow_hero_wiki/image": lambda: self.handle_ow_hero_wiki_image(selection.payload),
            "/api/v2/ow-hero-pick-rate/image": lambda: self.handle_ow_hero_pick_rate_image(selection.payload),
            "/api/v2/ow-esports/image": lambda: self.handle_ow_esports_image(selection.payload),
            "/api/v2/ow-shop/image": lambda: self.handle_ow_shop_image(selection.payload),
            "/api/v2/patch-notes/image": lambda: self.handle_patch_notes_image(selection.payload),
            "/api/v2/dashen-profile": lambda: self.handle_dashen_profile(selection.payload),
            "/api/v2/dashen-match": lambda: self.handle_dashen_match(selection.payload),
            "/api/v2/dashen-match/detail": lambda: self.handle_dashen_match_detail(selection.payload),
            "/api/v2/dashen-sameplay": lambda: self.handle_dashen_sameplay(selection.payload),
            "/api/v2/dashen-sameplay/detail": lambda: self.handle_dashen_sameplay_detail(selection.payload),
            "/api/v2/dashen-summary/today": lambda: self.handle_dashen_summary(selection.payload, scope="today"),
            "/api/v2/dashen-summary/yesterday": lambda: self.handle_dashen_summary(selection.payload, scope="yesterday"),
            "/api/v2/dashen-summary/week": lambda: self.handle_dashen_summary(selection.payload, scope="week"),
            "/api/v2/dashen-team-overview": lambda: self.handle_dashen_team_overview(selection.payload),
            "/api/v2/dashen-rank-history": lambda: self.handle_dashen_rank_history(selection.payload),
            "/api/v2/dashen-quick-strength": lambda: self.handle_dashen_quick_strength(selection.payload),
            "/api/v2/dashen-competitive-strength": lambda: self.handle_dashen_competitive_strength(selection.payload),
            "/api/v2/dashen-hero-compare": lambda: self.handle_dashen_hero_compare(selection.payload),
            "/api/v2/dashen-hero-treemap": lambda: self.handle_dashen_hero_treemap(selection.payload),
            "/api/v2/ow-hero-perk": lambda: self.handle_ow_hero_perk(selection.payload),
            "/api/v2/ow_hero_wiki": lambda: self.handle_ow_hero_wiki(selection.payload),
            "/api/v2/ow-hero-pick-rate": lambda: self.handle_ow_hero_pick_rate(selection.payload),
            "/api/v2/ow-esports": lambda: self.handle_ow_esports(selection.payload),
            "/api/v2/ow-shop": lambda: self.handle_ow_shop(selection.payload),
            "/api/v2/patch-notes": lambda: self.handle_patch_notes(selection.payload),
        }

        executor = dispatch_map.get(selection.endpoint)
        if executor is None:
            raise ModuleError(
                error="auto_route_invalid_tool",
                message=f"Unsupported auto-route endpoint: {selection.endpoint}",
                status_code=502,
                details={"tool_name": selection.tool_name, "endpoint": selection.endpoint},
            )

        execution_payload = await executor()
        if selection.endpoint_mode == "replies":
            replies_payload = execution_payload if isinstance(execution_payload, dict) else {}
            return {
                "ok": True,
                "selection": selection.to_dict(),
                "execution": {
                    "result_kind": "replies",
                    "payload": replies_payload,
                    "replies": list(replies_payload.get("replies") or []),
                },
            }

        if selection.endpoint_mode == "image":
            image_body = execution_payload
            content_type = "image/png"
            if isinstance(execution_payload, tuple):
                image_body, content_type = execution_payload
            return {
                "ok": True,
                "selection": selection.to_dict(),
                "execution": {
                    "result_kind": "replies",
                    "payload": None,
                    "replies": [_image_reply_from_binary(image_body, content_type)],
                },
            }

        return {
            "ok": True,
            "selection": selection.to_dict(),
            "execution": {
                "result_kind": "json",
                "payload": execution_payload,
                "replies": None,
            },
        }

    def iter_query_events(
        self,
        route: str,
        text: str,
        stream: bool,
        extra: Optional[Dict[str, object]] = None,
    ) -> Iterable[Dict[str, object]]:
        result = self.handle_query(route=route, text=text, stream=stream, extra=extra)
        yield {
            "type": "meta",
            "data": {
                "route": result["route"],
                "stream": result["stream"],
            },
        }
        for reply in result["replies"]:
            if reply.get("type") == "meta":
                continue
            yield reply
        yield {
            "type": "done",
            "data": {
                "ok": True,
            },
        }

    async def handle_ow_shop(self, payload: Dict[str, object]) -> Dict[str, object]:
        result = await ow_shop_module.query_shop(render=False)
        return result.to_dict()

    async def handle_ow_shop_image(self, payload: Dict[str, object]) -> tuple[bytes, str]:
        result = await ow_shop_module.query_shop(render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="OW shop image was not generated.",
                status_code=500,
            )
        return result.image.content, result.image.media_type

    async def handle_ow_esports(self, payload: Dict[str, object]) -> Dict[str, object]:
        result = await ow_esports_module.query_ow_esports(render=False, region=payload.get("region", "china"))
        return result.to_dict()

    async def handle_ow_esports_image(self, payload: Dict[str, object]) -> bytes:
        result = await ow_esports_module.query_ow_esports(render=True, region=payload.get("region", "china"))
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="OW esports image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_ow_guess_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_ow_guess_query(payload)
        result = await ow_guess_module.query_guess_replies(query)
        return result.to_dict()

    @staticmethod
    def _patch_reader_args(payload):
        return {
            "patch_kind": payload.get("patch_kind", payload.get("kind")),
            "view": payload.get("view") or "auto", "section": payload.get("section") or "",
            "hero": payload.get("hero") or "", "page": payload.get("page", 1),
            "patch_id": payload.get("patch_id") or "",
        }

    async def handle_patch_notes(self, payload: Dict[str, object]) -> Dict[str, object]:
        result = await patch_notes_module.query_patch_notes(**self._patch_reader_args(payload), render=False)
        return result.to_dict()

    async def handle_patch_notes_image(self, payload: Dict[str, object]) -> bytes:
        result = await patch_notes_module.query_patch_notes(**self._patch_reader_args(payload), render=True)
        if not result.image:
            raise ModuleError(error="render_failed", message="Patch notes image was not generated.", status_code=500)
        return result.image.content

    async def handle_patch_notes_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        result = await patch_notes_module.query_patch_notes(**self._patch_reader_args(payload), render=True)
        output = result.to_dict()
        meta = result.reader
        message = f"{'更新总览' if meta['view'] == 'overview' else '补丁正文'} · 第 {meta['page']}/{meta['page_count']} 页"
        if meta['view'] == 'overview':
            message += "\n精简改动图：不按条数省略，省去开发者评价。绿色增强、红色削弱、黄色调整；完整上下文见原文。"
        message += "\n原文：" + str(meta.get('source_url') or '')
        output["replies"] = [{"type": "text", "data": message}]
        if result.image:
            output["replies"].append({"type": "image", "media_type": "image/png",
                "base64": base64.b64encode(result.image.content).decode("ascii")})
        return output

    async def handle_ow_hero_perk(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_ow_hero_perk_query(payload)
        result = await ow_hero_perk_module.query_perk(query, render=False)
        return result.to_dict()

    async def handle_ow_hero_perk_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_ow_hero_perk_query(payload)
        result = await ow_hero_perk_module.query_perk(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Hero perk image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_ow_hero_wiki(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_ow_hero_wiki_query(payload)
        result = await ow_hero_wiki_module.query_hero(query, render=False)
        return result.to_dict()

    async def handle_ow_hero_wiki_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_ow_hero_wiki_query(payload)
        try:
            result = await ow_hero_wiki_module.query_hero(query, render=True)
        except ModuleError as exc:
            return render_hero_wiki_error("英雄维基不可用", exc.message).content
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Hero wiki image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_ow_hero_pick_rate(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_ow_hero_pick_rate_query(payload)
        result = await ow_hero_pick_rate_module.query_pick_rate(query, render=False)
        return result.to_dict()

    async def handle_ow_hero_pick_rate_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_ow_hero_pick_rate_query(payload)
        result = await ow_hero_pick_rate_module.query_pick_rate(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Hero pick-rate image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_rank_leaderboard(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "rank_leaderboard",
            lambda: self._handle_dashen_rank_leaderboard(payload),
        )

    async def _handle_dashen_rank_leaderboard(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_rank_leaderboard_query(payload)
        result = await dashen_rank_leaderboard_module.query_rank_leaderboard(query, render=False)
        return result.to_dict()

    async def handle_dashen_rank_leaderboard_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "rank_leaderboard_image",
            lambda: self._handle_dashen_rank_leaderboard_image(payload),
        )

    async def _handle_dashen_rank_leaderboard_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_dashen_rank_leaderboard_query(payload)
        result = await dashen_rank_leaderboard_module.query_rank_leaderboard(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen rank leaderboard image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_hero_leaderboard(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "hero_leaderboard",
            lambda: self._handle_dashen_hero_leaderboard(payload),
        )

    async def _handle_dashen_hero_leaderboard(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_hero_leaderboard_query(payload)
        result = await dashen_hero_leaderboard_module.query_hero_leaderboard(query, render=False)
        return result.to_dict()

    async def handle_dashen_hero_leaderboard_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "hero_leaderboard_image",
            lambda: self._handle_dashen_hero_leaderboard_image(payload),
        )

    async def _handle_dashen_hero_leaderboard_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_dashen_hero_leaderboard_query(payload)
        result = await dashen_hero_leaderboard_module.query_hero_leaderboard(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen hero leaderboard image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_match(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "match_list",
            lambda: self._handle_dashen_match(payload),
        )

    async def handle_dashen_match_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "match_replies",
            lambda: self._handle_dashen_match_replies(payload),
        )

    async def _handle_dashen_match(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        if not bnet_id and not customer_token:
            return {
                "ok": False,
                "error": "missing_target",
                "message": "bnet_id or customer_token is required",
            }

        target_count = int(payload.get("target_count") or payload.get("limit") or 20)
        include_fight = _coerce_bool(payload.get("include_fight"), True)
        include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)
        render = _coerce_bool(payload.get("render"), False)

        result = await dashen_match_module.query_match_list(
            DashenMatchQuery(
                filters=_dashen_match_filters(payload),
                customer_token=customer_token,
                bnet_id=bnet_id,
                target_count=target_count,
                include_fight=include_fight,
                include_previous_season=include_previous_season,
            ),
            render=render,
        )
        resolved = result.resolved_bnet
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": resolved.query,
                "full_id": resolved.full_id,
                "bnet_id": resolved.bnet_id,
                "has_customer_token": bool(resolved.customer_token),
            } if resolved else None,
            "count": len(result.matches),
            "matches": result.matches,
        }

    async def _handle_dashen_match_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","limit":20}',
            )

        result = await dashen_match_module.query_match_list_replies(
            DashenMatchQuery(
                filters=_dashen_match_filters(payload),
                customer_token=customer_token,
                bnet_id=bnet_id,
                target_count=int(payload.get("target_count") or payload.get("limit") or 20),
                include_fight=_coerce_bool(payload.get("include_fight"), True),
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            )
        )
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": result.resolved_bnet.query,
                "full_id": result.resolved_bnet.full_id,
                "bnet_id": result.resolved_bnet.bnet_id,
                "has_customer_token": bool(result.resolved_bnet.customer_token),
            } if result.resolved_bnet else None,
            "replies": result.replies,
        }

    async def handle_dashen_match_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "match_image",
            lambda: self._handle_dashen_match_image(payload),
        )

    async def _handle_dashen_match_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","limit":20}',
            )

        target_count = int(payload.get("target_count") or payload.get("limit") or 20)
        include_fight = _coerce_bool(payload.get("include_fight"), True)
        include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)

        result = await dashen_match_module.query_match_list(
            DashenMatchQuery(
                filters=_dashen_match_filters(payload),
                customer_token=customer_token,
                bnet_id=bnet_id,
                target_count=target_count,
                include_fight=include_fight,
                include_previous_season=include_previous_season,
            ),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen match image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_sameplay(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "sameplay_list",
            lambda: self._handle_dashen_sameplay(payload),
        )

    async def handle_dashen_sameplay_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "sameplay_replies",
            lambda: self._handle_dashen_sameplay_replies(payload),
        )

    async def handle_dashen_sameplay_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "sameplay_image",
            lambda: self._handle_dashen_sameplay_image(payload),
        )

    async def handle_dashen_sameplay_detail(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "sameplay_detail",
            lambda: self._handle_dashen_sameplay_detail(payload),
        )

    async def handle_dashen_sameplay_detail_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "sameplay_detail_replies",
            lambda: self._handle_dashen_sameplay_detail_replies(payload),
        )

    async def handle_dashen_sameplay_detail_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "sameplay_detail_image",
            lambda: self._handle_dashen_sameplay_detail_image(payload),
        )

    async def _handle_dashen_sameplay(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        result = await dashen_sameplay_module.query_sameplay_list(query, render=False)
        return {
            "ok": True,
            "players": {
                "resolved": {
                    "player1": result.player1.to_dict(),
                    "player2": result.player2.to_dict(),
                }
            },
            "customer_tokens": {
                "player1": result.player1.customer_token,
                "player2": result.player2.customer_token,
            },
            "summary": dict(result.summary),
            "matches": result.matches,
        }

    async def _handle_dashen_sameplay_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        result = await dashen_sameplay_module.query_sameplay_list_replies(query)
        return {
            "ok": True,
            "players": {
                "resolved": {
                    "player1": result.player1.to_dict(),
                    "player2": result.player2.to_dict(),
                }
            },
            "customer_tokens": {
                "player1": result.player1.customer_token,
                "player2": result.player2.customer_token,
            },
            "summary": dict(result.summary),
            "replies": result.replies,
        }

    async def _handle_dashen_sameplay_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        result = await dashen_sameplay_module.query_sameplay_list(query, render=True)
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen sameplay image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def _handle_dashen_sameplay_detail(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        index_value = _coerce_optional_int(payload, "index", "idx")
        match_id = str(payload.get("match_id") or payload.get("matchId") or "").strip()
        if not match_id and index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index or match_id is required for sameplay detail.",
                status_code=400,
                hint='Example: {"player1_bnet_id":"PlayerA#12345","player2_bnet_id":"PlayerB#67890","index":0}',
            )
        result = await dashen_sameplay_module.query_sameplay_detail(
            query,
            index=index_value,
            match_id=match_id,
            show_all_heroes=_coerce_bool(payload.get("show_all_heroes", payload.get("show_all")), False),
            analyze=_coerce_bool(payload.get("analyze"), False),
            render=False,
        )
        return {
            "ok": True,
            "players": {
                "resolved": {
                    "player1": result.player1.to_dict(),
                    "player2": result.player2.to_dict(),
                }
            },
            "customer_tokens": {
                "player1": result.player1.customer_token,
                "player2": result.player2.customer_token,
            },
            "summary": dict(result.summary),
            "match_id": result.match_id,
            "match_kind": result.match_kind,
            "main_detail_source_player": result.main_detail_source_player,
            "source_match": result.source_match,
            "detail": result.detail,
            "player_details": [
                {
                    "player": item.player.to_dict(),
                    "available": item.available,
                    "detail": item.detail_payload,
                    "note": item.note,
                }
                for item in result.player_details
            ],
            "notes": list(result.notes),
        }

    async def _handle_dashen_sameplay_detail_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        index_value = _coerce_optional_int(payload, "index", "idx")
        match_id = str(payload.get("match_id") or payload.get("matchId") or "").strip()
        if not match_id and index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index or match_id is required for sameplay detail.",
                status_code=400,
                hint='Example: {"player1_bnet_id":"PlayerA#12345","player2_bnet_id":"PlayerB#67890","index":0}',
            )
        show_all_heroes = _coerce_bool(
            payload.get("show_all_heroes", payload.get("show_all", payload.get("all_heroes"))),
            False,
        )
        analyze = _coerce_bool(payload.get("analyze"), False)
        if analyze:
            show_all_heroes = True
        result = await dashen_sameplay_module.query_sameplay_detail_replies(
            query,
            index=index_value,
            match_id=match_id,
            show_all_heroes=show_all_heroes,
            analyze=analyze,
        )
        return {
            "ok": True,
            "players": {
                "resolved": {
                    "player1": result.player1.to_dict(),
                    "player2": result.player2.to_dict(),
                }
            },
            "customer_tokens": {
                "player1": result.player1.customer_token,
                "player2": result.player2.customer_token,
            },
            "summary": dict(result.summary),
            "match_id": result.match_id,
            "match_kind": result.match_kind,
            "replies": result.replies,
        }

    async def _handle_dashen_sameplay_detail_image(self, payload: Dict[str, object]) -> bytes:
        query = _build_dashen_sameplay_query(payload)
        _validate_dashen_sameplay_query(query)
        index_value = _coerce_optional_int(payload, "index", "idx")
        match_id = str(payload.get("match_id") or payload.get("matchId") or "").strip()
        if not match_id and index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index or match_id is required for sameplay detail image.",
                status_code=400,
                hint='Example: {"player1_bnet_id":"PlayerA#12345","player2_bnet_id":"PlayerB#67890","index":0}',
            )
        result = await dashen_sameplay_module.query_sameplay_detail(
            query,
            index=index_value,
            match_id=match_id,
            render=True,
        )
        if not result.main_image:
            raise ModuleError(
                error="render_failed",
                message="Dashen sameplay detail image was not generated.",
                status_code=500,
            )
        return result.main_image.content

    async def handle_dashen_match_detail(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "match_detail",
            lambda: self._handle_dashen_match_detail(payload),
        )

    async def handle_dashen_match_detail_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "match_detail_replies",
            lambda: self._handle_dashen_match_detail_replies(payload),
        )

    async def _handle_dashen_match_detail(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        match_id = str(payload.get("match_id") or payload.get("matchId") or "").strip()
        index_value = payload.get("index")
        if index_value is None:
            index_value = payload.get("idx")

        if match_id and not customer_token:
            raise ModuleError(
                error="missing_customer_token",
                message="customer_token is required when querying detail by match_id directly.",
                status_code=400,
                hint='Use {"bnet_id":"Player#12345","index":0} or provide customer_token with match_id.',
            )
        if not match_id and index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index or match_id is required for match detail.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","index":0}',
            )

        if match_id:
            result = await dashen_match_module.query_match_detail(
                customer_token,
                match_id,
                render=False,
            )
        else:
            if not bnet_id and not customer_token:
                raise ModuleError(
                    error="missing_target",
                    message="Missing query target: bnet_id or customer_token is required.",
                    status_code=400,
                    hint='Example: {"bnet_id":"Player#12345","index":0}',
                )
            target_count = int(payload.get("target_count") or payload.get("limit") or 20)
            include_fight = _coerce_bool(payload.get("include_fight"), True)
            include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)
            result = await dashen_match_module.query_match_detail_by_index(
                DashenMatchQuery(
                    filters=_dashen_match_filters(payload),
                    customer_token=customer_token,
                    bnet_id=bnet_id,
                    target_count=target_count,
                    include_fight=include_fight,
                    include_previous_season=include_previous_season,
                ),
                int(index_value),
                render=False,
            )

        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": result.resolved_bnet.query,
                "full_id": result.resolved_bnet.full_id,
                "bnet_id": result.resolved_bnet.bnet_id,
                "has_customer_token": bool(result.resolved_bnet.customer_token),
            } if result.resolved_bnet else None,
            "match_id": result.detail.match_id,
            "match_kind": result.detail.match_kind,
            "source_match": result.detail.source_match,
            "detail": result.detail.payload,
        }

    async def _handle_dashen_match_detail_replies(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        match_id = str(payload.get("match_id") or payload.get("matchId") or "").strip()
        index_value = payload.get("index")
        if index_value is None:
            index_value = payload.get("idx")

        show_all_heroes = _coerce_bool(
            payload.get("show_all_heroes", payload.get("show_all", payload.get("all_heroes"))),
            False,
        )
        analyze = _coerce_bool(payload.get("analyze"), False)
        if analyze:
            show_all_heroes = True

        if match_id and not customer_token:
            raise ModuleError(
                error="missing_customer_token",
                message="customer_token is required when querying detail by match_id directly.",
                status_code=400,
                hint='Use {"bnet_id":"Player#12345","index":0} or provide customer_token with match_id.',
            )
        if not match_id and index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index or match_id is required for match detail.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","index":0}',
            )

        query = None
        if not match_id:
            if not bnet_id and not customer_token:
                raise ModuleError(
                    error="missing_target",
                    message="Missing query target: bnet_id or customer_token is required.",
                    status_code=400,
                    hint='Example: {"bnet_id":"Player#12345","index":0}',
                )
            query = DashenMatchQuery(
                filters=_dashen_match_filters(payload),
                customer_token=customer_token,
                bnet_id=bnet_id,
                target_count=int(payload.get("target_count") or payload.get("limit") or 20),
                include_fight=_coerce_bool(payload.get("include_fight"), True),
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            )
        elif bnet_id:
            query = DashenMatchQuery(customer_token=customer_token, bnet_id=bnet_id)

        result = await dashen_match_module.query_match_detail_replies(
            query=query,
            customer_token=customer_token,
            match_id=match_id,
            index=int(index_value) if index_value is not None else None,
            show_all_heroes=show_all_heroes,
            analyze=analyze,
        )
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": result.resolved_bnet.query,
                "full_id": result.resolved_bnet.full_id,
                "bnet_id": result.resolved_bnet.bnet_id,
                "has_customer_token": bool(result.resolved_bnet.customer_token),
            } if result.resolved_bnet else None,
            "match_id": result.match_id,
            "match_kind": result.match_kind,
            "replies": result.replies,
        }

    async def handle_dashen_match_detail_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "match_detail_image",
            lambda: self._handle_dashen_match_detail_image(payload),
        )

    async def _handle_dashen_match_detail_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        index_value = payload.get("index")
        if index_value is None:
            index_value = payload.get("idx")
        if index_value is None:
            raise ModuleError(
                error="missing_match_selector",
                message="index is required for match detail image.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","index":0}',
            )
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345","index":0}',
            )

        target_count = int(payload.get("target_count") or payload.get("limit") or 20)
        include_fight = _coerce_bool(payload.get("include_fight"), True)
        include_previous_season = _coerce_bool(payload.get("include_previous_season"), True)
        result = await dashen_match_module.query_match_detail_by_index(
            DashenMatchQuery(
                filters=_dashen_match_filters(payload),
                customer_token=customer_token,
                bnet_id=bnet_id,
                target_count=target_count,
                include_fight=include_fight,
                include_previous_season=include_previous_season,
            ),
            int(index_value),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen match detail image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_summary(self, payload: Dict[str, object], *, scope: str = "today") -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            f"summary_{scope}",
            lambda: self._handle_dashen_summary(payload, scope=scope),
        )

    async def _handle_dashen_summary(self, payload: Dict[str, object], *, scope: str = "today") -> Dict[str, object]:
        if scope == "season":
            from .modules.dashen_summary.season_report import query_season_report
            return await query_season_report(payload)
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        full_id = str(payload.get("full_id") or payload.get("fullId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        query = DashenSummaryQuery(
            customer_token=customer_token,
            bnet_id=bnet_id,
            full_id=full_id,
            scope=scope,
            theme=str(payload.get("theme", "auto")),
        )
        if payload.get("stats_only") is True:
            return await dashen_summary_module.query_stats(query)
        result = await dashen_summary_module.query_summary(query)
        resolved = result.resolved_bnet
        return {
            "ok": True,
            "scope": result.scope,
            "title": result.title,
            "customer_token": result.customer_token,
            "resolved": {
                "query": resolved.query if resolved else (bnet_id or full_id),
                "full_id": result.full_id,
                "bnet_id": result.bnet_id,
                "has_customer_token": bool(result.customer_token),
            },
            "summary": {
                "worker_url": result.worker_url,
                "match_count": result.match_count,
                "all_match_count": result.all_match_count,
                "payload_kb": result.payload_kb,
                "timings": result.timings,
            },
        }

    async def handle_dashen_summary_image(self, payload: Dict[str, object], *, scope: str = "today") -> tuple[bytes, str]:
        return await self.dashen_request_queue.run(
            f"summary_{scope}_image",
            lambda: self._handle_dashen_summary_image(payload, scope=scope),
        )

    async def _handle_dashen_summary_image(self, payload: Dict[str, object], *, scope: str = "today") -> tuple[bytes, str]:
        if scope == "season":
            from .modules.dashen_summary.season_report import query_season_report
            return await query_season_report(payload, render=True)
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        full_id = str(payload.get("full_id") or payload.get("fullId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        result = await dashen_summary_module.query_summary(
            DashenSummaryQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                full_id=full_id,
                scope=scope,
                theme=str(payload.get("theme", "auto")),
            )
        )
        return result.image_bytes, result.image_media_type

    async def handle_dashen_team_overview(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "team_overview", lambda: team_overview_module.query(payload.get("base64")))

    async def handle_dashen_team_overview_image(self, payload: Dict[str, object]) -> bytes:
        result = await self.dashen_request_queue.run(
            "team_overview_image", lambda: team_overview_module.query(payload.get("base64"), include_avatars=True))
        return await asyncio.to_thread(render_overview, result)

    async def handle_dashen_rank_history(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "rank_history",
            lambda: self._handle_dashen_rank_history(payload),
        )

    async def _handle_dashen_rank_history(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_rank_history_module.query_rank_history(
            DashenRankHistoryQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                start_season=_coerce_optional_int(payload, "start_season", "startSeason"),
                end_season=_coerce_optional_int(payload, "end_season", "endSeason"),
            ),
            render=False,
        )
        resolved = result.resolved_bnet
        seasons = []
        for item in result.seasons:
            seasons.append(
                {
                    "season": item.get("season"),
                    "has_competitive": item.get("has_competitive"),
                    "has_stadium": item.get("has_stadium"),
                    "competitive": item.get("competitive"),
                    "stadium": item.get("stadium"),
                }
            )
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "resolved": {
                "query": resolved.query,
                "full_id": result.full_id,
                "bnet_id": result.bnet_id,
                "has_customer_token": bool(resolved.customer_token),
            } if resolved else {
                "query": bnet_id or customer_token,
                "full_id": result.full_id,
                "bnet_id": result.bnet_id,
                "has_customer_token": bool(result.customer_token),
            },
            "season_range": {
                "start_season": result.start_season,
                "end_season": result.end_season,
            },
            "seasons": seasons,
            "missing_assets": list(result.missing_assets),
        }

    async def handle_dashen_rank_history_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "rank_history_image",
            lambda: self._handle_dashen_rank_history_image(payload),
        )

    async def _handle_dashen_rank_history_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_rank_history_module.query_rank_history(
            DashenRankHistoryQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                start_season=_coerce_optional_int(payload, "start_season", "startSeason"),
                end_season=_coerce_optional_int(payload, "end_season", "endSeason"),
            ),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen rank history image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_quick_strength(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "quick_strength",
            lambda: self._handle_dashen_quick_strength(payload),
        )

    async def _handle_dashen_quick_strength(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        limit = _coerce_optional_int(payload, "limit") or 12
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_quick_strength_module.query_quick_strength(
            DashenQuickStrengthQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                limit=limit,
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            ),
            render=False,
        )
        resolved = result.resolved_bnet
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "full_id": result.full_id,
            "bnet_id": result.bnet_id,
            "resolved": {
                "query": resolved.query,
                "full_id": resolved.full_id,
                "bnet_id": resolved.bnet_id,
                "has_customer_token": bool(resolved.customer_token),
            } if resolved else {
                "query": bnet_id or customer_token,
                "full_id": result.full_id,
                "bnet_id": result.bnet_id,
                "has_customer_token": bool(result.customer_token),
            },
            "summary": result.summary.to_dict(),
            "matches": [item.to_dict() for item in result.matches],
        }

    async def handle_dashen_quick_strength_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "quick_strength_image",
            lambda: self._handle_dashen_quick_strength_image(payload),
        )

    async def _handle_dashen_quick_strength_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        limit = _coerce_optional_int(payload, "limit") or 12
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_quick_strength_module.query_quick_strength(
            DashenQuickStrengthQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                limit=limit,
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            ),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen quick strength image was not generated.",
                status_code=500,
            )
        return result.image.content

    async def handle_dashen_competitive_strength(self, payload: Dict[str, object]) -> Dict[str, object]:
        return await self.dashen_request_queue.run(
            "competitive_strength",
            lambda: self._handle_dashen_competitive_strength(payload),
        )

    async def _handle_dashen_competitive_strength(self, payload: Dict[str, object]) -> Dict[str, object]:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        limit = _coerce_optional_int(payload, "limit") or 12
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_competitive_strength_module.query_competitive_strength(
            DashenCompetitiveStrengthQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                limit=limit,
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            ),
            render=False,
        )
        resolved = result.resolved_bnet
        return {
            "ok": True,
            "customer_token": result.customer_token,
            "full_id": result.full_id,
            "bnet_id": result.bnet_id,
            "resolved": {
                "query": resolved.query,
                "full_id": resolved.full_id,
                "bnet_id": resolved.bnet_id,
                "has_customer_token": bool(resolved.customer_token),
            } if resolved else {
                "query": bnet_id or customer_token,
                "full_id": result.full_id,
                "bnet_id": result.bnet_id,
                "has_customer_token": bool(result.customer_token),
            },
            "summary": result.summary.to_dict(),
            "matches": [item.to_dict() for item in result.matches],
        }

    async def handle_dashen_competitive_strength_image(self, payload: Dict[str, object]) -> bytes:
        return await self.dashen_request_queue.run(
            "competitive_strength_image",
            lambda: self._handle_dashen_competitive_strength_image(payload),
        )

    async def _handle_dashen_competitive_strength_image(self, payload: Dict[str, object]) -> bytes:
        bnet_id = str(payload.get("bnet_id") or payload.get("bnetId") or "").strip()
        customer_token = str(payload.get("customer_token") or payload.get("customerToken") or "").strip()
        limit = _coerce_optional_int(payload, "limit") or 12
        if not bnet_id and not customer_token:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        result = await dashen_competitive_strength_module.query_competitive_strength(
            DashenCompetitiveStrengthQuery(
                customer_token=customer_token,
                bnet_id=bnet_id,
                limit=limit,
                include_previous_season=_coerce_bool(payload.get("include_previous_season"), True),
            ),
            render=True,
        )
        if not result.image:
            raise ModuleError(
                error="render_failed",
                message="Dashen competitive strength image was not generated.",
                status_code=500,
            )
        return result.image.content


logger = logging.getLogger("overstats")


class OverstatsHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        logger.exception("HTTP handler failed")


class _LocalWebHTTPServer(OverstatsHTTPServer):
    # A reload can open both the dashboard and replay frame's connections
    # before Windows releases the previous page. The default backlog is 5
    # on Python 3.12, smaller than a single browser's connection pool.
    request_queue_size = max(64, OverstatsHTTPServer.request_queue_size)


class AsyncRunner:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, name="overstats-async-loop", daemon=True)
        self.thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def run(self, coro):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result()

    def submit(self, coro) -> None:
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def _on_done(done_future) -> None:
            try:
                done_future.result()
            except Exception as exc:
                logger.exception("Background task failed")

        future.add_done_callback(_on_done)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)
        if not self.loop.is_closed():
            self.loop.close()


def create_server(config: APIConfig, *, web=False) -> ThreadingHTTPServer:
    # Standalone local preview does not start maintenance or sync jobs.
    from .db.privacy import purge_player_storage
    if web:
        from .modules.query_tool import read_query_tool
        catalog = read_query_tool()
        query_tool_config = {key: catalog.get(key, []) for key in ("heroList", "mapList")}
    else:
        purge_player_storage()
        query_tool_config = load_query_tool()
    service = OverstatsCoreService(
        dashen_max_concurrent_requests=config.dashen_max_concurrent_requests,
        dashen_max_accepted_requests=config.dashen_max_accepted_requests,
    )
    logger.info("Dashen | concurrency=%s  capacity=%s  database writes=%s",
                config.dashen_max_concurrent_requests, config.dashen_max_accepted_requests,
                "on" if config.enable_database_write else "off")
    async_runner = AsyncRunner()
    from .http_server.local_profile import LocalProfiles, local_origin
    from .http_server.replay_review import ReplayReviews
    from .http_server.replay_ai import ReplayAI
    local_profiles = LocalProfiles(service.dashen_request_queue)
    replay_ai = ReplayAI()
    replay_reviews = ReplayReviews(replay_ai)
    from .http_server import runtime_settings
    def stream_default():
        if "OVERSTATS_USE_STREAM_RESPONSE" in os.environ:
            return config.use_stream_response
        return runtime_settings.config.USE_STREAM_RESPONSE
    request_metrics_recorder = RequestMetricsRecorder() if config.enable_database_write else None
    if request_metrics_recorder is not None:
        async_runner.run(request_metrics_recorder.start())
    match_detail_recorder = MatchDetailRecorder() if config.enable_database_write else None
    if match_detail_recorder is not None:
        async_runner.run(match_detail_recorder.start())
    player_identity_recorder = None
    if player_identity_recorder is not None:
        async_runner.run(player_identity_recorder.start())
    ow_hero_leaderboard_sync_service = OWHeroLeaderboardSyncService()
    if not web:
        async_runner.run(ow_hero_leaderboard_sync_service.start())
    previous_match_detail_recorder = dashen_api_client.match_detail_recorder
    previous_player_identity_recorder = dashen_api_client.player_identity_recorder
    previous_request_metrics_recorder = dashen_api_client.request_metrics_recorder
    dashen_api_client.match_detail_recorder = match_detail_recorder
    dashen_api_client.player_identity_recorder = player_identity_recorder
    dashen_api_client.request_metrics_recorder = request_metrics_recorder

    class OverstatsRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "OverstatsCore/0.1"

        def _request_path(self) -> str:
            normalized = normalize_request_metric_url(self.path)
            return normalized.rstrip("/") or "/"

        def do_GET(self) -> None:
            runtime_settings.refresh()
            path = self._request_path()
            self._set_metrics_context(path if path.startswith("/api/v2/") else None)
            if path == "/healthz":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "service": "overstats-core",
                        "default_stream": stream_default(),
                        "dashen_max_concurrent_requests": config.dashen_max_concurrent_requests,
                        "dashen_max_accepted_requests": config.dashen_max_accepted_requests,
                    },
                )
                return

            if path.startswith("/ui/replays/"):
                from .http_server import replay_data
                if not replay_data.local_request(self):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "local_preview_only"})
                    return
                replay = replay_data.resolve(path.removeprefix("/ui/replays/"))
                if replay is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "replay_not_found"})
                else:
                    self._send_binary(HTTPStatus.OK, replay[0], replay[1])
                return

            ui_asset = resolve_http_ui_asset(path)
            if ui_asset is not None:
                self._send_binary(ui_asset.status, ui_asset.body, ui_asset.content_type)
                return

            self._send_json(
                HTTPStatus.NOT_FOUND,
                {
                    "ok": False,
                    "error": "not_found",
                },
            )

        def _run_preview(self, coro):
            if self.headers.get("Accept") != "application/x-ndjson":
                return async_runner.run(coro)
            from queue import SimpleQueue
            from .modules.preview_progress import track

            # Only the HTTP worker writes to the socket. Slow clients must
            # never block the shared asyncio loop.
            events = SimpleQueue()
            history = self.headers.get("X-Preview-History", "")
            if len(history) != 32 or any(c not in "0123456789abcdef" for c in history):
                history = ""
            future = asyncio.run_coroutine_threadsafe(track(coro, events.put, history), async_runner.loop)
            future.add_done_callback(lambda _: events.put(None))
            self.close_connection = True
            self._preview_stream = True
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for stage in iter(events.get, None):
                    self.wfile.write(json.dumps(stage).encode() + b"\n")
                result = future.result()
                self.wfile.write(b'{"stage":"receiving","step":9}\n')
                return result
            except OSError:
                future.cancel()
                raise

        def do_POST(self) -> None:
            runtime_settings.refresh()
            path = self._request_path()
            self._set_metrics_context(path if path.startswith("/api/v2/") else None)
            if path == "/ui/replays/import":
                from .http_server.replays.importer import handle_request
                handle_request(self, replay_reviews.remember)
                return
            if path == "/ui/replays/review":
                replay_reviews.handle_request(self, async_runner.run)
                return
            if path == "/ui/replays/review-ai":
                replay_ai.handle_request(self, async_runner.run)
                return
            if path == "/ui/local-profile":
                self.close_connection = True
                if not local_origin(self):
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "message": "仅支持本机网页访问"})
                    return
                try:
                    if not 0 < int(self.headers.get("Content-Length", 0)) <= 131072:
                        raise ValueError
                    body = self._read_json_body()
                    run = self._run_preview if body.get("action") in ("profile", "today", "match", "rank", "hero_cloud") else async_runner.run
                    result = run(local_profiles.dispatch(body))
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "本地请求无效，请刷新页面后重试"})
                except Exception:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "message": "本人资料查询失败，请检查凭据或网络"})
                else:
                    self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            if path == "/api/v2/mcp/chat":
                self._handle_mcp_chat_post()
                return

            if path == "/api/v2/auto-route":
                self._handle_auto_route_post()
                return

            if path == "/api/v2/internal/player-identity/search":
                self._handle_player_identity_search_post()
                return

            if path == "/api/v2/internal/rank-distribution/image":
                self._handle_internal_rank_distribution_image_post()
                return

            if path == "/api/v2/blizzard-player-search":
                self._handle_blizzard_player_search_post()
                return

            if path == "/api/v2/blizzard-profile/image":
                self._handle_blizzard_profile_image_post()
                return

            if path == "/api/v2/blizzard-profile":
                self._handle_blizzard_profile_post()
                return

            if path == "/api/v2/patch-notes/image":
                self._handle_patch_notes_image_post()
                return

            if path == "/api/v2/patch-notes/replies":
                self._handle_patch_notes_post(replies=True)
                return

            if path == "/api/v2/patch-notes":
                self._handle_patch_notes_post()
                return

            if path == "/api/v2/ow-hero-perk/image":
                self._handle_ow_hero_perk_image_post()
                return

            if path == "/api/v2/ow-hero-perk":
                self._handle_ow_hero_perk_post()
                return

            if path in {"/api/v2/ow_hero_wiki/image", "/api/v2/ow-hero-wiki/image"}:
                self._handle_ow_hero_wiki_image_post()
                return

            if path in {"/api/v2/ow_hero_wiki", "/api/v2/ow-hero-wiki"}:
                self._handle_ow_hero_wiki_post()
                return

            if path == "/api/v2/ow-hero-pick-rate/image":
                self._handle_ow_hero_pick_rate_image_post()
                return

            if path == "/api/v2/ow-hero-pick-rate":
                self._handle_ow_hero_pick_rate_post()
                return

            if path == "/api/v2/dashen-rank-leaderboard/image":
                self._handle_dashen_rank_leaderboard_image_post()
                return

            if path == "/api/v2/dashen-rank-leaderboard":
                self._handle_dashen_rank_leaderboard_post()
                return

            if path == "/api/v2/dashen-hero-leaderboard/image":
                self._handle_dashen_hero_leaderboard_image_post()
                return

            if path == "/api/v2/dashen-hero-leaderboard":
                self._handle_dashen_hero_leaderboard_post()
                return

            if path == "/api/v2/ow-shop/image":
                self._handle_ow_shop_image_post()
                return

            if path == "/api/v2/ow-shop":
                self._handle_ow_shop_post()
                return

            if path == "/api/v2/ow-esports/image":
                self._handle_ow_esports_image_post()
                return

            if path == "/api/v2/ow-esports":
                self._handle_ow_esports_post()
                return

            if path == "/api/v2/ow-guess/replies":
                self._handle_ow_guess_replies_post()
                return

            # Season report is API-only until its layout is approved.
            if path == "/api/v2/dashen-summary/season/image":
                self._handle_dashen_summary_image_post(scope="season")
                return

            if path == "/api/v2/dashen-summary/season":
                self._handle_dashen_summary_post(scope="season")
                return

            if path == "/api/v2/dashen-summary/week/image":
                self._handle_dashen_summary_image_post("week")
                return

            if path == "/api/v2/dashen-summary/week":
                self._handle_dashen_summary_post("week")
                return

            if path == "/api/v2/dashen-summary/yesterday/image":
                self._handle_dashen_summary_image_post("yesterday")
                return

            if path == "/api/v2/dashen-summary/yesterday":
                self._handle_dashen_summary_post("yesterday")
                return

            if path == "/api/v2/dashen-summary/today/image":
                self._handle_dashen_summary_image_post("today")
                return

            if path == "/api/v2/dashen-summary/today":
                self._handle_dashen_summary_post("today")
                return

            if path == "/api/v2/dashen-profile/image":
                self._handle_dashen_profile_image_post()
                return

            if path in {"/api/v2/dashen-profile", "/ui/profile", "/ui/today", "/ui/match"}:
                self._handle_dashen_profile_post(preview=path.startswith("/ui/"))
                return

            if path in {"/api/v2/career-personality", "/api/v2/career-personality/image"}:
                self._handle_career_personality_post(render=path.endswith("/image"))
                return
            if path in {"/api/v2/career-compare", "/api/v2/career-compare/image"}:
                self._handle_career_compare_post(render=path.endswith("/image"))
                return
            if path == "/api/v2/dashen-hero-compare/image":
                self._handle_dashen_hero_compare_image_post()
                return
            if path == "/api/v2/dashen-hero-compare":
                self._handle_dashen_hero_compare_post()
                return
            if path in {"/api/v2/dashen-map-treemap", "/api/v2/dashen-map-treemap/image"}:
                self._handle_dashen_map_treemap_post(render=path.endswith("/image"))
                return

            if path == "/api/v2/dashen-hero-treemap/image":
                self._handle_dashen_hero_treemap_image_post()
                return

            if path == "/api/v2/dashen-hero-treemap":
                self._handle_dashen_hero_treemap_post()
                return

            if path == "/api/v2/dashen-team-overview/image":
                self._handle_dashen_team_overview_image_post()
                return
            if path == "/api/v2/dashen-team-overview":
                self._handle_dashen_team_overview_post()
                return

            if path == "/api/v2/dashen-rank-history/image":
                self._handle_dashen_rank_history_image_post()
                return

            if path == "/api/v2/dashen-rank-history":
                self._handle_dashen_rank_history_post()
                return

            if path == "/api/v2/dashen-quick-strength/image":
                self._handle_dashen_quick_strength_image_post()
                return

            if path == "/api/v2/dashen-quick-strength":
                self._handle_dashen_quick_strength_post()
                return

            if path == "/api/v2/dashen-competitive-strength/image":
                self._handle_dashen_competitive_strength_image_post()
                return

            if path == "/api/v2/dashen-competitive-strength":
                self._handle_dashen_competitive_strength_post()
                return

            if path == "/api/v2/dashen-match/detail/replies":
                self._handle_dashen_match_detail_replies_post()
                return

            if path == "/api/v2/dashen-match/detail/image":
                self._handle_dashen_match_detail_image_post()
                return

            if path == "/api/v2/dashen-match/detail":
                self._handle_dashen_match_detail_post()
                return

            if path == "/api/v2/dashen-match/replies":
                self._handle_dashen_match_replies_post()
                return

            if path == "/api/v2/dashen-match/image":
                self._handle_dashen_match_image_post()
                return

            if path == "/api/v2/dashen-match":
                self._handle_dashen_match_post()
                return

            if path == "/api/v2/dashen-sameplay/detail/replies":
                self._handle_dashen_sameplay_detail_replies_post()
                return

            if path == "/api/v2/dashen-sameplay/detail/image":
                self._handle_dashen_sameplay_detail_image_post()
                return

            if path == "/api/v2/dashen-sameplay/detail":
                self._handle_dashen_sameplay_detail_post()
                return

            if path == "/api/v2/dashen-sameplay/replies":
                self._handle_dashen_sameplay_replies_post()
                return

            if path == "/api/v2/dashen-sameplay/image":
                self._handle_dashen_sameplay_image_post()
                return

            if path == "/api/v2/dashen-sameplay":
                self._handle_dashen_sameplay_post()
                return

            if path != "/api/v2/query":
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {
                        "ok": False,
                        "error": "not_found",
                    },
                )
                return

            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            route = str(payload.get("route") or "default")
            text = str(payload.get("text") or "")
            stream = _coerce_bool(payload.get("stream"), stream_default())
            extra = payload.get("extra")
            if extra is not None and not isinstance(extra, dict):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_extra",
                        "message": "extra must be an object when provided",
                    },
                )
                return

            if stream:
                self._send_stream(
                    HTTPStatus.OK,
                    service.iter_query_events(
                        route=route,
                        text=text,
                        stream=True,
                        extra=extra,
                    ),
                )
                return

            self._send_json(
                HTTPStatus.OK,
                service.handle_query(
                    route=route,
                    text=text,
                    stream=False,
                    extra=extra,
                ),
            )

        def _handle_player_identity_search_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_player_identity_search(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_internal_rank_distribution_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_internal_rank_distribution_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_blizzard_player_search_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_blizzard_player_search(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_blizzard_profile_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_blizzard_profile(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_blizzard_profile_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_blizzard_profile_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_mcp_chat_post(self) -> None:
            from .modules.mcp_chat import chat

            try:
                payload = self._read_json_body()
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json", "message": "需要 JSON 对象。"})
                return
            try:
                result = async_runner.run(chat(service, payload))
            except ModuleError as exc:
                self._send_json(HTTPStatus(exc.status_code), {"ok": False, "error": exc.error, "message": exc.message})
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "message": "MCP 查询失败。"})
            else:
                self._send_json(HTTPStatus.OK, result)

        def _handle_auto_route_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_auto_route(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_match_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_match(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            self._send_json(status, result)

        def _handle_dashen_match_replies_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_match_replies(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_sameplay_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_sameplay(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_sameplay_replies_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_sameplay_replies(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_sameplay_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_sameplay_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_ow_shop_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_shop(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_ow_shop_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_result = async_runner.run(service.handle_ow_shop_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            image_body = image_result
            content_type = "image/png"
            if isinstance(image_result, tuple):
                image_body, content_type = image_result
            self._send_binary(HTTPStatus.OK, image_body, content_type)

        def _handle_ow_esports_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_esports(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_ow_esports_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_ow_esports_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_ow_guess_replies_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_guess_replies(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_patch_notes_post(self, *, replies=False) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_patch_notes_replies(payload) if replies else service.handle_patch_notes(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_patch_notes_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_patch_notes_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_ow_hero_perk_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_hero_perk(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_ow_hero_perk_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_ow_hero_perk_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_ow_hero_wiki_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_hero_wiki(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_ow_hero_wiki_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_ow_hero_wiki_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_ow_hero_pick_rate_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_ow_hero_pick_rate(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_ow_hero_pick_rate_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_ow_hero_pick_rate_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_rank_leaderboard_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_rank_leaderboard(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_rank_leaderboard_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_rank_leaderboard_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_hero_leaderboard_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_hero_leaderboard(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_hero_leaderboard_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_hero_leaderboard_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_profile_post(self, *, preview=False) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                handler = service.handle_profile_preview if preview else service.handle_dashen_profile
                if self._request_path() == "/ui/today":
                    handler = service.handle_today_preview
                elif self._request_path() == "/ui/match":
                    handler = service.handle_match_preview
                run = self._run_preview if preview else async_runner.run
                result = run(handler(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            self._send_json(status, result)

        def _handle_dashen_profile_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_profile_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_career_personality_post(self, *, render=False) -> None:
            try:
                payload = self._read_json_body()
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json", "message": "请求体必须是 JSON 对象。"})
                return
            try:
                result = async_runner.run(service.handle_career_personality(payload, render=render))
            except ModuleError as exc:
                self._send_json(HTTPStatus(exc.status_code), {"ok": False, "error": exc.error, "message": exc.message})
                return
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "career_personality_failed", "message": "生涯人格暂不可用，请稍后重试。"})
                return
            if render:
                self._send_binary(HTTPStatus.OK, result, "image/png")
            else:
                self._send_json(HTTPStatus.OK, result)

        def _handle_career_compare_post(self, *, render=False) -> None:
            try:
                payload = self._read_json_body()
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json", "message": "请求体必须是 JSON 对象。"})
                return
            try:
                result = async_runner.run(service.handle_career_compare(payload, render=render))
            except ModuleError as exc:
                self._send_json(HTTPStatus(exc.status_code), {"ok": False, "error": exc.error, "message": exc.message})
                return
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "career_compare_failed", "message": "生涯对比暂不可用，请稍后重试。"})
                return
            if render:
                self._send_binary(HTTPStatus.OK, result, "image/png")
            else:
                self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_hero_compare_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_hero_compare(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_hero_compare_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_hero_compare_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_map_treemap_post(self, *, render: bool) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json", "message": str(exc)})
                return
            try:
                result = async_runner.run(service.handle_dashen_map_treemap(payload, render=render))
            except ModuleError as exc:
                self._send_json(HTTPStatus(exc.status_code), {
                    "ok": False, "error": exc.error, "message": exc.message, "hint": exc.hint, "details": exc.details,
                })
                return
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {
                    "ok": False, "error": "map_treemap_failed", "message": "地图云图生成失败，请稍后重试。",
                })
                return
            if render:
                self._send_binary(HTTPStatus.OK, result, "image/png")
            else:
                self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_hero_treemap_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = self._run_preview(service.handle_dashen_hero_treemap(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_hero_treemap_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_hero_treemap_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_team_overview_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_team_overview(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_team_overview_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_team_overview_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_rank_history_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = self._run_preview(service.handle_dashen_rank_history(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_rank_history_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_rank_history_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_quick_strength_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_quick_strength(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_quick_strength_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_quick_strength_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_competitive_strength_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_competitive_strength(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_competitive_strength_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_competitive_strength_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_summary_post(self, scope: str) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_summary(payload, scope=scope))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_summary_image_post(self, scope: str) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body, content_type = async_runner.run(service.handle_dashen_summary_image(payload, scope=scope))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, content_type)

        def _handle_dashen_match_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_match_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_match_detail_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_match_detail(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_match_detail_replies_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_match_detail_replies(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_match_detail_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_match_detail_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def _handle_dashen_sameplay_detail_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_sameplay_detail(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_sameplay_detail_replies_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                result = async_runner.run(service.handle_dashen_sameplay_detail_replies(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_json(HTTPStatus.OK, result)

        def _handle_dashen_sameplay_detail_image_post(self) -> None:
            try:
                payload = self._read_json_body()
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "ok": False,
                        "error": "invalid_json",
                        "message": str(exc),
                    },
                )
                return

            try:
                image_body = async_runner.run(service.handle_dashen_sameplay_detail_image(payload))
            except ModuleError as exc:
                self._send_json(
                    HTTPStatus(exc.status_code),
                    {
                        "ok": False,
                        "error": exc.error,
                        "message": exc.message,
                        "hint": exc.hint,
                        "details": exc.details,
                    },
                )
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": "internal_error",
                        "message": "Internal server error. See details.",
                        "details": {
                            "exception": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                )
                return

            self._send_binary(HTTPStatus.OK, image_body, "image/png")

        def log_message(self, format: str, *args: object) -> None:
            return

        def log_request(self, code="-", size="-") -> None:
            if not isinstance(code, int):
                return
            path = getattr(self, "path", "").split("?", 1)[0]
            if path == "/healthz" and code == 200:
                return
            elapsed = (time.monotonic() - getattr(self, "_started_at", time.monotonic())) * 1000
            level = logging.ERROR if code >= 400 else logging.INFO
            logger.log(level, "%s  %-4s  %5.0f ms  %s", int(code), self.command, elapsed,
                       path, exc_info=code >= 400 and sys.exc_info()[0] is not None)

        def _set_metrics_context(self, url: Optional[str]) -> None:
            self._started_at = time.monotonic()
            if not config.enable_database_write:
                self._request_metrics_url = None
                self._request_metrics_recorded = False
                return
            normalized = normalize_request_metric_url(str(url or "").strip())
            self._request_metrics_url = normalized or None
            self._request_metrics_recorded = False

        def _record_module_metric(self, status: HTTPStatus, *, success: bool) -> None:
            if not config.enable_database_write or request_metrics_recorder is None:
                return
            metrics_url = getattr(self, "_request_metrics_url", None)
            if not metrics_url or getattr(self, "_request_metrics_recorded", False):
                return
            self._request_metrics_recorded = True
            async_runner.submit(request_metrics_recorder.enqueue(metrics_url, "module", success))

        def _record_json_metric(self, status: HTTPStatus, payload: Dict[str, object]) -> None:
            success = _is_success_status(status) and payload.get("ok") is True
            self._record_module_metric(status, success=success)

        def _record_binary_metric(self, status: HTTPStatus) -> None:
            self._record_module_metric(status, success=_is_success_status(status))

        def _record_stream_metric(self, status: HTTPStatus) -> None:
            self._record_module_metric(status, success=_is_success_status(status))

        def _read_json_body(self) -> Dict[str, object]:
            length_header = self.headers.get("Content-Length")
            length = int(length_header) if length_header else 0
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            if not raw_body.strip():
                return {}
            try:
                data = json.loads(self._decode_body(raw_body))
            except UnicodeDecodeError as exc:
                raise ValueError(
                    "request body is not valid UTF-8/GBK JSON text; "
                    "Windows cmd users can avoid this by using ASCII bnet_id or --data-binary @body.json"
                ) from exc
            except json.JSONDecodeError as exc:
                raise ValueError(f"malformed json body: {exc.msg}") from exc
            if not isinstance(data, dict):
                raise ValueError("json body must be an object")
            return data

        def _decode_body(self, raw_body: bytes) -> str:
            content_type = self.headers.get("Content-Type") or ""
            charset = ""
            for item in content_type.split(";"):
                item = item.strip()
                if item.lower().startswith("charset="):
                    charset = item.split("=", 1)[1].strip()
                    break

            encodings = []
            if charset:
                encodings.append(charset)
            encodings.extend(["utf-8", "utf-8-sig", "gbk", locale.getpreferredencoding(False)])

            last_error = None
            for encoding in dict.fromkeys(encodings):
                try:
                    return raw_body.decode(encoding)
                except UnicodeDecodeError as exc:
                    last_error = exc
            if last_error:
                raise last_error
            return raw_body.decode("utf-8")

        def _send_json(self, status: HTTPStatus, payload: Dict[str, object]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if getattr(self, "_preview_stream", False):
                self.wfile.write(body + b"\n")
                return
            self.send_response(status)
            if self._request_path() in ("/ui/local-profile", "/ui/replays/review", "/ui/replays/review-ai"):
                self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self._record_json_metric(status, payload)

        def _send_binary(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            path = self._request_path()
            if path.startswith("/ui/replays/"):
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
            elif path.startswith("/ui/replay-icons/") and status == HTTPStatus.OK:
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.send_header("X-Content-Type-Options", "nosniff")
            elif path == "/" or (path.startswith("/ui/") and path.endswith((".js", ".css", ".html"))):
                self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self._record_binary_metric(status)

        def _send_stream(
            self,
            status: HTTPStatus,
            events: Iterable[Dict[str, object]],
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            for item in events:
                self._write_chunk((json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8"))

            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            self._record_stream_metric(status)

        def _write_chunk(self, data: bytes) -> None:
            if not data:
                return
            size = f"{len(data):X}\r\n".encode("ascii")
            self.wfile.write(size)
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()

    server_type = _LocalWebHTTPServer if web else OverstatsHTTPServer
    server = server_type((config.host, config.port), OverstatsRequestHandler)
    asset_warmup_stop = start_query_tool_asset_warmup(query_tool_config)
    original_server_close = server.server_close

    def server_close() -> None:
        asset_warmup_stop.set()
        async_runner.run(local_profiles.close())
        dashen_api_client.match_detail_recorder = previous_match_detail_recorder
        dashen_api_client.player_identity_recorder = previous_player_identity_recorder
        dashen_api_client.request_metrics_recorder = previous_request_metrics_recorder
        if not web:
            async_runner.run(ow_hero_leaderboard_sync_service.close())
        if player_identity_recorder is not None:
            async_runner.run(player_identity_recorder.close())
        if match_detail_recorder is not None:
            async_runner.run(match_detail_recorder.close())
        if request_metrics_recorder is not None:
            async_runner.run(request_metrics_recorder.close())
        async_runner.close()
        original_server_close()

    server.server_close = server_close
    server.ow_hero_leaderboard_sync_service = ow_hero_leaderboard_sync_service
    return server
