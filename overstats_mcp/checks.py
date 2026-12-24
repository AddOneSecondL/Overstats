"""Offline integration tests. Run from the repository root with both requirements installed."""
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp.exceptions import ToolError

from src import server as core
from src.modules.dashen_summary import engine
from .client import OverstatsClient
from .server import create_mcp
from .views import detail, summary

TAG = "测试#1234"
SECRET = "self-query-v1.fixture-credential"
ROOT = Path(__file__).resolve().parents[1]


class ProtocolChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Use actual routing and serialization; replace upstream calls and maintenance jobs.
        self.enterContext(patch.object(core, "start_query_tool_asset_warmup", return_value=threading.Event()))
        config = NS(host="127.0.0.1", port=0, dashen_max_concurrent_requests=2,
                    dashen_max_accepted_requests=6, enable_database_write=False, use_stream_response=False)
        server = core.create_server(config, web=True)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = "http://127.0.0.1:" + str(server.server_port)

        def fake(module, method, result):
            return self.enterContext(patch.object(module, method, new=AsyncMock(return_value=result)))

        resolved = NS(query=TAG, full_id=TAG, bnet_id="123", customer_token=SECRET, icon_url="")
        common = dict(resolved_bnet=resolved, customer_token=SECRET)
        row = {"matchId": "sample", "matchRet": 1, "kill": 4, "customerToken": SECRET,
               "heroGuid": "207165582859042818", "title": {"token": SECRET}}
        role = {"roleType": "healer", "lastRankInfo": {"rankScore": 395, "cookie": SECRET}}
        bundle = NS(logical_season=22, request_season=22, profile_card={"data": {"name": TAG, "token": SECRET}},
                    sport={"data": {"guideCountData": [role]}}, leisure={"data": {"presetsyList": [row]}})
        fake(core.dashen_profile_module, "query_profile", NS(**common, bundle=bundle))
        entry = NS(to_dict=lambda: {"name": "测试", "is_public": True, "token": SECRET})
        fake(core.blizzard_player_search_module, "search", NS(
            query=NS(name="测试", locale="zh-tw", order_by="", offset=0, limit=5, blizzard_id=""),
            results=[entry], total=1, resolved=None))
        self.listing = fake(core.dashen_match_module, "query_match_list", NS(**common, matches=[row, row]))
        match_info = NS(match_id="sample", match_kind="normal", source_match=row,
                        payload={"data": {"teammateList": [row], "enemyList": [{"name": SECRET}]}})
        self.detail = fake(core.dashen_match_module, "query_match_detail_by_index", NS(**common, detail=match_info))
        fake(core.dashen_rank_history_module, "query_rank_history", NS(
            **common, full_id=TAG, bnet_id="123", start_season=20, end_season=22, missing_assets=[SECRET],
            seasons=[{"season": 22, "competitive": {"roles": [{"peak": {"rank_score": 395, "key": SECRET}}]}}]))
        player = NS(customer_token=SECRET, to_dict=lambda: {"customer_token": SECRET})
        fake(core.dashen_sameplay_module, "query_sameplay_list", NS(
            player1=player, player2=player, summary={"scan_complete": False, "token": SECRET}, matches=[row]))
        fake(core.dashen_summary_module.search_module, "search", NS(result=resolved))
        self.enterContext(patch.object(engine, "_load_runtime", return_value=NS()))
        self.enterContext(patch.object(engine, "_should_include_previous_season", return_value=False))
        self.render = fake(engine, "_build_image_base64", "")
        self.weather = fake(engine, "_get_weather_matches", [])
        now = int(time.time() * 1000)
        fake(engine, "_get_summary_match_lists_with_fight", [
            dict(row, beginTs=now), {"beginTs": now, "matchRet": -1}, {"beginTs": now, "matchRet": 0},
            {"beginTs": now - 9 * 86400000, "matchRet": 1},
        ])

    async def exercise(self, read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            self.assertEqual({tool.name for tool in tools}, {
                "search_player", "get_profile", "get_matches", "get_match_detail",
                "get_summary", "get_rank_history", "get_sameplay",
            })
            for tool in tools:
                self.assertTrue(tool.annotations.readOnlyHint and tool.outputSchema)
                self.assertNotIn("token", str(tool.inputSchema))

            async def call(name, **args):
                result = await session.call_tool(name, args)
                self.assertNotIn(SECRET, result.model_dump_json())
                self.assertFalse(result.isError, result.content)
                self.assertIsInstance(result.structuredContent, dict)
                return result.structuredContent

            self.assertEqual((await call("search_player", query=TAG))["matches"][0]["full_id"], TAG)
            self.assertEqual((await call("search_player", query="测试"))["source"], "blizzard")
            profile = await call("get_profile", bnet_id=TAG)
            self.assertEqual(profile["sport"]["roles"][0]["lastRankInfo"], {"rankScore": 395})
            self.assertTrue(profile["leisure"]["presetsHeroUseSummaryList"][0]["heroName"])
            options = {"limit": 1, "hero": "安娜", "mode": "competitive", "sort": "治疗"}
            listing = await call("get_matches", bnet_id=TAG, options=options)
            self.assertEqual(listing["count"], 1)
            self.assertTrue(listing["matches"][0]["heroName"])
            detail = await call("get_match_detail", bnet_id=TAG, options=options, expected_match_id="sample")
            self.assertEqual(detail["scoreboard"]["teammateList"][0]["kill"], 4)
            self.assertEqual(self.listing.await_args.args[0].filters, self.detail.await_args.args[0].filters)
            self.assertEqual(self.detail.await_args.args[0].target_count, 1)
            history = await call("get_rank_history", bnet_id=TAG, start_season=20, end_season=22)
            self.assertEqual(history["seasons"][0]["competitive"][0]["peak"]["rank_score"], 395)
            same = await call("get_sameplay", player1_bnet_id=TAG, player2_bnet_id="队友#1234")
            self.assertFalse(same["summary"]["scan_complete"])
            stats = (await call("get_summary", bnet_id=TAG, scope="week"))["summary"]
            self.assertEqual([stats[k] for k in ("match_count", "wins", "losses", "draws")], [3, 1, 1, 1])
            self.assertEqual(stats["averages"]["kill"], {"samples": 1, "mean": 4})
            self.render.assert_not_awaited()
            self.weather.assert_not_awaited()

            for name, args in [
                ("get_matches", {"options": {"limit": 21}}),
                ("get_matches", {"options": {"customer_token": "ignored"}}),
                ("get_summary", {"scope": "season"}),
                ("get_match_detail", {"index": -1}),
                ("get_match_detail", {"index": 2, "options": {"limit": 2}}),
                ("get_match_detail", {"expected_match_id": "changed"}),
                ("get_rank_history", {"start_season": 22, "end_season": 20}),
                ("get_profile", {"bnet_id": "invalid"}),
            ]:
                result = await session.call_tool(name, {"bnet_id": TAG, **args})
                self.assertTrue(result.isError, (name, args))
                self.assertNotIn(SECRET, result.model_dump_json())
            self.listing.assert_awaited_once()

    async def test_mcp_chat_http(self):
        from src.modules import mcp_chat as chat
        import json

        seen = []
        def model(request):
            self.assertEqual(str(request.url), "https://deepseek.invalid/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer analysis-test")
            body = json.loads(request.content)
            seen.append(body)
            self.assertEqual(body["model"], "configured-model")
            self.assertNotIn(SECRET, str(body))
            self.assertNotIn("private_credentials", str(body))
            self.assertNotIn("$ref", str(body["tools"]))
            if len(seen) == 1:
                self.assertEqual(len(body["tools"]), 7)
                message = {"role": "assistant", "tool_calls": [
                    {"id": "one", "type": "function", "function": {"name": "get_matches",
                     "arguments": json.dumps({"bnet_id": "自己#0", "options": {"limit": 1}})}}]}
            else:
                result = json.loads(body["messages"][-1]["content"])
                self.assertEqual(result["matches"][0]["kill"], 4)
                self.assertNotIn("bnet_id", result["player"])
                message = {"role": "assistant", "content": "消灭 4 人"}
            return httpx.Response(200, json={"choices": [{"message": message}]})

        config = chat.app_config
        self.enterContext(patch.object(config, "ANALYSIS_BASE_URL", "https://deepseek.invalid/v1", create=True))
        self.enterContext(patch.object(config, "ANALYSIS_API_KEY", "analysis-test", create=True))
        self.enterContext(patch.object(config, "ANALYSIS_DEEPSEEK_MODEL", "configured-model", create=True))
        self.enterContext(patch.object(chat, "build_analysis_async_client",
                         side_effect=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(model))))
        payload = {"text": "最近一场", "bnet_id": TAG, "targets": []}
        url = self.url + "/api/v2/mcp/chat"
        async with httpx.AsyncClient(trust_env=False) as http:
            bad = await http.post(url, json={"text": "token:secret"})
            self.assertEqual(bad.status_code, 400)
            blocked = await http.post(url, json={**payload, "private_query_mode": 2})
            self.assertEqual(blocked.status_code, 403)
            result = await http.post(url, json=payload)
            self.assertEqual(result.json(), {"ok": True, "answer": "消灭 4 人", "tools": ["get_matches"]})
            self.assertEqual(self.listing.await_args.args[0].bnet_id, TAG)
            self.assertEqual(len(seen), 2)
            seen.clear()
            denied = await http.post(url, json={"text": "我的战绩", "targets": []})
            self.assertEqual(denied.json()["error"], "missing_binding")
            self.listing.assert_awaited_once()

    async def test_mcp_chat_cannot_query_unapproved_player(self):
        from src.modules.mcp_chat import Backend
        backend = Backend(core.OverstatsCoreService(), "看 A#1234", {"targets": []})
        with self.assertRaises(core.ModuleError):
            await backend.dispatch("dashen-match", {"bnet_id": "A#1234"})
        self.listing.assert_not_awaited()

    async def test_stdio(self):
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "run_mcp.py"), "--base-url", self.url])
        async with stdio_client(params) as streams:
            await self.exercise(*streams)

    async def test_default_summary_and_image_unchanged(self):
        service = core.OverstatsCoreService()
        rendered = NS(scope="today", title="今日总结", customer_token=SECRET, resolved_bnet=None,
                      full_id=TAG, bnet_id="123", worker_url="local-module", match_count=1,
                      all_match_count=10, payload_kb=1, timings=[], image_bytes=b"png", image_media_type="image/png")
        with patch.object(core.dashen_summary_module, "query_summary", AsyncMock(return_value=rendered)):
            normal = await service.handle_dashen_summary({"bnet_id": TAG})
            self.assertEqual(normal["summary"]["all_match_count"], 10)
            image = await service.handle_dashen_summary_image({"bnet_id": TAG, "stats_only": True})
            self.assertEqual(image, (b"png", "image/png"))

    async def test_streamable_http(self):
        mcp = create_mcp(OverstatsClient(self.url))
        transport = httpx.ASGITransport(app=mcp.streamable_http_app())
        async with mcp.session_manager.run(), httpx.AsyncClient(transport=transport) as client:
            async with streamable_http_client("http://127.0.0.1:18081/mcp", http_client=client) as streams:
                await self.exercise(*streams[:2])


