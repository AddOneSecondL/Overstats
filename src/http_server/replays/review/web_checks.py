"""Offline integration checks for the local-only review endpoint and shared AI client."""
from __future__ import annotations

import asyncio
import base64
from email.message import Message
import gzip
from http import HTTPStatus
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from ... import replay_review as review
from ....modules.dashen_match import service
from .checks import reply
from .web import web_job, web_messages, web_report


def fixture():
    data = dict(version=2, start=100, end=110, tick_ms=20, slots=[5, 2], heroes=["", "安娜", "半藏"],
                names={"2": ["私有名#123", "A"], "5": ["私有名#456", "B"]},
                objective=dict(code="X9Y9Z9", map="测试地图", kind="escort", rounds=[[101, 105], [107, 110]],
                               capture=[[[101, 0], [102, 100]], [[107, 0]]], track=[[103, 1], [105, 2]]),
                hp={"5": [[104, 0, None]]}, hud={"charge": {}},
                events=[[101, "u", 2, None, "终极技能", None],
                        [103, "d", 2, 5, "命中", 100, None, None, 0],
                        [106, "d", 2, 5, "回合外", 100, None, None, 1],
                        [108, "d", 5, 2, "命中", 25, None, None, 2]])
    pos = pack("<hhhBB", 0, 0, 0, 1, 0) * 11 + pack("<hhhBB", 0, 128, 0, 2, 0) * 11
    return data, pos


def answer(job):
    local = job.scope == "local"
    refs = ["EV1", "H104-B05-0"] if local else ["EV1", "CNT_R1"]
    return dict(reply("timeline" if local else "round_trace", refs, tick=103),
                match_id=job.match["id"], scope_id=job.scope_id,
                summary=dict(headline="回看命中", takeaway="检查接下来的记录", evidence_ids=refs))


class WebReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data, self.pos = fixture()
        self.global_job = web_job(self.data, self.pos)
        self.local_job = web_job(self.data, self.pos, scope="local", tick=103)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.record = dict(code="A1B2C3", tactical=True)
        self.folder = self.root / self.record["code"]
        self.folder.mkdir()
        (self.folder / "record.json").write_bytes(review.library._encode(self.record))
        (self.folder / "tactical.gz").write_bytes(gzip.compress(review.library._encode(self.data)))
        (self.folder / "positions.gz").write_bytes(gzip.compress(self.pos))
        self.provider = Mock(review_model=Mock(return_value="test-model"),
                             request_review_json=AsyncMock(return_value=answer(self.global_job)))
        self.reviews = review.ReplayReviews(self.provider, self.root)
        self.request = dict(code=self.record["code"], action="analyse", scope="global")

    def test_anon_rounds_focus_and_heroes(self):
        messages = str(web_messages(self.global_job)) + str(web_messages(self.local_job))
        for private in ("私有名", self.record["code"], "X9Y9Z9"):
            self.assertNotIn(private, messages)
        events = self.global_job.evidence
        self.assertNotIn("EV2", events)
        self.assertNotIn("EV2", self.local_job.evidence)
        self.assertEqual(events["COVER"]["value"]["outside_rows"], 1)
        self.assertEqual(events["EV1"]["value"]["hero"], "半藏")
        self.assertEqual(events["EV1"]["value"]["target_hero"], "安娜")
        self.assertEqual(events["O105"]["value"]["progress"], 2)
        self.assertEqual(events["O102"]["value"]["unit"], "%")
        self.assertEqual(self.local_job.window["focus_players"], ["A02", "B05"])
        self.assertEqual((self.local_job.window["start_tick"], self.local_job.window["end_tick"]), (101, 105))
        self.assertNotIn("EV3", self.local_job.evidence)
        selected = web_job(self.data, self.pos, scope="local", tick=103, player=5)
        self.assertEqual(selected.window["focus_players"][0], "B05")
        self.assertNotEqual(selected.match["id"], self.local_job.match["id"])
        for tick, player in ((106, 0), (110, 99)):
            with self.assertRaises(ValueError):
                web_job(self.data, self.pos, scope="local", tick=tick, player=player)

    def test_reject_bad_summary_and_cross_round(self):
        with self.assertRaises(ValueError):
            web_report(self.local_job, answer(self.global_job))
        bad = answer(self.global_job)
        bad["summary"]["evidence_ids"] = ["EV0", "EV1"]
        with self.assertRaises(ValueError):
            web_report(self.global_job, bad)
        bad = answer(self.global_job)
        bad["findings"][0]["evidence_ids"].append("EV3")
        with self.assertRaises(ValueError):
            web_report(self.global_job, bad)

    async def test_only_explicit_generation_and_coalescing(self):
        info = await self.reviews.dispatch(dict(self.request, action="status"))
        self.assertIsNone(info["report"])
        self.provider.request_review_json.assert_not_awaited()
        begun = asyncio.Event()
        release = asyncio.Event()

        async def respond(messages):
            self.assertEqual(messages, web_messages(self.global_job))
            begun.set()
            await release.wait()
            return answer(self.global_job)

        self.provider.request_review_json.side_effect = respond
        task = asyncio.create_task(self.reviews.dispatch(self.request))
        await asyncio.wait_for(begun.wait(), timeout=3)
        shared = asyncio.create_task(self.reviews.dispatch(self.request))
        self.assertTrue((await self.reviews.dispatch(dict(self.request, action="status")))["pending"])
        release.set()
        a, b = await asyncio.gather(task, shared)
        self.assertEqual(a["report"], b["report"])
        self.assertEqual(a["report"]["source"], "api")
        self.assertEqual(set(a["report"]["evidence"]), {"EV1", "CNT_R1"})
        self.assertTrue((await self.reviews.dispatch(self.request))["cached"])
        self.provider.request_review_json.assert_awaited_once()
        await self.reviews.dispatch(dict(self.request, refresh=True))
        self.assertEqual(self.provider.request_review_json.await_count, 2)

    async def test_offline_preview_without_key_and_stale_evidence(self):
        self.provider.review_model.return_value = ""
        review.save_evaluations(self.root, self.record["code"], "offline", [(103, 0, answer(self.local_job))])
        body = dict(self.request, scope="local", tick=103, action="status")
        info = await self.reviews.dispatch(body)
        self.assertFalse(info["ready"])
        self.assertEqual(info["report"]["source"], "evaluation")
        self.assertIsNone((await self.reviews.dispatch(dict(body, tick=104)))["report"])
        with self.assertRaises(review.ReviewError):
            await self.reviews.dispatch(self.request)
        self.data["events"][1][5] = 99
        (self.folder / "tactical.gz").write_bytes(gzip.compress(review.library._encode(self.data)))
        self.assertIsNone((await self.reviews.dispatch(body))["report"])
        self.provider.request_review_json.assert_not_awaited()

    async def test_saved_result_survives_prompt_change_without_new_billing(self):
        model = answer(self.local_job)
        receipt = dict(input=21, output=30, total=51, cached=10, reasoning=11, source="reported")
        digest = review._digest(review.historical_messages(self.local_job))
        saved = dict(tick=103, player=0, digest=digest, answer=model, model="prior", receipt=receipt)
        path = self.folder / "review-examples.json"
        path.write_bytes(review.library._encode([saved]))
        body = dict(self.request, scope="local", action="status", tick=103)
        info = await self.reviews.dispatch(body)
        self.assertTrue(info["samples"][0]["saved"] and info["cached"])
        self.assertEqual(info["report"]["source"], "saved")
        self.assertEqual(info["report"]["usage"], receipt)
        self.assertEqual(len(info["report"]["guide"]["cards"]), 1)
        self.assertEqual(info["report"]["findings"][0]["observed"], model["findings"][0]["observed"])
        receipt["input"] = -100
        path.write_bytes(review.library._encode([saved]))
        self.assertIsNone((await self.reviews.dispatch(body))["report"])
        receipt["input"] = 21
        saved["digest"] = "0" * 64
        path.write_bytes(review.library._encode([saved]))
        self.assertIsNone((await self.reviews.dispatch(body))["report"])
        self.provider.request_review_json.assert_not_awaited()

    async def test_invalid_request_and_answer_never_cached(self):
        for change in ({"code": "../A1B2C3"}, {"scope": "local", "tick": True}, {"player": -1},
                       {"messages": []}, {"refresh": 1}, {"action": "upload"}, {"example": True}):
            with self.assertRaises(ValueError):
                await self.reviews.dispatch(dict(self.request, **change))
        self.provider.request_review_json.assert_not_awaited()
        self.provider.request_review_json.return_value = answer(self.local_job)
        with self.assertRaises(review.ReviewError) as failed:
            await self.reviews.dispatch(self.request)
        self.assertEqual(failed.exception.status, HTTPStatus.BAD_GATEWAY)
        self.assertIsNone((await self.reviews.dispatch(dict(self.request, action="status")))["report"])

    async def test_temporary_previews_do_not_write_to_library(self):
        assets = {k: base64.b64encode((self.folder / k).read_bytes()).decode()
                  for k in ("tactical.gz", "positions.gz")}
        result = dict(item=dict(self.record, code="AAAA01"), assets=assets)
        self.reviews.remember(result)
        body = dict(self.request, code="AAAA01", preview=result["item"]["review_preview"])
        self.assertEqual((await self.reviews.dispatch(body))["report"]["count"], len(self.global_job.evidence))
        self.assertFalse((self.root / "AAAA01").exists())
        for code in ("AAAA02", "AAAA03"):
            self.reviews.remember(dict(item=dict(self.record, code=code), assets=assets))
        with self.assertRaises(review.ReviewError):
            await self.reviews.dispatch(body)

    async def test_shared_transport(self):
        module = object.__new__(service.DashenMatchModule)
        self.enterContext(patch.object(service.app_config, "ANALYSIS_BASE_URL", "https://example.invalid/v1"))
        self.enterContext(patch.object(service.app_config, "ANALYSIS_API_KEY", "offline-test"))
        self.enterContext(patch.object(service.app_config, "ANALYSIS_OPENAI_MODEL", "test-model"))
        result = json.dumps(answer(self.local_job))
        module._call_openai_compatible = AsyncMock(return_value={"choices": [{"message": {"content": result}}]})
        response = await review.ReplayReviews(module, self.root).dispatch(dict(self.request, scope="local", tick=103))
        url, _, payload = module._call_openai_compatible.await_args.args
        self.assertEqual(url, "https://example.invalid/v1/chat/completions")
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"], web_messages(self.local_job))
        self.assertEqual(response["report"]["window"]["focus_tick"], 103)
        self.assertNotIn("offline-test", str(response))

    def test_reject_foreign_origin_and_large_post(self):
        for origin, size, status in (("https://example.invalid", 50, 403), ("http://127.0.0.1:18080", 4000, 400)):
            headers = Message()
            headers["Content-Type"] = "application/json"
            headers["Host"] = "127.0.0.1:18080"
            headers["Origin"] = origin
            headers["Content-Length"] = str(size)
            handler = SimpleNamespace(headers=headers, server=SimpleNamespace(server_address=("127.0.0.1", 18080)),
                                      client_address=("127.0.0.1", 1), _send_json=Mock())
            self.reviews.handle_request(handler, None)
            self.assertEqual(handler._send_json.call_args.args[0], status)
