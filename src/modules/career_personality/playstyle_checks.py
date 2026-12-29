"""Checks where the hero pool is deliberately held constant."""
from __future__ import annotations

from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch

import httpx

from .averages import DURATION_ID, attach_means
from .checks import CATALOG, report, row
from .combat_checks import MiniProgramFixture, dim, hero, item
from .engine import analyze_career
from .explanation import explain_persona
from .mechanics import STYLES
from .playstyle import apply_playstyle
from .render import _Surface, render_career_personality
from .service import CareerPersonalityModule, CareerPersonalityQuery
from .titles import EVENT_TITLES, KIT_LINES, KIT_REASONS, SKILL_TITLES


def support(values, *, hours=72, name="安娜", specialties=()):
    labels = ("对英雄伤害量", "消灭", "治疗量", "助攻")
    axes = ("伤害", "消灭", "治疗", "助攻")
    return hero(name, hours,
                metrics=[item(k, v) for k, v in zip(labels, values)],
                axes=[dim(k, v, n) for k, v, n in zip(axes, values, (3000, 10, 6000, 12))],
                specialties=specialties)


PRESSURE = (4800, 15, 5200, 10)
SUSTAIN = (2600, 8, 9000, 18)
BALANCE = (4150, 12, 8190, 15)
NEUTRAL = (3000, 10, 6000, 12)