class AdapterChecks(unittest.IsolatedAsyncioTestCase):
    def test_nested_stadium_scoreboard(self):
        player = {"heroList": [{"heroGuid": "207165582859042818", "token": SECRET}], "kill": 2}
        payload = {"totalCount": {"teammateList": [player]}, "roundCountList": [{"matchRet": 1}]}
        result = detail({"detail": {"data": {"matchInfo": payload}}})
        self.assertTrue(result["scoreboard"]["teammateList"][0]["heroes"])
        self.assertEqual(result["rounds"][0]["result"], "胜利")
        self.assertNotIn(SECRET, str(result))

    async def test_timeout_and_response_limit(self):
        def timeout(request):
            raise httpx.ReadTimeout(SECRET)

        for handler in (timeout, lambda request: httpx.Response(200, content=b"x" * (8 * 1024 * 1024 + 1))):
            client = OverstatsClient(transport=httpx.MockTransport(handler))
            with self.assertRaises(ToolError) as caught:
                await client.post("dashen-profile")
            self.assertNotIn(SECRET, str(caught.exception))

    async def test_errors_never_forward_backend_text(self):
        for response in (httpx.Response(404, json={"ok": False, "error": "bnet_not_found", "hint": SECRET}),
                         httpx.Response(200, json={"ok": False, "message": SECRET}),
                         httpx.Response(502, text=SECRET), httpx.Response(429, text=SECRET)):
            client = OverstatsClient(transport=httpx.MockTransport(lambda request: response))
            with self.assertRaises(ToolError) as caught:
                await client.post("dashen-profile")
            self.assertNotIn(SECRET, str(caught.exception))

    def test_old_backend_and_missing_metrics(self):
        result = summary({"summary": {"match_count": 2, "worker_url": SECRET}})
        self.assertIn("notice", result["summary"])
        self.assertNotIn(SECRET, str(result))
        stats = engine.period_stats([{"matchRet": 2}, {"kill": "bad"}, {"kill": "0"}])
        self.assertEqual(stats["losses"], 1)
        self.assertEqual(stats["unknown"], 2)
        self.assertEqual(stats["averages"]["kill"], {"mean": 0, "samples": 1})
