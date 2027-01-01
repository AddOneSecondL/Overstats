"""Offline checks of replay-specific settings, transport, coaching and token accounting."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from email.message import Message
import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import httpx

from ... import replay_review as review
from ...replay_ai import AIError, ReplayAI, input_estimate, measure
from .personal import personal_job, personal_report
from .personal_checks import advice
from .web import web_job, web_messages, web_report
from .web_checks import answer, fixture


class TokenTests(unittest.TestCase):
    def test_provider_variants_and_partial_receipts(self):
        messages = [dict(role="user", content="测试")]
        count = measure(dict(data={"usage": dict(input_tokens=31, output_tokens=9,
                        input_tokens_details={"cached_tokens": 25},
                        output_tokens_details={"reasoning_tokens": 2})}), messages, "")
        self.assertEqual(count, dict(input=31, output=9, total=40, cached=25, reasoning=2, source="reported"))
        for key, n in (("completion_tokens", 9), ("prompt_tokens", 31)):
            count = measure({"usage": {"total_tokens": 40, key: n}}, messages, "")
            self.assertEqual((count["input"], count["output"]), (31, 9))
        count = measure({"usage": {"total_tokens": 40}}, messages, "reply")
        self.assertEqual((count["total"], count["source"], count["output"]), (40, "reported", None))
        self.assertEqual(measure({"usage": {"prompt_tokens": 0, "completion_tokens": 0}},
                                 messages, "reply")["total"], 0)

    def test_unknown_is_not_free_or_estimated(self):
        self.assertEqual(measure(None, [], "", received=False)["source"], "unknown")
        self.assertIsNone(measure(None, [], "", received=False)["total"])
        msgs = [{"content": "三场团战 12540"}]
        bad = dict(usage=dict(prompt_tokens=-1, completion_tokens=True, total_tokens=1 << 64))
        counts = measure(bad, msgs, "测试")
        self.assertEqual(counts["source"], "estimated")
        self.assertEqual(counts["input"], input_estimate(msgs))
        self.assertEqual(counts["total"], counts["input"] + 2)

    def test_coaching_optional_fields_are_grounded(self):
        data, pos = fixture()
        job = web_job(data, pos)
        reply = answer(job)
        item = reply["findings"][0]
        self.assertFalse(web_report(job, reply)["findings"][0]["has_title"])
        item["title"] = "利用队友的先手"
        self.assertTrue(web_report(job, reply)["findings"][0]["has_title"])
        self.assertEqual(web_report(job, reply)["findings"][0]["title"], item["title"])
        item["title"] = "太长" * 40
        with self.assertRaises(ValueError):
            web_report(job, reply)
        job = personal_job(data, pos, 2)
        reply = advice(job)
        reply["summary"].update(priority="T101", compare="T109")
        self.assertNotIn("compare_tick", personal_report(job, reply)["summary"])
        reply["findings"].append(dict(deepcopy(reply["findings"][0]), anchor="T103", category="站位"))
        reply["summary"]["compare"] = "T103"
        summary = personal_report(job, reply)["summary"]
        self.assertEqual((summary["priority_tick"], summary["compare_tick"]), (101, 103))


class ReplayAITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.secret = "temporary-unit-test-value"
        self.data, self.raw = fixture()
        self.job = web_job(self.data, self.raw)
        self.calls = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.response = self.reply(answer(self.job))

        async def transport(request):
            self.calls.append(request)
            self.started.set()
            await asyncio.wait_for(self.release.wait(), timeout=4)
            return self.response

        self.ai = ReplayAI(root / "settings", transport=httpx.MockTransport(transport))
        self.reviews = review.ReplayReviews(self.ai, root)
        self.code = "A1B2C3"
        folder = root / self.code
        folder.mkdir()
        enc = review.library._encode
        (folder / "record.json").write_bytes(enc(dict(code=self.code, tactical=True)))
        (folder / "tactical.gz").write_bytes(gzip.compress(enc(self.data)))
        (folder / "positions.gz").write_bytes(gzip.compress(self.raw))
        self.config = dict(action="save", endpoint="https://unit.invalid/v1", model="review-model",
                           key=self.secret, revision="")
        self.body = dict(action="analyse", code=self.code, scope="global")

    @staticmethod
    def reply(obj, *, counts=True):
        payload = {"choices": [dict(message=dict(content=json.dumps(obj, ensure_ascii=False)))]}
        if counts:
            payload.update(usage=dict(prompt_tokens=110, completion_tokens=19, total_tokens=129,
                                      prompt_tokens_details=dict(cached_tokens=70),
                                      completion_tokens_details=dict(reasoning_tokens=7)))
        return httpx.Response(200, json=payload)

    async def configure(self):
        result = await self.ai.dispatch(self.config)
        self.body["revision"] = result["settings"]["revision"]
        return result

    async def test_no_key_in_status_record_or_plaintext_on_windows(self):
        status = await self.ai.dispatch({"action": "status"})
        self.assertFalse(status["settings"]["ready"])
        with self.assertRaises(review.ReviewError):
            await self.reviews.dispatch(self.body)
        result = await self.configure()
        self.assertNotIn(self.secret, str(result))
        self.assertNotIn(self.secret, repr(self.ai.current()))
        self.assertEqual(self.ai.current().key, self.secret)
        path = self.ai.settings.path
        if os.name == "nt":
            self.assertNotIn(self.secret.encode(), path.read_bytes())
        else:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertTrue(result["settings"]["hasKey"])
        self.assertFalse(self.calls)
        self.assertFalse(self.ai.log.path.exists())

    async def test_credentials_are_bound_to_endpoint_and_revision(self):
        await self.configure()
        revision = self.body["revision"]
        changed = dict(self.config, revision=revision, key="", model="other")
        with self.assertRaises(AIError):
            await self.ai.dispatch(dict(changed, endpoint="https://other.invalid/v1"))
        with self.assertRaises(AIError):
            await self.ai.dispatch(dict(changed, endpoint="http://127.0.0.1:9999/v1"))
        result = await self.ai.dispatch(changed)
        self.assertEqual(self.ai.current().key, self.secret)
        self.assertNotEqual(result["settings"]["revision"], revision)
        for fn, body in [(self.ai.dispatch, changed), (self.reviews.dispatch, self.body)]:
            with self.assertRaises(AIError) as ex:
                await fn(body)
            self.assertEqual(ex.exception.status, 409)
        self.assertFalse(self.calls)
        await self.ai.dispatch(dict(action="clear", revision=self.ai.current().revision, code=self.code))
        self.assertFalse(self.ai.settings.path.exists())
        await self.ai.dispatch(dict(self.config, endpoint="http://localhost:9999/chat/completions", key=""))
        profile = self.ai.current()
        self.assertFalse(profile.key)
        self.assertEqual(profile.public()["endpoint"], profile.url)

    async def test_invalid_endpoints_and_foreign_requests_rejected(self):
        for url in ["http://remote.invalid", "https://user@unit.invalid", "https://unit.invalid?key=1",
                    "file:///tmp/abc", "https://unit.invalid#abc", "https://unit.invalid:99999"]:
            with self.assertRaises((AIError, ValueError)):
                await self.ai.dispatch(dict(self.config, endpoint=url))
        headers = Message()
        headers["Host"] = "localhost:18080"
        headers["Origin"] = "http://localhost:18080"
        handler = SimpleNamespace(headers=headers, _send_json=Mock(), client_address=("127.0.0.1", 1),
                                  server=SimpleNamespace(server_address=("127.0.0.1", 18080)))
        run = Mock()
        self.ai.handle_request(handler, run)
        self.assertEqual(handler._send_json.call_args.args[0], 403)
        headers["X-Overstats-View"] = "replay-ai"
        headers.replace_header("Origin", "https://unrelated.invalid")
        self.ai.handle_request(handler, run)
        self.assertEqual(handler._send_json.call_args.args[0], 403)
        run.assert_not_called()

    async def test_same_replay_is_billed_once(self):
        await self.configure()
        state = await self.reviews.dispatch(dict(self.body, action="status"))
        self.assertFalse(self.calls)
        self.assertEqual(state["estimate"], input_estimate(web_messages(self.job)))
        self.release.clear()
        first = asyncio.create_task(self.reviews.dispatch(self.body))
        await asyncio.wait_for(self.started.wait(), timeout=3)
        other = asyncio.create_task(self.reviews.dispatch(self.body))
        try:
            state = await self.reviews.dispatch(dict(self.body, action="status"))
            self.assertTrue(state["pending"])
        finally:
            self.release.set()
        result, paired = await asyncio.gather(first, other)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(paired["shared"] or paired["cached"])
        self.assertEqual(result["report"], paired["report"])
        self.assertEqual(self.calls[0].headers["Authorization"], "Bearer " + self.secret)
        self.assertEqual(str(self.calls[0].url), "https://unit.invalid/v1/chat/completions")
        self.assertNotIn("私有名", self.calls[0].content.decode())
        self.assertEqual(result["totals"]["match"]["total"], 129)
        self.assertEqual(result["report"]["usage"]["cached"], 70)
        self.assertTrue((await self.reviews.dispatch(self.body))["cached"])
        self.assertEqual(self.ai.summary(self.code)["all"]["calls"], 1)
        self.response = self.reply(answer(self.job), counts=False)
        refresh = await self.reviews.dispatch(dict(self.body, refresh=True))
        self.assertEqual(refresh["report"]["usage"]["source"], "estimated")
        all_usage = refresh["totals"]["all"]
        self.assertEqual(all_usage["total"], 129 + refresh["report"]["usage"]["total"])
        self.assertEqual((all_usage["estimates"], all_usage["calls"], all_usage["reported"]), (1, 2, 129))
        self.assertNotIn(self.secret.encode(), self.ai.log.path.read_bytes())
        self.assertNotIn(self.code.encode(), self.ai.log.path.read_bytes())

    async def test_invalid_billable_response_and_unknown_failure(self):
        await self.configure()
        self.response = self.reply({"not": "a valid report"})
        with self.assertRaises(AIError) as ex:
            await self.reviews.dispatch(self.body)
        self.assertEqual(ex.exception.usage["outcome"], "invalid")
        self.assertEqual(ex.exception.usage["total"], 129)
        for response in [httpx.Response(401), httpx.Response(302, headers={"Location": "https://other.invalid"})]:
            self.response = response
            with self.assertRaises(AIError) as ex:
                await self.reviews.dispatch(self.body)
            self.assertEqual(ex.exception.usage["source"], "unknown")
        self.assertEqual(len(self.calls), 3)
        data = self.ai.summary(self.code, full=True)
        self.assertEqual((data["today"]["calls"], data["match"]["unknown"], data["all"]["total"]), (3, 2, 129))

    async def test_only_test_requests_are_excluded_from_match(self):
        result = await self.configure()
        self.response = self.reply("OK")
        call = await self.ai.dispatch(dict(action="test", code=self.code, revision=result["settings"]["revision"]))
        self.assertEqual(call["totals"]["all"]["total"], 129)
        self.assertEqual(call["totals"]["match"]["total"], 0)
        sent = json.loads(self.calls[0].content)
        self.assertEqual(len(sent["messages"]), 1)
        self.assertNotIn(self.code, str(sent))
        await self.ai.dispatch(dict(action="clear", revision=self.ai.current().revision))
        self.assertEqual(self.ai.summary(full=True)["recent"][0]["scope"], "test")
        self.assertFalse(self.ai.current().model)


if __name__ == "__main__":
    unittest.main()
