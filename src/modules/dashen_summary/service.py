from __future__ import annotations

from ..preview_progress import report

from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional

try:
    from overstats.src.modules.errors import ModuleError
    from overstats.src.modules.bnet_search import BnetSearchModule, BnetSearchResult, bnet_search_module
except ModuleNotFoundError:
    from src.modules.errors import ModuleError
    from src.modules.bnet_search import BnetSearchModule, BnetSearchResult, bnet_search_module

from .requests import DashenSummaryQuery, DashenSummaryRequests, decode_summary_image_base64
from .runtime.summary_style import SUMMARY_THEME_VARIANTS


@dataclass(frozen=True)
class DashenSummaryOutput:
    scope: str
    title: str
    customer_token: str
    full_id: str
    bnet_id: str
    worker_url: str
    match_count: int
    all_match_count: int
    payload_kb: int
    timings: List[Dict[str, Any]]
    image_base64: str
    image_bytes: bytes
    image_media_type: str
    resolved_bnet: Optional[BnetSearchResult] = None


class DashenSummaryModule:
    def __init__(self, search_module: Optional[BnetSearchModule] = None) -> None:
        self.requests = DashenSummaryRequests()
        self.search_module = search_module or bnet_search_module

    async def preview_summary(self, query, options, client=None):
        import base64
        from .engine import _load_runtime
        from .preview_period import resolve_period

        scope = options.get("scope", "today")
        start, end = resolve_period(scope, options.get("date"), end_date=options.get("end_date"))
        query = replace(query, scope=scope,
                        preview_period=(start.isoformat(), end.isoformat()))

        runtime = _load_runtime().dashen
        regions = []
        binding = runtime.preview_client.set(client)
        capture = runtime.preview_regions.set(regions)
        try:
            result = await self.query_summary(query)
            return {"ok": True, "image": base64.b64encode(result.image_bytes).decode("ascii"),
                    "regions": regions}
        finally:
            runtime.preview_regions.reset(capture)
            runtime.preview_client.reset(binding)

    async def query_stats(self, query: DashenSummaryQuery) -> Dict[str, Any]:
        from .engine import render_summary_payload

        resolved, _ = await self._resolve_query(query)
        return await render_summary_payload(resolved, stats_only=True)

    async def query_summary(self, query: DashenSummaryQuery) -> DashenSummaryOutput:
        theme = query.theme.strip().lower()
        if theme != "auto" and theme not in SUMMARY_THEME_VARIANTS:
            raise ModuleError(
                error="invalid_summary_theme",
                message=f"Unsupported summary theme: {theme}",
                status_code=400,
                details={"supported_themes": ["auto", *SUMMARY_THEME_VARIANTS]},
            )
        query = replace(query, theme=theme)
        report("正在查找战网 ID" if not query.customer_token else "正在读取玩家信息", 1)
        query, resolved_bnet = await self._resolve_query(query)
        worker_result = await self.requests.render_summary(query)
        image_bytes, image_media_type = decode_summary_image_base64(worker_result.image_base64)
        payload = worker_result.payload
        full_id = str(payload.get("full_id") or query.full_id or query.bnet_id).strip()
        bnet_id = str((resolved_bnet.bnet_id if resolved_bnet else query.bnet_id) or "").strip()
        return DashenSummaryOutput(
            scope=worker_result.scope,
            title=worker_result.title,
            customer_token=query.customer_token,
            full_id=full_id,
            bnet_id=bnet_id,
            worker_url=worker_result.worker_url,
            match_count=int(payload.get("match_count") or 0),
            all_match_count=int(payload.get("all_match_count") or 0),
            payload_kb=int(payload.get("payload_kb") or 0),
            timings=list(payload.get("timings") or []),
            image_base64=worker_result.image_base64,
            image_bytes=image_bytes,
            image_media_type=image_media_type,
            resolved_bnet=resolved_bnet,
        )

    async def _resolve_query(self, query: DashenSummaryQuery) -> tuple[DashenSummaryQuery, Optional[BnetSearchResult]]:
        if query.customer_token:
            resolved_full_id = str(query.full_id or query.bnet_id).strip()
            return replace(query, full_id=resolved_full_id), None

        lookup_text = str(query.bnet_id or query.full_id or "").strip()
        if not lookup_text:
            raise ModuleError(
                error="missing_target",
                message="Missing query target: bnet_id, full_id or customer_token is required.",
                status_code=400,
                hint='Example: {"bnet_id":"Player#12345"}',
            )

        search_output = await self.search_module.search(lookup_text, render=False)
        customer_token = search_output.result.customer_token
        if not customer_token:
            payload: Dict[str, Any] = search_output.result.payload
            data = payload.get("data") if isinstance(payload, dict) else None
            raise ModuleError(
                error="bnet_not_found",
                message=f"Could not resolve customerToken from bnet_id: {lookup_text}",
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

        resolved_query = replace(
            query,
            customer_token=customer_token,
            bnet_id=search_output.result.bnet_id or lookup_text,
            full_id=search_output.result.full_id or lookup_text,
            icon_url=search_output.result.icon_url,
        )
        return resolved_query, search_output.result


dashen_summary_module = DashenSummaryModule()