class PlaystyleChecks(unittest.TestCase):
    def test_same_heroes_and_hours_different_actual_play(self):
        def scenario(values, sleep):
            profile = report(support(values, specialties=[item("催眠敌人", sleep)]),
                             support(NEUTRAL, hours=23, name="雾子"), row("天使", 5))
            return profile["persona"]

        results = [scenario(PRESSURE, 3.3), scenario(SUSTAIN, 3.3), scenario(BALANCE, 3.3), scenario(SUSTAIN, 7.2)]
        self.assertEqual([r["title"] for r in results], ["白大褂狙击手", "队友血条管家", "双向处方师", "敌方作息管理员"])
        self.assertEqual([r["playstyle"]["key"] for r in results], ["assault", "sustain", "balance", "skill"])
        for p in results:
            self.assertEqual(p["rule_version"], "career-personality-v3")
            self.assertEqual(p["kind"], "playstyle")
            self.assertEqual(p["pool_match"], results[0]["pool_match"])
            self.assertEqual(p["evidence"], results[0]["evidence"])
            self.assertEqual(p["playstyle"]["hero"], "安娜")
            self.assertEqual(p["playstyle"]["hours"], 72)
            self.assertTrue(1 <= len(p["playstyle"]["evidence"]) <= 2)
        self.assertEqual([r["delta_pct"] for r in results[0]["playstyle"]["evidence"]], [60, 50])
        self.assertEqual(results[-1]["playstyle"]["evidence"][0]["skill"], "麻醉镖")

    def test_same_pool_tank_and_damage_paths(self):
        def result(name, final, solo, seconds=10, contest=5):
            h = hero(name, 60, metrics=[item("消灭", 20), item("最后一击", final),
                                         item("单独消灭", solo), item("目标攻防时间", seconds, item_unit="秒"),
                                         item("目标争夺时间", contest, item_unit="秒")])
            return report(h)["persona"]

        self.assertEqual(result("猎空", 12, 4)["playstyle"]["key"], "solo")
        self.assertEqual(result("猎空", 12, 1)["playstyle"]["key"], "finish")
        self.assertEqual(result("猎空", 5, 1)["kind"], "mechanics")
        self.assertEqual(result("莱因哈特", 5, 1, 75, 35)["title"], "目标点钉子户")
        self.assertEqual(result("莱因哈特", 5, 1, 75, 34)["kind"], "mechanics")
        self.assertEqual(result("莱因哈特", 5, 1, 5, 121)["kind"], "mechanics")
        self.assertEqual(result("猎空", 26, 5)["kind"], "mechanics")
        self.assertEqual(result("猎空", 11, 15)["kind"], "mechanics")

    def test_survival_does_not_substitute_deaths_for_a_radar_axis(self):
        death = item("阵亡", 3.5)
        chart = dim("存活", 3, 2, 2.5)
        for metrics, axes in (([death], []), ([], [chart]), ([death], [dim("存活", 4, 0)])):
            self.assertEqual(report(hero("艾什", metrics=metrics, axes=axes))["persona"]["kind"], "mechanics")
        p = report(hero("艾什", metrics=[death], axes=[chart]))["persona"]
        self.assertEqual(p["playstyle"]["key"], "survive")
        self.assertEqual(p["playstyle"]["evidence"][0]["unit"], "雷达原值")

    def test_eliminations_alone_cannot_stand_in_for_final_blows(self):
        def result(final):
            metrics = [item("消灭", 23), item("对英雄伤害量", 5400)]
            if final is not None:
                metrics.append(item("最后一击", final))
            h = hero("黑百合", 30, metrics=metrics, axes=[dim("消灭", 23, 20), dim("伤害", 5400, 6000)])
            return report(h)["persona"]

        for final in (None, 0, 2):
            self.assertEqual(result(final)["playstyle"]["key"], "participation")
        self.assertEqual(result(14)["title"], "一枪落款")

    def test_damage_pressure_and_finishing_with_one_identical_pool(self):
        def test_case(damage, elims, final):
            metrics = [item("消灭", elims), item("对英雄伤害量", damage), item("最后一击", final)]
            axes = [dim("消灭", elims, 20), dim("伤害", damage, 6000)]
            return report(hero("黑百合", 54, metrics=metrics, axes=axes), row("艾什", 32), row("半藏", 14))["persona"]

        profiles = [test_case(8400, 27, 9), test_case(8400, 24, 9), test_case(8400, 24, 16)]
        self.assertEqual([p["title"] for p in profiles], ["长街收租人", "敌方奶位考官", "一枪落款"])
        self.assertEqual([p["playstyle"]["key"] for p in profiles], ["assault", "pressure", "finish"])
        self.assertTrue(all(p["pool_match"] == profiles[0]["pool_match"] for p in profiles))
        self.assertEqual(profiles[0]["playstyle"]["wording_kit"], "长街巡警")

    def test_all_f1_kits_have_attack_and_role_specific_lines(self):
        self.assertEqual(set(KIT_LINES["assault"]), {s.title for s in STYLES})
        self.assertEqual(set(KIT_LINES["sustain"]), {s.title for s in STYLES if s.role == "支援"})
        self.assertEqual(set(KIT_LINES["assist"]), {s.title for s in STYLES if s.role != "支援"})
        for name, tag in CATALOG["heroes"].items():
            with self.subTest(hero=name):
                fire = report(support(PRESSURE, name=name))["persona"]
                other = report(support(SUSTAIN, name=name))["persona"]
                self.assertEqual(fire["pool_match"], other["pool_match"])
                self.assertEqual(fire["playstyle"]["key"], "assault")
                expected = "sustain" if tag["role"] == "支援" else "assist"
                self.assertEqual(other["playstyle"]["key"], expected)
                self.assertNotEqual(fire["title"], other["title"])

    def test_votes_use_kit_fit_and_ties_fall_back_to_the_pool(self):
        # Two support heroes with equal hours and mirrored attack/care stats.
        # Ana and Zenyatta match all four axes, Kiriko only some of them.
        attack = (4500, 15, 3000, 6)
        care = (1500, 5, 9000, 18)

        def pair(peer):
            return report(support(attack, hours=30), support(care, name=peer, hours=30))["persona"]

        tied = pair("禅雅塔")
        self.assertEqual(tied["playstyle"]["status"], "tied")
        self.assertEqual(tied["title"], tied["pool_match"]["title"])
        winner = pair("雾子")
        self.assertEqual(winner["kind"], "playstyle")
        self.assertEqual(winner["playstyle"]["votes"][0]["kit_fit"], 100)
        self.assertEqual(winner["playstyle"]["hero"], "安娜")

    def test_skill_fraction_threshold_and_category(self):
        def result(name, label, kills):
            return report(hero(name, 20, metrics=[item("消灭", 20)], specialties=[item(label, kills)]))["persona"]
        self.assertEqual(result("安娜", "生物手雷消灭", 12)["title"], "紫瓶调酒师")
        self.assertEqual(result("安娜", "生物手雷消灭", 11.99)["kind"], "mechanics")
        self.assertEqual(result("死神", "死亡绽放消灭", 7)["title"], "大招承包商")
        self.assertEqual(result("雾子", "锥消灭", 19.95)["kind"], "mechanics")
        self.assertEqual(result("安娜", "生物手雷消灭", 21)["kind"], "mechanics")
        self.assertEqual(result("安娜", "无来源技能消灭", 15)["kind"], "mechanics")

    def test_all_named_specialties_have_a_real_f1_binding(self):
        for (name, key), (minimum, title, _) in {**EVENT_TITLES, **SKILL_TITLES}.items():
            with self.subTest(name=name, stat=key):
                event = (name, key) in EVENT_TITLES
                value = minimum if event else 10
                d = report(hero(name, 15, metrics=[item("消灭", 10), item("助攻", 10)],
                                specialties=[item(key, value)]))
                self.assertEqual(d["persona"]["title"], title)
                self.assertTrue(d["persona"]["playstyle"]["evidence"][0]["skill_id"])

    def test_unreliable_or_unmatched_rows_cannot_decide_the_card(self):
        for specialties in ([item("催眠敌人", 12, 2)], [item("麻醉敌人", 220, 1)],
                            [item("催眠敌人", 7, item_unit="每场")],
                            [item("催眠敌人", 8), item("麻醉敌人", 2)],
                            [item("麻醉敌人", 0), item("麻醉敌人", 999, 1)],
                            [item("单场最多麻醉敌人", 10, 2)], [item("麻醉敌人", "95%")]):
            self.assertEqual(report(hero("安娜", specialties=specialties))["persona"]["kind"], "mechanics")
        wrong = hero("安娜", metrics=[item("消灭", 21), item("对英雄伤害量", 5000)],
                     axes=[dim("消灭", 10, 9), dim("伤害", 5000, 3000)])
        self.assertEqual(report(wrong)["persona"]["kind"], "mechanics")
        wrong["hero_role_type"] = "Damage"
        wrong["hero_specific_summary"] = [item("催眠敌人", 15)]
        self.assertEqual(report(wrong)["persona"]["status"], "incomplete_tags")

    def test_no_win_rate_or_account_identity_shortcut(self):
        base = support(NEUTRAL)
        other = deepcopy(base)
        other["simple_summary"] += [item("胜率", "99%", 1), item("KDA", 44, 1)]
        p = analyze_career([other], {"display_name": "different"}, "quick")["persona"]
        self.assertEqual(report(base)["persona"], p)
        self.assertEqual(p["playstyle"]["status"], "no_clear_pattern")
        tiny = hero("回声", 30, metrics=[item("消灭", 17), item("助攻", .2)],
                    axes=[dim("消灭", 17, 17), dim("助攻", .2, .01)])
        self.assertEqual(report(tiny)["persona"]["kind"], "mechanics")

    def test_a_short_or_marginal_pick_cannot_take_over(self):
        special = [item("麻醉敌人", 20)]
        self.assertEqual(report(hero("安娜", 9, specialties=special))["persona"]["status"], "low_sample")
        for hours, rest in ((4, 6), (5, 80), (12, 56)):
            p = report(hero("安娜", hours, specialties=special), row("天使", rest))["persona"]
            self.assertEqual(p["kind"], "mechanics")
        p = report(hero("安娜", 5, specialties=special), row("天使", 20))["persona"]
        self.assertEqual(p["title"], "敌方作息管理员")
        self.assertEqual(p["playstyle"]["share_pct"], 20)

    def test_votes_and_alternate_are_recomputed(self):
        ana = support(PRESSURE, hours=52)
        kiriko = support(SUSTAIN, name="雾子", hours=25)
        mercy = support(SUSTAIN, name="天使", hours=23)
        d = report(ana, kiriko, mercy)
        p = d["persona"]
        self.assertEqual(p["title"], "白大褂狙击手")
        self.assertEqual(p["alternate"]["title"], report(kiriko, mercy)["persona"]["title"])
        self.assertEqual(p["alternate"]["playstyle"]["key"], "sustain")
        self.assertEqual(p["alternate"]["playstyle"]["hours"], 48)
        self.assertNotEqual(p["title"], p["alternate"]["title"])
        self.assertEqual(p, report(mercy, ana, kiriko)["persona"])
        pinned = analyze_career([ana, kiriko, mercy], {}, "quick", focus="天使")
        self.assertEqual(pinned["persona"], p)
        self.assertEqual(pinned["combat"]["focus"], "天使")
        before = deepcopy(p)
        apply_playstyle(d)
        self.assertEqual(p, before)
        self.assertEqual(len(p["playstyle"]["votes"]), 1)

    def test_role_fallback_never_becomes_a_hero_measurement(self):
        charts = [{"role_name": "支援", "games_played": 110,
                   "hexagon_chart": {"dimensions": [dim("治疗", 9500, 6500), dim("助攻", 18, 12)]}}]
        picks = [row("安娜", 50), row("天使", 10)]
        d = analyze_career(picks, {}, "competitive", role_charts=charts)
        p = d["persona"]
        self.assertEqual(p["playstyle"]["scope"], "role")
        self.assertEqual(p["title"], "团灭拒签员")
        self.assertTrue(all(r["basis"] == "role_median" for r in p["playstyle"]["evidence"]))
        self.assertEqual(p["alternate"]["title"], report(row("天使", 10))["persona"]["title"])
        self.assertEqual(d["statistics"], [])
        picks.append(row("猎空", 80))
        self.assertEqual(analyze_career(picks, {}, "competitive", role_charts=charts)["persona"]["kind"], "mechanics")


