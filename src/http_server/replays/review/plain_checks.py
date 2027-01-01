"""Offline checks for the short, player-facing view of validated reviews."""
from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from .personal import personal_job
from .personal_checks import advice
from .plain import reading_guide
from .tactical import fact
from .web import web_job, web_messages, web_report
from .web_checks import answer, fixture


def team_play():
    # Use different teams, slots, ticks and target hero from the saved match.
    rows = [
        fact("EV1", "combat.hit", dict(amount=90, hero="半藏", target_hero="战士"),
             player_id="B03", target_id="A04", tick=9),
        fact("EV2", "ability.action", dict(hero="安娜", label="生物步枪"), player_id="B07", tick=14),
        fact("EV3", "ability.action", dict(hero="安娜", label="生物手雷"), player_id="B07", tick=16),
        fact("EV4", "combat.hit", dict(amount=12, label="生物步枪"), player_id="B07", target_id="A04", tick=17),
        fact("EV5", "combat.hit", dict(amount=21, hero="末日铁拳"), player_id="B06", target_id="A04", tick=25),
        fact("EV6", "combat.hit", dict(amount=20, label="生物手雷", death_ref=0),
             player_id="B07", target_id="A04", tick=25),
        fact("S32", "position.sample", dict(hero="安娜"), tick=32, player_id="B07"),
    ]
    job = SimpleNamespace(scope="local", window=dict(focus_players=["B07", "A04"], focus_tick=32),
                          match=dict(tick_ms=25), evidence={r["id"]: r for r in rows})
    finding = dict(topic="timeline", player_id="B07", tick=25, verdict="事实", title="安娜B07的终结归属",
                   has_title=True, observed="EV6 同帧击杀关联。", impact="两笔伤害覆盖剩余血量。",
                   alternative="等到剩20血再扔。", evidence_ids=["EV4", "EV5", "EV6"])
    return job, finding


class PlainChecks(unittest.TestCase):
    def test_one_decision_without_technical_ids_and_no_mutation(self):
        job, finding = team_play()
        report = dict(findings=[dict(finding, player_id="A04"),
                                dict(finding, topic="position", tick=32, evidence_ids=["S32"]), finding])
        original = deepcopy(report)
        guide = reading_guide(job, report)
        self.assertEqual(report, original)
        self.assertEqual(guide["viewer"], "B07")
        card, = guide["cards"]
        self.assertEqual(card["index"], 2)
        self.assertIn("手雷", card["title"])
        self.assertIn("铁拳", card["observed"])
        self.assertIn("战士", card["observed"])
        self.assertNotRegex("".join(card[k] for k in ("title", "observed", "impact", "alternative")),
                            r"[AB]\d+|EV|同帧|关联|终结归属|等到剩")
        self.assertEqual([s["tick"] for s in card["steps"]], [9, 14, 16, 25])
        for step in card["steps"]:
            self.assertEqual(job.evidence[step["id"]]["tick"], step["tick"])

    def test_no_praise_without_support(self):
        for case in ("no_throw", "late_throw", "other_player", "other_side", "uncertain", "unrelated"):
            with self.subTest(case):
                job, f = team_play()
                if case == "no_throw":
                    del job.evidence["EV3"]
                if case == "late_throw":
                    job.evidence["EV3"]["tick"] = 30
                if case == "other_player":
                    job.evidence["EV3"]["player_id"] = "B03"
                if case == "other_side":
                    job.evidence["EV5"]["player_id"] = "A03"
                    job.evidence["EV1"]["player_id"] = "A03"
                if case == "uncertain":
                    f["verdict"] = "待补证"
                if case == "unrelated":
                    job.evidence["EV3"]["value"]["label"] = "麻醉镖"
                card, = reading_guide(job, dict(findings=[f]))["cards"]
                self.assertNotIn("扔得正好", card["title"])
                if case == "uncertain":
                    self.assertEqual(card["alternative"], "")
                    self.assertNotIn("steps", card)

    def test_player_and_action_before_other_findings(self):
        job, f = team_play()
        job.window["focus_tick"] = 16
        enemy = dict(f, player_id="A04")
        self.assertEqual(reading_guide(job, dict(findings=[enemy]))["cards"], [])
        near = dict(f, tick=16, topic="cooldown", evidence_ids=["EV3"], title="队友都在打谁",
                    observed="安娜B07扔出生物手雷。", impact="大家一起打得更快。", alternative="队友都安全时再帮忙。")
        card, = reading_guide(job, dict(findings=[enemy, f, near]))["cards"]
        self.assertEqual(card["title"], near["title"])
        self.assertEqual(card["observed"], "安娜扔出手雷。")

    def test_prompt_and_original_answer(self):
        data, positions = fixture()
        job = web_job(data, positions, scope="local", tick=103, player=2)
        messages = web_messages(job)
        self.assertIn("只放 1 条", messages[0]["content"])
        user = json.loads(messages[1]["content"])
        self.assertEqual(user["viewer"], "A02")
        self.assertEqual(user["teams"], {"A": {"A02": "半藏"}, "B": {"B05": "安娜"}})
        self.assertEqual(user["viewer_events"], ["EV0", "EV1"])
        self.assertTrue(all("question" not in task and "needs" in task for task in user["tasks"]))
        self.assertNotIn("私有名", str(user))
        self.assertIn("question", job.tasks["timeline"])
        model = answer(job)
        finding = model["findings"][0]
        for key in ("contributors", "missing", "other_explanations"):
            del finding[key]
        finding.update(title="你这一箭打中了安娜", observed="A02 打中了安娜B05。",
                       impact="对面少了一个人。", alternative="下次也先找安娜。")
        result = web_report(job, model)
        self.assertEqual(result["findings"][0]["observed"], finding["observed"])
        self.assertNotRegex(result["guide"]["cards"][0]["observed"], r"[AB]\d")
        finding["tick"] = 1040
        with self.assertRaises(ValueError):
            web_report(job, model)

    def test_match_and_personal_keep_navigation(self):
        data, positions = fixture()
        personal = personal_job(data, positions, 2, "半藏")
        model = advice(personal)
        model["summary"]["priority"] = "T101"
        model["findings"][0]["observed"] = "A02先开大。过了一会儿，A02打中了敌人。"
        self.assertIn("只复盘 focus", web_messages(personal)[0]["content"])
        result = web_report(personal, model)
        self.assertEqual(result["guide"]["viewer"], "A02")
        self.assertEqual(result["summary"]["priority_tick"], 101)
        self.assertIn("你先开大", result["guide"]["cards"][0]["observed"])
        whole = web_job(data, positions)
        self.assertIn("整场", web_messages(whole)[0]["content"])
        report = web_report(whole, answer(whole))
        self.assertIsNone(report["guide"]["viewer"])
        self.assertEqual(report["findings"][report["guide"]["cards"][0]["index"]]["tick"], 103)

