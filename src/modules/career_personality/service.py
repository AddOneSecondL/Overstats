"""Authenticated, read-only lifetime personality reports for the mini-program API."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

import httpx

from ...constants import iter_hero_alias_pairs
from ..career_compare.metrics import rows
from ..career_compare.service import CareerCompareModule
from ..dashen_hero_treemap.mini_program import MODE_TYPES, validate_xcxtoken
from ..dashen_hero_treemap.requests import normalize_treemap_mode
from ..errors import ModuleError
from .averages import attach_means
from .engine import analyze_career
from .tags import load_catalog, resolve_hero_tag


@dataclass(frozen=True)
class CareerPersonalityQuery:
    player: str
    xcxtoken: str = field(default="", repr=False)
    mode: str = "quick"
    hero: str = ""
    view: str = "full"


@dataclass(frozen=True)
class CareerPersonalityOutput:
    data: dict
    image: Any = None

    def to_dict(self):
        return self.data


class CareerPersonalityModule:
    def __init__(self, *, search_module=None, transport=None, reader=None, catalog=None):
        self.transport = transport
        self.reader = reader or CareerCompareModule(search_module=search_module, transport=transport)
        self.catalog = catalog

    async def _roles(self, client, side, token, mode):
        fetch = getattr(self.reader, "fetch_role_charts", None)
        if not fetch or not side["player"].get("bnet_id"):
            return []
        try:
            return await asyncio.wait_for(fetch(client, side, token, mode), timeout=6)
        except ModuleError as exc:
            if exc.status_code == 401 or exc.error == "mini_program_target_mismatch":
                raise
        except asyncio.TimeoutError:
            pass
        side.setdefault("notes", []).append("职责雷达暂不可用，保留同英雄的生涯统计。")
        return []

    async def _supplement(self, client, side, token, mode, data):
        """Use the verified lifetime endpoints for at most three visible heroes."""
        complete = getattr(self.reader, "complete_hero", None)
        if not complete or not side["player"].get("bnet_id"):
            return False
        ids = {h["hero_id"] for h in data["heroes"]
               if h["hero_id"] and h["name"] in data["combat"]["featured"]}
        selected = {}
        for raw in rows(side["heroes_raw"]):
            key = str(raw.get("hero_id") or "")
            if key in ids:
                selected.setdefault(key, raw)
        notes = side.setdefault("notes", [])

        async def fill(hero):
            try:
                await asyncio.wait_for(complete(client, side, hero, token, mode), timeout=8)
            except asyncio.TimeoutError:
                notes.append("英雄专项补查超时，保留已取得的生涯数据。")

        missing = [h for h in selected.values()
                   if not rows(h.get("summary")) or not rows(h.get("hero_specific_summary"))
                   or not isinstance(h.get("hexagon_chart"), dict) or not rows(h["hexagon_chart"].get("dimensions"))]
        results = await asyncio.gather(*(fill(h) for h in missing), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return bool(missing)

    async def query_personality(self, query: CareerPersonalityQuery, *, render=False):
        token = validate_xcxtoken(query.xcxtoken)
        target = str(query.player or "").strip()
        if not target:
            raise ModuleError(error="missing_target", message="生涯人格测试需要完整战网名称或九位数字 ID。", status_code=400)
        try:
            mode = normalize_treemap_mode(query.mode, allow_stadium=True)
        except ValueError:
            raise ModuleError(error="invalid_career_personality_mode", message="未知生涯人格模式。", status_code=400) from None
        if mode not in MODE_TYPES:
            raise ModuleError(error="unsupported_career_personality_mode", message="生涯人格支持快速、竞技、角斗快速和角斗竞技。", status_code=400)
        view = str(query.view or "full").lower().strip()
        if view not in ("full", "card", "detail"):
            raise ModuleError(error="invalid_career_personality_view", message="view 仅支持 full、card、detail。")
        catalog = self.catalog or load_catalog()
        focus = str(query.hero or "").strip()
        if focus:
            aliases = {a.casefold(): b for a, b in iter_hero_alias_pairs()}
            tag = resolve_hero_tag(aliases.get(focus.casefold(), focus), catalog)
            if tag:
                focus = tag["name"]

        def analyze(side, charts=None):
            return analyze_career(side["heroes_raw"], side["player"], mode, catalog=catalog,
                                  notes=side.get("notes"), focus=focus or None, role_charts=charts)

        compact = render and view == "card"
        async with httpx.AsyncClient(timeout=25, follow_redirects=False, trust_env=False,
                                     transport=self.transport, headers={"Accept-Encoding": "gzip, deflate"}) as client:
            # Shared reader validates identity and only supplements details from the same scope.
            # Do not use query_compare(), whose final output selects only the top three heroes.
            side = await self.reader.fetch_player(client, target, token, mode)
            data = analyze(side)
            if focus and not any(h["name"] == focus for h in data["heroes"]):
                raise ModuleError(error="career_personality_hero_not_found",
                                  message="当前模式找不到该英雄的正时长记录。", status_code=404)
            if not compact and data["heroes"]:
                results = await asyncio.gather(self._supplement(client, side, token, mode, data),
                                               self._roles(client, side, token, mode), return_exceptions=True)
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                if results[0] or results[1] or side.get("notes"):
                    data = analyze(side, results[1])
        if not compact:
            await attach_means(data)
        data["view"] = view
        data["fetched_at"] = datetime.now(timezone.utc).isoformat()
        data["source_scope"] = {"mode": mode, "season_id": "total", "time_precision": "rounded_hours"}
        image = None
        if render:
            from .render import render_career_personality
            from ..dashen_hero_treemap.render import RenderedImage

            def encode():
                canvas = render_career_personality(data)
                buffer = BytesIO()
                canvas.save(buffer, format="PNG")
                return RenderedImage(buffer.getvalue())
            image = await asyncio.to_thread(encode)
        return CareerPersonalityOutput(data, image)


career_personality_module = CareerPersonalityModule()
