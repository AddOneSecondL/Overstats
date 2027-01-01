"""Contract and regression checks. Run with python -m unittest src.http_server.replays.review.checks."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from . import METRICS, TOPICS, check_answer, fact, prepare, read_packet, run_review, validate_packet
from .analysis import LOCAL_REFS
from .__main__ import main


def sample():
    scope = dict(id="C1", kind="clip", round_id="R1", start_tick=101, end_tick=149,
                 focus_tick=120, focus_players=["A02"], facts=[
                     fact("D1", "combat.hit", dict(amount=100, death_ref=0),
                          tick=120, player_id="A02", target_id="B05"),
                     fact("H1", "hp.sample", dict(hp=0), tick=121, player_id="B05"),
                 ])
    return dict(version=1, match=dict(id="M01", map="样本地图", mode="control", coverage="complete",
                start_tick=100, end_tick=210, tick_ms=20, players=["A02", "B05"],
                rounds=[dict(id="R1", start_tick=101, end_tick=199)]), global_facts=[], windows=[scope])


def reply(topic="timeline", refs=("D1", "H1"), verdict="事实", **kwargs):
    finding = dict(topic=topic, evidence_ids=list(refs), verdict=verdict, player_id="A02",
                   tick=120, contributors=[], observed="有命中记录", impact="随后生命归零",
                   missing=[], alternative="", other_explanations=[])
    finding.update(kwargs)
    return dict(match_id="M01", scope_id="C1", findings=[finding])


def star_case():
    packet = sample()
    w = packet["windows"][0]
    w["kind"] = "fight"
    w["facts"].append(fact("T", "fight.swing", dict(before_diff=0, after_diff=1), tick=121))
    packet["global_facts"].append(fact("G", "fight.result", dict(result="A 优势"), window_id="C1"))
    answer = reply("star", ["D1", "T"], "明星球候选", other_explanations=["可能有队友铺垫"],
                   alternative="同目标形成窗口时及时跟进")
    return packet, answer


class ReviewTests(unittest.TestCase):
    def test_requirements_resolve_with_correct_scope(self):
        used = set()
        for scope, tasks in TOPICS.items():
            self.assertEqual(len({t["id"] for t in tasks}), len(tasks))
            for task in tasks:
                for alternatives in task["needs"]:
                    for condition in alternatives:
                        name, _, fields = condition.partition(":")
                        if name in LOCAL_REFS:
                            self.assertEqual(scope, "global")
                            continue
                        spec = METRICS[name]
                        used.add(name)
                        self.assertIn(spec["scope"], (scope, "both"))
                        if fields:
                            self.assertFalse(set(fields.split(",")) - spec["fields"].keys())
        self.assertEqual(used, set(METRICS))

    def test_empty_is_not_zero_and_no_empty_model_call(self):
        doc = sample()
        doc["windows"][0]["facts"] = []
        reports = run_review(doc, lambda _: self.fail("无可答问题不应调用模型"))
        self.assertIn("opening", reports["C1"]["blocked"])
        self.assertEqual(reports["global"]["findings"], [])

    def test_invalid_packet(self):
        for mutate in (lambda d: d["match"].update(name="额外字段"),
                       lambda d: d["match"].update(tick_ms=float("nan")),
                       lambda d: d["match"].update(players=["昵称#111"]),
                       lambda d: d["windows"][0].update(end_tick=200),
                       lambda d: d["windows"][0]["facts"][0].update(tick=100),
                       lambda d: d["windows"][0]["facts"][0].update(player_id="A09"),
                       lambda d: d["windows"][0]["facts"][1].update(id="D1"),
                       lambda d: d["windows"][0]["facts"][0]["value"].update(amount=True),
                       lambda d: d["windows"][0]["facts"][0]["value"].update(extra=1),
                       lambda d: d["global_facts"].append(fact("A", "fight.result", {"result": "平"}, window_id="other"))):
            doc = sample()
            mutate(doc)
            with self.assertRaises(ValueError):
                validate_packet(doc)

    def test_fact_requires_matching_target_and_grade(self):
        for change in ({"player_id": "A02"}, {"quality": "estimated"}, {"quality": "conflict"}):
            doc = sample()
            doc["windows"][0]["facts"][1].update(change)
            self.assertIn("timeline", prepare(doc, "C1").blocked)

    def test_same_person_same_ability(self):
        d = sample()
        rows = d["windows"][0]["facts"]
        rows.extend([fact("A", "ability.action", dict(label="球"), player_id="A02", tick=120),
                     fact("C", "ability.timer", dict(label="球"), player_id="B05", tick=121),
                     fact("U", "ult.mark", dict(label="开大标记"), player_id="A02", tick=120),
                     fact("P", "ult.charge", dict(pct=0), player_id="B05", tick=121)])
        job = prepare(d, "C1")
        self.assertIn("cooldown", job.blocked)
        self.assertIn("ult_trace", job.blocked)
        rows[3].update(player_id="A02", value={"label": "不同技能"})
        self.assertIn("cooldown", prepare(d, "C1").blocked)
        rows[3].update(value={"label": "球"})
        rows[5].update(player_id="A02")
        job = prepare(d, "C1")
        self.assertIn("cooldown", job.tasks)
        self.assertIn("ult_trace", job.tasks)
        self.assertIn("ult_use", job.blocked)
        self.assertIn("ability", job.blocked)

    def test_time_and_scope(self):
        job = prepare(sample(), "C1")
        finding = check_answer(job, json.dumps(reply()))["findings"][0]
        self.assertEqual(finding["seconds"], 0.4)
        self.assertEqual(finding["review_state"], "候选")
        for change in ({"scope_id": "global"}, {"match_id": "M02"}):
            with self.assertRaises(ValueError):
                check_answer(job, {**reply(), **change})

    def test_bad_or_insufficient_citations(self):
        job = prepare(sample(), "C1")
        for bad in (reply(refs=("D1",)), reply(refs=("D1", "invalid")), reply(tick=122),
                    reply(contributors=["B06"]), reply(player_id="A03"), reply(verdict="确认"),
                    reply(topic="opening"), reply(verdict="待补证"), reply(topic="star")):
            with self.assertRaises(ValueError):
                check_answer(job, bad)
        self.assertEqual(check_answer(job, reply(verdict="待补证", missing=["前段血线"]))
                         ["findings"][0]["review_state"], "待补证")

    def test_partial_and_zero_denominator(self):
        doc = sample()
        doc["global_facts"] = [
            fact("W", "fight.record", dict(won=1, lost=0, eligible=1)),
            fact("F", "fight.opening", dict(category="先手", opportunities=0, converted=0))]
        self.assertIn("tempo", prepare(doc).blocked)
        doc["global_facts"][1]["value"]["opportunities"] = 1
        self.assertIn("tempo", prepare(doc).tasks)
        doc["match"]["coverage"] = "partial"
        self.assertIn("tempo", prepare(doc).blocked)
        doc["global_facts"][1]["value"]["converted"] = 2
        with self.assertRaises(ValueError):
            prepare(doc)

    def test_local_before_global_and_no_raw_dump(self):
        doc, answer = star_case()
        calls = []

        def complete(messages):
            request = json.loads(messages[1]["content"])
            calls.append(request["scope_id"])
            if calls == ["C1"]:
                self.assertNotIn("fight.result", request["facts"])
                return answer
            self.assertNotIn("combat.hit", request["facts"])
            self.assertIn("local.star", request["facts"])
            summary = deepcopy(answer)
            summary["scope_id"] = "global"
            summary["findings"][0].update(topic="highlights", evidence_ids=["F_C1_01", "G"])
            return summary

        results = run_review(doc, complete)
        self.assertEqual(calls, ["C1", "global"])
        self.assertEqual(results["global"]["findings"][0]["review_state"], "候选")

    def test_no_unrelated_windows_or_unchecked_promotions(self):
        doc, answer = star_case()
        doc["global_facts"][0].pop("window_id")
        self.assertIn("highlights", prepare(doc, local_answers={"C1": answer}).blocked)
        answer["findings"][0]["player_id"] = "B05"
        with self.assertRaises(ValueError):
            prepare(doc, local_answers={"C1": answer})

    def test_training_requires_own_opportunities(self):
        doc, answer = star_case()
        training = fact("X", "opportunity.summary", dict(action="跟进", opportunities=2, successes=1),
                        player_id="B05")
        doc["global_facts"].append(training)
        self.assertIn("training", prepare(doc, local_answers={"C1": answer}).blocked)
        training["player_id"] = "A02"
        job = prepare(doc, local_answers={"C1": answer})
        raw = reply("training", ["X", "F_C1_01"], "训练建议", tick=None)
        raw["scope_id"] = "global"
        with self.assertRaises(ValueError):
            check_answer(job, raw)
        raw["findings"][0]["training"] = {"trigger": "先手有效", "action": "集火同一目标", "check": "统计跟进次数"}
        self.assertEqual(check_answer(job, raw)["findings"][0]["training"]["trigger"], "先手有效")

    def test_no_blame_when_controlled_or_two_views_of_one_fight(self):
        doc = sample()
        raw = reply("avoidable", ["DE", "VIEW", "COVER", "SKILL", "CLOCK", "ACT"], "可避免失误候选",
                    player_id="B05", alternative="提前退到转角", other_explanations=["可能必须触点"])
        w = doc["windows"][0]
        w["kind"] = "fight"
        w["facts"] = [
            fact("DE", "life.death", {"death_ref": 0}, target_id="B05", tick=120),
            fact("VIEW", "state.view", {"observed_cue": "能看见威胁"}, player_id="B05", tick=109),
            fact("COVER", "space.cover", {"exit_feasible": True}, player_id="B05", tick=109),
            fact("SKILL", "ability.ready", {"ready": False}, player_id="B05", tick=109),
            fact("CLOCK", "objective.clock", {"remaining_s": 30, "overtime": False}, tick=109),
            fact("ACT", "state.control", {"can_act": False}, player_id="B05", tick=109),
        ]
        self.assertIn("avoidable", prepare(doc, "C1").blocked)
        w["facts"][-1]["value"]["can_act"] = True
        self.assertIn("avoidable", prepare(doc, "C1").tasks)
        second = deepcopy(w)
        second["id"] = "C2"
        doc["windows"].append(second)
        doc["global_facts"].append(fact("N", "life.summary", dict(eligible_fights=2), player_id="B05"))
        replies = {"C1": raw, "C2": deepcopy(raw)}
        replies["C2"]["scope_id"] = "C2"
        self.assertIn("risks", prepare(doc, local_answers=replies).blocked)
        for key in ("start_tick", "end_tick", "focus_tick"):
            second[key] += 50
        for event in second["facts"]:
            event["tick"] += 50
        second["facts"][0]["value"]["death_ref"] = 1
        replies["C2"]["findings"][0]["tick"] += 50
        self.assertIn("risks", prepare(doc, local_answers=replies).tasks)
        doc["global_facts"][0]["player_id"] = "A02"
        self.assertIn("risks", prepare(doc, local_answers=replies).blocked)

    def test_previous_answer_needs_revalidation_and_is_not_new_evidence(self):
        doc, raw = star_case()
        raw["findings"][0].update(verdict="待补证", missing=["目标收益"])
        job = prepare(doc, local_answers={"C1": raw})
        self.assertEqual(list(job.evidence), ["G"])
        raw["findings"][0]["evidence_ids"] = ["missing"]
        with self.assertRaises(ValueError):
            prepare(doc, local_answers={"C1": raw})

    def test_cli_extract_and_check(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "replay"
            folder.mkdir()
            data = dict(version=2, start=100, end=110, tick_ms=20,
                        slots=[5, 2], origin=[-2, 1, 2], scale=128, heroes=["", "安娜"],
                        names={"2": ["私有名#123", "A"], "5": ["私有名#456", "B"]},
                        objective=dict(map="测试地图", kind="control", rounds=[[101, 105], [107, 110]]),
                        hp={"5": [[104, 0, None]]}, hud={"charge": {}},
                        events=[[100, "a", 2, None, "动作", None],
                                [103, "d", 2, 5, "命中", 100, None, None, 0],
                                [103, "d", 2, 5, "命中", 100, None, None, 0],
                                [106, "a", 2, None, "动作", None]])
            (folder / "tactical.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
            raw = pack("<hhhBB", 128, 0, 0, 1, 1)*11 + pack("<hhhBB", 0, 128, 0, 1, 0)*11
            (folder / "positions.gz").write_bytes(gzip.compress(raw))
            with self.assertRaises(ValueError):
                read_packet(folder, clip=(105, 107))
            src = str(Path(directory) / "d.json")
            out = str(Path(directory) / "out.json")
            main(["extract", str(folder), "--clip", "101", "105", "--match-id", "M01", "-o", src])
            self.assertNotIn("私有名", Path(src).read_text(encoding="utf8"))
            pkt = json.loads(Path(src).read_text(encoding="utf8"))
            first, second, third = pkt["global_facts"]
            self.assertEqual(first["value"]["outside_rows"], 2)
            self.assertEqual(second["value"]["death_links"], 1)
            self.assertEqual(third["value"]["death_links"], 0)
            self.assertEqual(prepare(pkt, "C01").evidence["S103-B05"]["value"]["x"], -1)
            self.assertEqual(prepare(pkt, "C01").evidence["S103-A02"]["value"]["y"], 2)
            main(["request", src, "--scope", "C01", "-o", out])
            self.assertEqual(len(json.loads(Path(out).read_text(encoding="utf8"))["messages"]), 2)
            answer = reply(refs=["EV1", "H104-B05-0"], tick=103)
            answer.update(scope_id="C01")
            other = Path(directory) / "answer.json"
            other.write_text(json.dumps(answer), encoding="utf8")
            main(["check", src, str(other), "--scope", "C01", "-o", out])
            self.assertEqual(json.loads(Path(out).read_text(encoding="utf8"))["findings"][0]["seconds"], .06)
            (folder / "positions.gz").write_bytes(gzip.compress(raw[:-1]))
            with self.assertRaises(ValueError):
                read_packet(folder, clip=(101, 105))


if __name__ == "__main__":
    unittest.main()