class ExplanationChecks(unittest.TestCase):
    def rendered(self, data, view="card"):
        labels = []
        original = _Surface.text

        def record(surface, x, y, text, *args, **kwargs):
            labels.append(str(text))
            return original(surface, x, y, text, *args, **kwargs)

        with patch.object(_Surface, "text", record):
            size = render_career_personality(data, view=view).size
        return size, labels

    def test_detail_keeps_reference_labels_without_explanatory_footers(self):
        d = report(support(BALANCE, specialties=[item("催眠敌人", 4)]))
        hero_data = d["heroes"][0]
        hero_data["benchmark_split"] = {"axis": "治疗", "vs_other_role_pct": -11.8}
        hero_data["specialties"][0]["sample_mean"] = {"delta_pct": 25, "value": 3.2, "sample_count": 18}
        _, labels = self.rendered(d, view="detail")
        self.assertIn("同英雄中位数", labels)
        self.assertIn("同英雄 · 本地混合样本", labels)
        self.assertIn("3.2（18）", labels)
        for note in ("时长加权均值", "括号内为记录数", "以下仅列", "英雄详情"):
            self.assertNotIn(note, "".join(labels))
        self.assertEqual(hero_data["benchmark_split"]["vs_other_role_pct"], -11.8)

    def test_card_uses_the_two_contributors_and_their_own_medians(self):
        # The second contributor is fourth by hours. The two longer tank
        # picks should neither appear on this card nor dilute the support share.
        picks = [support((4170, 14, 8400, 17), hours=114), row("查莉娅", 93), row("渣客女王", 60),
                 support((4380, 14, 8460, 17), name="雾子", hours=51), row("天使", 22),
                 row("艾什", 47), row("半藏", 30)]
        data = report(*picks)
        p = data["persona"]
        story = p["explanation"]
        self.assertEqual(data["total_hours"], 417)
        self.assertEqual(story["examples"], ["安娜", "雾子"])
        self.assertIn("187 小时", story["context"])
        self.assertIn("88%", story["context"])
        self.assertIn("双向", story["reason"])
        self.assertIn("四成", story["reason"])
        size, labels = self.rendered(data)
        self.assertEqual(size, (1120, 774))
        for value in ("安娜", "雾子", "+39%", "+40%", "+46%", "+41%", "较同英雄中位数"):
            self.assertIn(value, labels)
        self.assertIn("能打能奶", "".join(labels))
        for omitted in ("称号由来", story["context"], story["reason"]):
            self.assertNotIn(omitted, "".join(labels))
        self.assertNotIn("查莉娅", "".join(labels))
        self.assertNotIn("渣客女王", "".join(labels))
        self.assertEqual(p, analyze_career(picks[::-1], {}, "quick", focus="艾什")["persona"])

    def test_one_hero_explanation_cannot_expand_to_low_or_missing_evidence(self):
        data = report(support(BALANCE), row("雾子", 22), support(BALANCE, name="天使", hours=4))
        story = data["persona"]["explanation"]
        self.assertEqual(story["examples"], ["安娜"])
        self.assertNotIn("两位", story["reason"])
        self.assertEqual(self.rendered(data)[0], (1120, 672))
        partial = report(support(BALANCE), support((3480, 11, 6960, 14), name="雾子", hours=45))
        self.assertNotIn("四成", partial["persona"]["explanation"]["reason"])
        self.assertIn("至少 16%", partial["persona"]["explanation"]["reason"])

    def test_personal_amounts_and_two_skill_rates_stay_with_their_hero(self):
        ana = support((3924.86, 12, 7813.38, 15), specialties=[
            item("催眠敌人", 5.01), item("生物手雷消灭", 5.19), item("纳米激素助攻", 1.97)])
        kiriko = support(BALANCE, name="雾子", hours=36, specialties=[
            item("负面效果净化", 4.36), item("“狐”助攻", 8.79)])
        d = report(ana, kiriko)
        p = d["persona"]
        self.assertEqual(p["title"], "双向处方师")
        self.assertEqual(p["playstyle"], report(support((3924.86, 12, 7813.38, 15)),
                                                support(BALANCE, name="雾子", hours=36))["persona"]["playstyle"])
        details = p["explanation"]["details"]
        self.assertEqual([(r["key"], r["value"]) for r in details["安娜"]],
                         [("麻醉敌人", 5.01), ("生物手雷消灭", 5.19)])
        self.assertEqual({r["key"] for r in details["雾子"]}, {"负面效果净化", "狐助攻"})
        size, labels = self.rendered(d)
        self.assertEqual(size, (1120, 774))
        for label in ("3,925", "7,813", "+30.8%", "+30.2%", "5.01 次", "5.19 次", "8.79 次", "4.36 次"):
            self.assertIn(label, labels)
        self.assertNotIn("纳米激素助攻", labels)

    def test_extra_rates_skip_peaks_totals_inconsistent_and_conflicting_skills(self):
        d = report(support(BALANCE, specialties=[
            item("麻醉敌人", 0), item("催眠敌人", 2013, 1),
            item("生物手雷消灭", 1), item("生物手雷消灭", 2),
            item("纳米激素助攻", 25), item("开镜命中率", "75%"),
            item("单场最多麻醉敌人", 99, 2)]))
        extra = d["persona"]["explanation"]["details"]["安娜"]
        self.assertEqual([(r["label"], r["value"]) for r in extra], [("消灭", 12), ("助攻", 15)])
        _, labels = self.rendered(d)
        for label in ("催眠敌人", "生物手雷消灭", "纳米激素助攻", "75%", "99 次", "2,013 次"):
            self.assertNotIn(label, labels)

    def test_extra_rows_keep_denominators_and_do_not_reuse_the_title_skill(self):
        d = report(hero("卡西迪", metrics=[item("消灭", 22.6), item("最后一击", 14.75),
                                          item("单独消灭", 1.4)]))
        _, labels = self.rendered(d)
        for label in ("65.3%", "14.75 次", "22.6 次", "1.4 次"):
            self.assertIn(label, labels)
        d = report(hero("回声", metrics=[item("消灭", 20)],
                        specialties=[item("聚焦光线消灭", 11), item("黏性炸弹消灭", 4.71)]))
        self.assertEqual(d["persona"]["playstyle"]["key"], "skill")
        extra = d["persona"]["explanation"]["details"]["回声"]
        self.assertEqual([r["label"] for r in extra], ["消灭", "黏性炸弹消灭"])
        d = report(hero("莱因哈特", metrics=[item("目标攻防时间", "01:34"), item("目标争夺时间", "00:37")]))
        self.assertEqual(d["persona"]["explanation"]["details"]["莱因哈特"], [])
        self.assertNotIn("—", self.rendered(d)[1])

    def test_solo_shows_counts_with_both_fractions_once(self):
        d = report(hero("猎空", 60, metrics=[item("消灭", 21), item("最后一击", 14),
                                            item("单独消灭", 4), item("阵亡", 3.81)]))
        self.assertEqual(d["persona"]["playstyle"]["key"], "solo")
        _, labels = self.rendered(d)
        for label in ("单独消灭", "4 次", "19.1%", "最后一击", "14 次", "66.7%", "21 次", "3.81 次"):
            self.assertEqual(labels.count(label), 1, label)

    def test_tank_timing_and_ability_amounts_keep_their_units(self):
        d = report(hero("西格玛", metrics=[item("目标争夺时间", "00:27"), item("阵亡", 5)],
                        specialties=[item("拦截终极技能次数", 1.1), item("生成过量生命值", 980)]))
        # Overhealth and the decisive intercept count belong to the same ability.
        self.assertEqual([r["unit"] for r in d["persona"]["explanation"]["details"]["西格玛"]],
                         ["秒/10分钟", "次/10分钟"])
        d = report(hero("西格玛", metrics=[item("目标攻防时间", "01:34"), item("目标争夺时间", "00:37")],
                        specialties=[item("生成过量生命值", 1054.34), item("引力乱流消灭", 2.71)]))
        _, labels = self.rendered(d)
        for value in ("94 秒", "37 秒", "1,054 点", "2.71 次"):
            self.assertIn(value, labels)

    def test_more_than_two_supporters_show_only_the_strongest_examples(self):
        d = report(support(SUSTAIN, name="天使", hours=36), support(SUSTAIN, name="雾子", hours=33),
                   support(SUSTAIN, hours=31))
        p = d["persona"]
        self.assertEqual(len(p["playstyle"]["votes"]), 3)
        expected = sorted(p["playstyle"]["votes"], key=lambda v: -v["points"])[:2]
        self.assertEqual(p["explanation"]["examples"], [v["hero"] for v in expected])
        self.assertIn("3 位", p["explanation"]["context"])
        self.assertEqual(self.rendered(d)[0], (1120, 774))

    def test_event_rate_is_compared_with_its_threshold_not_lifetime_total(self):
        d = report(hero("安娜", 72, specialties=[item("催眠敌人", 7.2), item("麻醉敌人", 3110, 1)]))
        p = d["persona"]
        self.assertIn("83 秒", p["explanation"]["reason"])
        self.assertEqual(p["playstyle"]["evidence"][1]["value"], 3110)
        _, labels = self.rendered(d)
        self.assertIn("7.2 次", labels)
        self.assertIn("6 次", labels)
        self.assertIn("每 10 分钟", labels)
        self.assertIn("平均每 83 秒睡到一人", labels)
        self.assertNotIn("生涯累计", labels)

    def test_pool_and_role_fallbacks_never_claim_one_hero_was_measured(self):
        self.assertEqual(set(KIT_REASONS), {s.title for s in STYLES})
        d = report(row("猎空", 45), row("源氏", 22))
        self.assertEqual(d["persona"]["explanation"]["basis"], "pool")
        self.assertIn("仅按英雄池判定", self.rendered(d)[1])
        charts = [{"role_name": "支援", "games_played": 110, "hexagon_chart": {
            "dimensions": [dim("治疗", 9500, 6500), dim("助攻", 18, 12)]}}]
        d = analyze_career([row("安娜", 50), row("天使", 10)], {}, "quick", role_charts=charts)
        self.assertEqual(d["persona"]["explanation"]["basis"], "role")
        self.assertEqual(d["persona"]["explanation"]["examples"], [])
        _, labels = self.rendered(d)
        self.assertIn("较同职责中位数", labels)
        self.assertIn("9,500", labels)
        self.assertIn("18", labels)
        self.assertNotIn("每 10 分钟", "".join(labels))
        self.assertNotIn("安娜", "".join(labels))
        self.assertIsNone(explain_persona(report(row("安娜", 4))))

    def test_old_payload_does_not_invent_a_second_heroes_values(self):
        d = report(support(BALANCE), support(BALANCE, name="雾子", hours=22))
        p = d["persona"]
        p.pop("explanation")
        for v in p["playstyle"]["votes"]:
            v.pop("evidence")
        self.assertEqual(explain_persona(d)["examples"], ["安娜"])
        size, labels = self.rendered(d)
        self.assertEqual(size, (1120, 672))
        self.assertNotIn("雾子", labels)


class PlaystyleSourceChecks(unittest.IsolatedAsyncioTestCase):
    async def test_detail_enrichment_of_a_fourth_voter_cannot_change_the_main_image(self):
        class Reader:
            async def fetch_player(self, client, target, token, mode):
                return {"player": {"bnet_id": "123456789"}, "heroes_raw": [
                    row("雾子", 28), row("天使", 25), row("禅雅塔", 24), support(BALANCE, hours=23)]}

            async def complete_hero(self, client, side, hero, token, mode):
                if hero["hero_name"] == "安娜":
                    hero["hero_specific_summary"] = [item("催眠敌人", 5.01)]

        api = CareerPersonalityModule(reader=Reader())
        with patch("src.modules.career_personality.service.attach_means"):
            base = (await api.query_personality(CareerPersonalityQuery("123456789", "test-ticket"))).data
            pin = (await api.query_personality(CareerPersonalityQuery("123456789", "test-ticket", hero="安娜"))).data
        self.assertEqual(base["persona"]["explanation"]["examples"], ["安娜"])
        self.assertEqual(pin["heroes"][-1]["specialties"][0]["per_ten"], 5.01)
        self.assertEqual(base["persona"], pin["persona"])
        self.assertTrue(render_career_personality(base, view="card") == render_career_personality(pin, view="card"))

    async def test_pinning_a_fourth_hero_cannot_add_a_deciding_vote(self):
        class Reader:
            async def fetch_player(self, client, target, token, mode):
                return {"player": {"bnet_id": "123456789"}, "heroes_raw": [
                    row("雾子", 28), row("天使", 25), row("禅雅塔", 24), row("安娜", 23)]}

            async def complete_hero(self, client, side, hero, token, mode):
                if hero["hero_name"] == "安娜":
                    hero["hero_specific_summary"] = [item("催眠敌人", 8)]

        service = CareerPersonalityModule(reader=Reader())
        with (patch.dict("os.environ", {"OVERSTATS_ENABLE_DATABASE_WRITE": "1"}),
              patch("src.db.match_stats.IDPoolDB.get_hero_stat_means", return_value={}) as means):
            base = (await service.query_personality(CareerPersonalityQuery("123456789", "test-ticket"))).data
            pin = (await service.query_personality(CareerPersonalityQuery("123456789", "test-ticket", hero="ana"))).data
        self.assertEqual(pin["view"], "detail")
        self.assertEqual(pin["combat"]["focus"], "安娜")
        self.assertEqual(pin["heroes"][-1]["specialties"][0]["per_ten"], 8)
        self.assertEqual(pin["persona"]["kind"], "mechanics")
        self.assertEqual(pin["persona"], base["persona"])
        means.assert_called_once()

    async def test_local_mean_needs_both_a_real_skill_fraction_and_enough_samples(self):
        guid = CATALOG["heroes"]["回声"]["hero_id"]
        config = {"heroAttrList": [{"heroGuid": guid, "heroName": "回声", "valueType": "特色数据",
                                     "valueText": "聚焦光线消灭", "valueGuid": "beam"}]}
        db = Mock()

        def profile(rate=8.2):
            return report(hero("回声", 31, metrics=[item("消灭", 20)], specialties=[item("聚焦光线消灭", rate)]))

        async def attach(data, count=10, seconds=240, mean=6):
            db.get_hero_stat_means.return_value = {
                (guid, DURATION_ID): {"count": 20, "median": seconds},
                (guid, "beam"): {"count": count, "avg": mean}}
            await attach_means(data, enabled=True, config=config, db=db)

        d = profile()
        initial = deepcopy(d["persona"])
        self.assertEqual(initial["kind"], "mechanics")
        await attach(d)
        self.assertEqual(d["persona"]["title"], "半血质检员")
        self.assertEqual(d["persona"]["playstyle"]["evidence"][0]["basis"], "local_mean")
        self.assertEqual(d["persona"]["playstyle"]["evidence"][0]["sample_count"], 10)
        await attach_means(d, enabled=False)
        self.assertEqual(d["persona"], initial)
        for options in ({"count": 9}, {"seconds": 45}, {"mean": 0}, {"mean": 8}, {"mean": .2}):
            await attach(d, **options)
            self.assertEqual(d["persona"], initial)
        small = profile(6)
        await attach(small, mean=2)
        self.assertEqual(small["persona"]["kind"], "mechanics")

    async def test_compact_card_is_the_default_and_summary_uses_the_same_title(self):
        service = CareerPersonalityModule(transport=httpx.MockTransport(MiniProgramFixture()))
        query = CareerPersonalityQuery("123456789", "test-ticket", "competitive")
        with patch("src.modules.career_personality.service.attach_means"):
            data = (await service.query_personality(query)).data
            result = await service.query_personality(query, render=True)
        self.assertEqual(data["view"], "card")
        self.assertEqual(result.data["persona"], data["persona"])
        self.assertEqual(data["persona"]["kind"], "playstyle")
        self.assertNotIn("test-ticket", json.dumps(data, allow_nan=False))
        with patch("src.modules.career_personality.detail_render.render_detail") as full:
            self.assertEqual(len(data["persona"]["explanation"]["examples"]), 2)
            self.assertEqual(render_career_personality(data).size, (1120, 774))
            full.assert_not_called()
