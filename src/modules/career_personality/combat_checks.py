"""Offline validation of the comparison sources, calculations and response scopes."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image

from ...db.match_stats import IDPoolDB
from ..career_compare.service import CareerCompareModule, CareerCompareQuery
from ..errors import ModuleError
from .averages import CORE_IDS, DURATION_ID, attach_means
from .checks import CATALOG, report, row
from .engine import analyze_career
from .render import render_career_personality
from .service import CareerPersonalityModule, CareerPersonalityQuery
from .specialties import _SKILLS, clean_label, objective_times, role_radar
from .mechanics import load_f1


def item(name, value, kind=3, **fields):
    return {"item_name": name, "item_value": value, "item_type": kind, **fields}


def dim(name, value, median, top20=None):
    return {"title": name, "value": value, "median": median, "top20": top20}


def hero(name, hours=10, *, metrics=(), axes=(), specialties=()):
    return {**row(name, hours), "summary": list(metrics),
            "hexagon_chart": {"dimensions": list(axes)}, "hero_specific_summary": list(specialties)}


def stats(data, name="安娜"):
    return {m["axis"]: m for m in data["statistics"] if m["hero"] == name}


def specialty(data, name="安娜"):
    return {r["key"]: r for h in data["heroes"] if h["name"] == name for r in h["specialties"]}


class SpecialtyChecks(unittest.TestCase):
    def test_preserves_separate_units_and_links_exact_sources(self):
        h = hero("安娜", metrics=[item("消灭", 10), item("助攻", 12)], specialties=[
            item("麻醉敌人", "3,438", 1), item("催眠敌人", "5.01"), item("单场最多麻醉敌人", 15, 2),
            item("生物手雷消灭 ", 5.19), item("单场最多生物手雷消灭", 0, 2),
            item("单场最佳不开镜命中率", "100%", 4), item("纳米激素助攻", 2, 1),
            item("新指标", "NaN"), item("场均生物手雷消灭", 13),
        ])
        h["simple_summary"][0]["item_comment"] = "830 场"
        h["simple_summary"] += [item("胜率", "52.31%", 1), item("KDA", "4.90", 1)]
        data = report(h)
        a = specialty(data)
        self.assertEqual(data["heroes"][0]["record"], {"games": 830, "win_rate": 52.31, "kda": 4.9})
        self.assertEqual(data["heroes"][0]["spotlight_key"], "麻醉敌人")
        asleep = a["麻醉敌人"]
        self.assertEqual((asleep["per_ten"], asleep["total"], asleep["peak"]), (5.01, 3438, 15))
        self.assertEqual(asleep["skill"]["name"], "麻醉镖")
        self.assertIn("沉睡", asleep["persona_tags"])
        self.assertEqual(asleep["event"], {"seconds_per_event": 119.76, "line": "发一张午休券"})
        self.assertEqual(a["不开镜命中率"]["skill"]["category"], "Weapon")
        self.assertEqual(a["不开镜命中率"]["peak_pct"], 100)
        self.assertEqual(a["生物手雷消灭"]["relative_to_hero"]["per_100"], 51.9)
        self.assertIn("peak_caution", a["生物手雷消灭"])
        self.assertNotIn("per_ten", a["纳米激素助攻"])
        self.assertNotIn("新指标", a)
        self.assertNotIn("场均生物手雷消灭", a)
        self.assertEqual(clean_label("半藏", "“斩”消灭"), "竜消灭")
        self.assertEqual(clean_label("源氏", "“斩”消灭"), "斩消灭")

    def test_every_explicit_link_has_a_unique_f1_entry(self):
        f1 = load_f1()
        for (name, key), skill in _SKILLS.items():
            rows = f1["heroes"][CATALOG["heroes"][name]["config_guid"]]
            with self.subTest(name=name, key=key):
                self.assertEqual(sum(r["name"] == skill for r in rows), 1)

    def test_conflicts_odd_units_and_zeroes(self):
        h = hero("雾子", metrics=[item("消灭", 3)], specialties=[
            item("负面效果净化", 0), item("单场最多负面效果净化", 32, 2),
            item("狐助攻", 5), item("“狐”助攻", 6), item("“狐”助攻", 5),
            item("锥消灭", 7), item("锥命中率", 80), item("游玩时间", 44, item_unit="每场"),
            item("每10分钟花样", 4, 2), item("假数据", -1), item("计数", 88, 4),
        ])
        a = specialty(report(h), "雾子")
        self.assertIn("rate_caution", a["负面效果净化"])
        self.assertIsNone(a["狐助攻"]["per_ten"])
        self.assertEqual(a["狐助攻"]["conflicts"], ["per_ten"])
        self.assertNotIn("relative_to_hero", a["锥消灭"])
        self.assertEqual(a["锥命中率"]["ratio_pct"], 80)
        self.assertNotIn("per_ten", a["花样"])
        self.assertTrue({"计数", "假数据", "游玩时间"}.isdisjoint(a))
        caution = specialty(report(hero("查莉娅", specialties=[item("平均能量", 1, 1),
                               item("单场最高平均能量", 1, 2)])), "查莉娅")["平均能量"]
        self.assertEqual(caution["reported"], 1)
        self.assertIn("unit_caution", caution)

    def test_time_units_and_duplicates(self):
        h = hero("安娜", metrics=[item("目标争夺时间", "00:07"), item("目标攻防时间", "01:01"),
                               item("火力全开", "00:01:30"), item("单场最多火力全开", "00:02", 3)])
        self.assertEqual(objective_times(h), {"目标争夺时间": 7, "目标攻防时间": 61, "火力全开": 90})
        for bad in ("61", "01:68", "10:01", "-1", "2%", True):
            self.assertEqual(objective_times(hero("安娜", metrics=[item("火力全开", bad)])), {})
        self.assertEqual(objective_times(hero("安娜", metrics=[item("火力全开", 0, item_unit="秒")])), {"火力全开": 0})
        h["summary"].append(item("目标争夺时间", "00:08"))
        self.assertNotIn("目标争夺时间", objective_times(h))


class CombatChecks(unittest.TestCase):
    def test_two_comparisons_can_point_in_opposite_directions(self):
        def player(name, hours, games, rate, damage):
            h = hero(name, hours, metrics=[item("对英雄伤害量", damage)], axes=[dim("伤害", damage, 100)])
            h["simple_summary"].append(item("胜率", rate, 1, item_comment=f"{round(games * rate / 100)}/{games}"))
            return h
        d = report(player("安娜", 30, 306, 52.31, 120), player("雾子", 8, 50, 60, 150),
                   player("天使", 8, 25, 45, 150), player("猎空", 10, 55, 75, 700))
        ana = d["heroes"][0]
        self.assertEqual(ana["record"]["other_role_win_rate"],
                         {"value": 55, "difference_pp": -2.69, "games": 75, "hours": 16, "heroes": 2})
        self.assertEqual(ana["benchmark_split"], {"axis": "伤害", "vs_median_pct": 20, "vs_other_role_pct": -20})
        other = player("天使", 10, 90, 45, 600)
        other["simple_summary"][0]["item_comment"] = "91场"
        self.assertNotIn("games", report(other)["heroes"][0]["record"])

    def test_weighted_controls_omit_self_empty_and_wrong_role(self):
        d = report(
            hero("安娜", 25, metrics=[item("对英雄伤害量", 120), item("消灭", 4), item("治疗量", 0)]),
            hero("雾子", 8, metrics=[item("对英雄伤害量", 100), item("治疗量", 0)]),
            hero("天使", 2, metrics=[item("对英雄伤害量", 0), item("消灭", 12)]),
            hero("卢西奥", 17), hero("猎空", 60, metrics=[item("对英雄伤害量", 600)]),
            hero("禅雅塔", 0, metrics=[item("对英雄伤害量", 5000)]))
        rows = stats(d)
        self.assertEqual(rows["伤害"]["other_role_mean"],
                         {"heroes": 2, "hours": 10, "value": 80, "delta_pct": 50})
        self.assertNotIn("other_role_mean", rows["消灭"])
        self.assertIsNone(rows["治疗"]["other_role_mean"]["delta_pct"])
        self.assertNotIn("other_role_mean", stats(d, "猎空")["伤害"])

    def test_cross_check_medians_and_raw_axis_units(self):
        player = hero("安娜", metrics=[item("消灭", 12), item("助攻", 11), item("治疗量", 444),
                                     item("对英雄伤害量", 150), item("阵亡", "7%")],
                      axes=[dim("消灭", 12.009, 9, 12), dim("助攻", 11, 0, 2),
                            dim("伤害", 200, 75, 150), dim("治疗", 444, 440, 100),
                            dim("存活", 2.8, 1.2, 3), dim("协防", 0, 0, 0)])
        d = report(player)
        r = stats(d)
        self.assertEqual(r["消灭"]["relative_to_reference_pct"], 33.33)
        self.assertTrue(r["消灭"]["reaches_top20"])
        self.assertEqual(r["助攻"]["status"], "zero_reference")
        self.assertIsNone(r["助攻"]["relative_to_reference_pct"])
        self.assertIsNone(r["伤害"]["reference"])
        self.assertIsNone(r["伤害"]["top20"])
        self.assertIsNone(r["治疗"]["top20"])
        self.assertNotIn("阵亡", r)
        self.assertEqual([m["axis"] for m in d["heroes"][0]["radar_axes"]], ["存活"])
        player["summary"].append(item("消灭", 11))
        player["hexagon_chart"]["dimensions"].append(dim("治疗", 444, 333))
        self.assertIsNone(stats(report(player))["消灭"]["personal"])
        self.assertIsNone(stats(report(player))["治疗"]["reference"])

    def test_weighted_hero_basket_and_recompute_each_removal(self):
        def pick(name, hours, value, ref):
            return hero(name, hours, metrics=[item("消灭", value), item("治疗量", 40)],
                        axes=[dim("消灭", value, ref), dim("治疗", 40, 20)])
        d = report(pick("安娜", 20, 15, 10), pick("雾子", 5, 10, 20), pick("猎空", 5, 10, 10),
                   pick("天使", 15, 25, 0))
        r = {v["axis"]: v for v in d["combat"]["rollup"]}
        elims = r["消灭"]
        self.assertEqual((elims["above_median"], elims["below_median"], elims["hero_count"]), (1, 1, 3))
        self.assertEqual((elims["personal_mean"], elims["weighted_median_reference"]), (13.33, 11.67))
        self.assertEqual(elims["delta_pct"], 14.29)  # 400 / 350, not a mean of percentages
        self.assertEqual(elims["impact"]["hero"], "安娜")
        self.assertEqual(elims["impact"]["without_hero_pct"], -33.33)
        self.assertEqual(r["治疗"]["hours"], 40)
        self.assertIsNone(r["治疗"]["impact"])
        tied = report(pick("安娜", 5, 12, 10), pick("雾子", 5, 8, 10))
        self.assertIsNone(tied["combat"]["rollup"][0]["impact"])

    def test_rate_ratios_and_duration_means(self):
        def pick(name, hours, elims, blows, seconds):
            return hero(name, hours, metrics=[item("消灭", elims), item("最后一击", blows),
                                             item("目标争夺时间", seconds, item_unit="秒")])
        d = analyze_career([pick("安娜", 16, 10, 3, 21), pick("雾子", 5, 20, 12, 6),
                            pick("天使", 10, 5, 0, 12), pick("卢西奥", 3, 0, 0, 10)],
                           {}, "quick", focus="安娜")
        t = {r["label"]: r for r in d["combat"]["tempo"]}
        self.assertEqual(t["目标争夺时间"]["other_role_mean"], 10)
        self.assertEqual(t["目标争夺时间"]["difference"], 11)
        self.assertEqual(t["最后一击占消灭"]["other_role_mean"], 40)
        self.assertEqual(t["最后一击占消灭"]["difference"], -10)
        self.assertEqual(t["最后一击占消灭"]["hours"], 15)
        self.assertEqual(len(report(pick("安娜", 5, 2, 3, 10))["combat"]["tempo"]), 1)

    def test_legacy_comparison_evidence_and_separate_kit_result(self):
        def pick(hours, value):
            return hero("安娜", hours, metrics=[item(k, value) for k in ("对英雄伤害量", "消灭", "治疗量", "助攻")],
                        axes=[dim(k, value, 10) for k in ("伤害", "消灭", "治疗", "助攻")])
        d = report(pick(10, 11))
        self.assertEqual(d["combat"]["measured"]["title"], "红蓝血条都管")
        self.assertEqual(len(d["combat"]["measured"]["evidence"]), 4)
        self.assertEqual(d["persona"]["pool_match"], report(pick(10, 8))["persona"]["pool_match"])
        self.assertIsNone(report(pick(10, 10.9999))["combat"]["measured"])
        self.assertIsNone(report(pick(9, 12))["combat"]["measured"])
        self.assertIsNone(report(pick(4, 12), row("天使", 9))["heroes"][1]["measured"])
        tied = report(pick(5, 12), row("天使", 5))
        ana = next(h for h in tied["heroes"] if h["name"] == "安娜")
        self.assertEqual(ana["measured"]["title"], "红蓝血条都管")

    def test_role_radar_preserves_its_own_scope(self):
        a = {"role_id": "Support", "role_name": "支援", "games_played": 90, "win_rate": "54.0%",
             "hexagon_chart": {"dimensions": [dim("伤害", 20, 10, 18), dim("存活", 3.1, 1.8, 2.6),
                                                dim("治疗", 15, 0), dim("协防", 0, 0, 0)]}}
        d = analyze_career([hero("安娜")], {}, "quick", role_charts=[a])
        self.assertEqual(d["statistics"], [])
        self.assertEqual(d["combat"]["rollup"], [])
        roles = d["combat"]["role_radar"]
        self.assertEqual(roles[0]["win_rate"], 54)
        axes = {x["axis"]: x for x in roles[0]["axes"]}
        self.assertEqual(axes["伤害"]["delta_pct"], 100)
        self.assertTrue(axes["存活"]["reaches_top20"])
        self.assertIsNone(axes["治疗"]["delta_pct"])
        self.assertNotIn("协防", axes)
        self.assertEqual(role_radar([a, a], {}), [])
        self.assertEqual(role_radar([{**a, "role_name": "输出"}], {}), [])
        self.assertEqual(role_radar([{**a, "games_played": 0}], {"支援": 80}), [])

    def test_concentration_and_distinct_f1_coverage(self):
        d = report(row("安娜", 8), row("天使", 2))["dimensions"]
        pool, tools = d["concentration"], d["mechanics"]
        self.assertEqual(pool["core_80"], ["安娜"])
        self.assertEqual(pool["effective_heroes"], 1.47)
        groups = {g["label"]: g for g in tools["groups"]}
        self.assertEqual(groups["限制与控制"]["share_pct"], 80)
        self.assertEqual(groups["限制与控制"]["without_lead_pct"], 0)
        self.assertIn("限制与控制", tools["exclusive"])
        self.assertEqual(groups["增幅与强化"]["hours"], 10)
        tied = report(row("D.Va", 8), row("温斯顿", 8))["dimensions"]["mechanics"]
        self.assertIsNone(tied["lead"])
        self.assertTrue(all(g["hours"] <= 16 and g["without_lead_pct"] is None for g in tied["groups"]))


class MeanChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.guid = CATALOG["heroes"]["安娜"]["hero_id"]
        self.db = Mock()
        self.config = {"heroAttrList": [
            {"heroGuid": self.guid, "heroName": "安娜", "valueText": label, "valueType": "特色数据",
             "valueGuid": guid}
            for label, guid in (("麻醉敌人", "sleep"), ("生物手雷消灭", "nade"), ("纳米激素助攻", "boost"),
                                ("重复", "a"), ("重复", "b"), ("命中率", "accuracy"), ("错误零值", "zero"))]}
        self.data = report(hero("安娜", metrics=[item("消灭", 10), item("阵亡", 5)],
                                specialties=[item("催眠敌人", 6), item("生物手雷消灭 ", 4),
                                             item("纳米激素助攻", 2), item("重复", 3),
                                             item("命中率", 80), item("错误零值", 0), item("错误零值", 30, 1)]))

    async def attach(self):
        await attach_means(self.data, db=self.db, config=self.config, enabled=True)

    async def test_one_snapshot_and_suppressed_samples(self):
        self.db.get_hero_stat_means.return_value = {
            (self.guid, stat): {"avg": value, "count": n}
            for stat, value, n in (("sleep", 4, 5), ("nade", 3, 2), ("boost", 6, 1), ("a", 2, 15),
                                   ("b", 5, 12), ("accuracy", 40, 20), ("zero", 15, 20),
                                   (CORE_IDS["消灭"], 0, 50), (CORE_IDS["阵亡"], 8, 4))}
        self.db.get_hero_stat_means.return_value[self.guid, DURATION_ID] = {"count": 50, "median": 180}
        await self.attach()
        d = self.data
        self.db.get_hero_stat_means.assert_called_once_with([self.guid])
        rows = specialty(d)
        self.assertEqual(rows["麻醉敌人"]["sample_mean"]["delta_pct"], 50)
        self.assertEqual(rows["生物手雷消灭"]["sample_mean"]["value"], 3)
        self.assertIsNone(rows["生物手雷消灭"]["sample_mean"]["delta_pct"])
        self.assertIsNone(rows["纳米激素助攻"]["sample_mean"]["value"])
        self.assertEqual(stats(d)["消灭"]["sample_mean"]["status"], "zero_mean")
        self.assertIsNone(stats(d)["阵亡"]["sample_mean"]["delta_pct"])
        for label in ("命中率", "重复", "错误零值"):
            self.assertNotIn("sample_mean", rows[label])
        self.assertEqual(d["combat"]["sample"]["compared"], 1)
        self.assertEqual(d["heroes"][0]["skill_contrast"]["difference"], 2)
        self.assertEqual(d["heroes"][0]["skill_contrast"]["skill"]["name"], "麻醉镖")
        self.assertIsNone(d["combat"]["measured"])
        await attach_means(d, db=self.db, config=self.config, enabled=False)
        self.assertNotIn("sample_mean", rows["麻醉敌人"])
        self.assertIsNone(d["heroes"][0]["skill_contrast"])

    async def test_largest_relative_gap_and_wrong_hero(self):
        self.db.get_hero_stat_means.return_value = {
            (self.guid, DURATION_ID): {"count": 25, "median": 360},
            (self.guid, "sleep"): {"count": 20, "avg": 5},
            (self.guid, "nade"): {"count": 5, "avg": 10},
            (self.guid + "1", "boost"): {"count": 500, "avg": 4}}
        await self.attach()
        contrast = self.data["heroes"][0]["skill_contrast"]
        self.assertEqual((contrast["label"], contrast["delta_pct"], contrast["compared_count"]),
                         ("生物手雷消灭", -60, 2))
        self.assertNotIn("sample_mean", specialty(self.data)["纳米激素助攻"])

    async def test_unfeatured_examples_prefer_sample_size_over_gap(self):
        self.db.get_hero_stat_means.return_value = {
            (self.guid, DURATION_ID): {"count": 40, "median": 420},
            (self.guid, "sleep"): {"count": 12, "avg": 5.9},
            (self.guid, "nade"): {"count": 5, "avg": 1}}
        roster = [row("猎空", 90), row("源氏", 42), row("温斯顿", 21),
                  hero("安娜", 6, specialties=[item("催眠敌人", 6), item("生物手雷消灭", 4)])]
        self.data = report(*roster)
        await self.attach()
        info = self.data["combat"]["sample"]
        self.assertEqual(info["specialty_compared"], 2)
        self.assertEqual([r["label"] for r in info["examples"]], ["催眠敌人"])
        self.assertEqual(self.data["heroes"][-1]["skill_contrast"]["label"], "生物手雷消灭")
        self.data = analyze_career(roster, {}, "quick", focus="猎空")
        await self.attach()
        self.assertEqual(self.data["combat"]["sample"]["examples"], [])

    async def test_short_and_unknown_duration_suppress_volatile_means(self):
        for duration, status in ((4, "short_duration"), (179.99, "short_duration"), (None, "unknown_duration")):
            self.db.get_hero_stat_means.return_value = {
                (self.guid, DURATION_ID): {"count": 6, "median": duration},
                (self.guid, "sleep"): {"count": 6, "avg": 677.8}}
            await self.attach()
            mean = specialty(self.data)["麻醉敌人"]["sample_mean"]
            self.assertEqual(mean["status"], status)
            self.assertIsNone(mean["delta_pct"])
            self.assertIsNone(mean["value"])
            self.assertIsNone(self.data["heroes"][0]["skill_contrast"])
            self.assertEqual(self.data["combat"]["sample"]["status"], "suppressed")

    async def test_db_disabled_empty_bad_samples_or_unavailable(self):
        for mode, enabled, why in (("quick", False, "disabled"), ("stadium_competitive", True, "different_mode")):
            self.data["mode"] = mode
            await attach_means(self.data, db=self.db, config=self.config, enabled=enabled)
            self.assertEqual(self.data["combat"]["sample"]["status"], why)
        self.data["mode"] = "quick"
        self.data["is_demo"] = True
        await self.attach()
        self.data["is_demo"] = False
        await attach_means(report(row("安娜", 10)), db=self.db, config=self.config, enabled=True)
        self.db.get_hero_stat_means.assert_not_called()
        self.db.get_hero_stat_means.return_value = {
            (self.guid, "sleep"): {"count": 3.5, "avg": 2},
            (self.guid, "nade"): {"count": 5, "avg": -1},
            (self.guid, "boost"): {"count": 0, "avg": 3}}
        await self.attach()
        self.assertEqual(self.data["combat"]["sample"]["status"], "missing")
        self.db.get_hero_stat_means.side_effect = sqlite3.OperationalError("unavailable")
        await self.attach()
        self.assertEqual(self.data["combat"]["sample"]["status"], "unavailable")
        self.assertEqual(specialty(self.data)["麻醉敌人"]["per_ten"], 6)

    def test_read_only_snapshot_no_raw_records_or_rank_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.sqlite"
            db = IDPoolDB(path)
            self.assertEqual(db.get_hero_stat_means(["a"]), {})
            self.assertFalse(path.exists())
            conn = sqlite3.connect(path)
            try:
                conn.executescript("""
                    CREATE TABLE comp_data_summary(hero_guid TEXT, statmap_name TEXT,
                        rank_bucket_key INTEGER, sample_count INTEGER, avg_value REAL, median_value REAL);
                    INSERT INTO comp_data_summary VALUES ('a','one',-1,1,3,3), ('a','many',-1,15,4,5),
                        ('a','many',22,6,8,7), ('b','many',-1,20,9,8);
                    CREATE TABLE comp_data(hero_guid TEXT, statmap_name TEXT);
                    INSERT INTO comp_data VALUES ('a', 'not-in-summary');
                """)
                conn.commit()
            finally:
                conn.close()
            original = path.read_bytes()
            self.assertEqual(db.get_hero_stat_means(["a", "a", ""]), {
                ("a", "one"): {"count": 1, "avg": None, "median": None},
                ("a", "many"): {"count": 15, "avg": 4, "median": 5}})
            self.assertEqual(original, path.read_bytes())


class MiniProgramFixture:
    """No real network, player identity, credentials or persistent data."""
    def __init__(self, fault=""):
        self.requests = []
        self.fault = fault

    def __call__(self, request):
        path, query = request.url.path.split("/combatlog")[-1], request.url.params
        self.requests.append((path, query.get("hero_id")))
        basic = {"account_id": query.get("account_id"), "battle_name": "模拟样本"}
        if path != "/profile":
            assert query["season_id"] == "total" and query["type"] == "2"
        if path == "/season/total/summary":
            data = {"basic_info": basic}
        elif path == "/season/total/heroes/summary":
            selected = [("安娜", "ana", 30), ("雾子", "kiriko", 18), ("天使", "mercy", 12),
                        ("猎空", "tracer", 8), ("西格玛", "sigma", 0)]
            data = {"hero_summaries": [{**row(n, h), "hero_id": k} for n, k, h in selected]}
            if self.fault == "list_account":
                data["basic_info"] = {"account_id": "another"}
            if self.fault == "list_scope":
                data["season_id"] = "22"
        elif path == "/profile":
            data = {"basic_info": basic, "competitive_plays": [
                {"season_id": "24", "hero_summaries": [{"hero_id": "ana", "summary": [item("消灭", 999)]}]}]}
        elif path == "/season/total/hexagon":
            if self.fault == "roles_unavailable":
                return httpx.Response(503)
            if self.fault == "role_auth":
                return httpx.Response(200, json={"code": 20000, "data": {}})
            data = {"role_hexagon_charts": [{"role_name": "支援", "games_played": 60, "win_rate": "52.5%",
                     "hexagon_chart": {"dimensions": [dim("消灭", 8, 7, 10), dim("助攻", 14, 11, 13)]}}]}
            if self.fault == "role_account":
                data["basic_info"] = {"account_id": "another"}
            if self.fault == "role_scope":
                data["type"] = 1
        elif path in ("/season/total/hero/summary", "/season/total/hero/hexagon"):
            if self.fault == "auth":
                return httpx.Response(401)
            if self.fault == "unavailable":
                return httpx.Response(503)
            hero_id = query["hero_id"]
            data = {"hero_basic_info": {"hero_id": hero_id}, "season_id": "total", "type": 2}
            if self.fault == "wrong_hero":
                data["hero_id"] = "other"
            if self.fault == "wrong_account":
                data["basic_info"] = {"account_id": "another"}
            if self.fault == "wrong_season":
                data["season_id"] = "22"
            if self.fault == "wrong_mode":
                data["type"] = 1
            if path.endswith("/summary"):
                data["summary"] = [item("消灭", 12), item("对英雄伤害量", 4500)]
                if hero_id == "ana":
                    data["hero_specific_summary"] = [item("催眠敌人", 4), item("单场最多麻醉敌人", 11, 2)]
                else:
                    data["hero_specific_summary"] = [item("示例", 3)]
            else:
                data["hexagon_chart"] = {"dimensions": [dim("消灭", 12, 8, 10), dim("伤害", 4500, 3000, 4600)]}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"code": 0, "data": data})


class EndpointChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mock = patch("src.modules.career_personality.service.attach_means", new_callable=AsyncMock)
        self.means = mock.start()
        self.addCleanup(mock.stop)

    async def fetch(self, fake, *, focus="", view="full", render=False):
        api = CareerPersonalityModule(transport=httpx.MockTransport(fake))
        query = CareerPersonalityQuery("123456789", "test-ticket", "competitive", hero=focus, view=view)
        return await api.query_personality(query, render=render)

    async def test_featured_only_and_pinned_hero(self):
        fake = MiniProgramFixture()
        all_data = (await self.fetch(fake)).data
        calls = [(path, name) for path, name in fake.requests if name]
        self.assertEqual(len(calls), 6)
        self.assertNotIn("tracer", [name for _, name in calls])
        self.assertEqual(len(all_data["heroes"]), 4)
        self.assertEqual(stats(all_data)["消灭"]["personal"], 12)
        self.assertEqual(len(all_data["combat"]["role_radar"]), 1)
        self.assertTrue(all_data["combat"]["role_radar"][0]["axes"][1]["reaches_top20"])
        self.assertNotIn("test-ticket", json.dumps(all_data, ensure_ascii=False, allow_nan=False))
        fake = MiniProgramFixture()
        pinned = (await self.fetch(fake, focus=" TrACeR ", view="detail")).data
        self.assertEqual(pinned["combat"]["featured"], ["猎空"])
        self.assertEqual(pinned["persona"], all_data["persona"])
        self.assertCountEqual([name for _, name in fake.requests if name],
                              ["ana", "kiriko", "mercy", "tracer"] * 2)
        self.assertEqual(pinned["source_scope"]["season_id"], "total")
        self.assertEqual(pinned["view"], "detail")

    async def test_every_view_uses_the_same_combat_evidence(self):
        sizes = {}
        titles = []
        for view in ("card", "detail", "full"):
            fake = MiniProgramFixture()
            result = await self.fetch(fake, focus="安娜", view=view, render=True)
            with Image.open(BytesIO(result.image.content)) as img:
                self.assertEqual((img.format, img.width), ("PNG", 1120))
                sizes[view] = img.height
                img.verify()
            self.assertEqual(result.data["persona"]["kind"], "playstyle")
            titles.append(result.data["persona"]["title"])
            self.assertCountEqual([name for _, name in fake.requests if name], ["ana", "kiriko", "mercy"] * 2)
        self.assertEqual(len(set(titles)), 1)
        self.assertLessEqual(sizes["card"], 774)
        self.assertGreater(sizes["full"], sizes["detail"])
        self.assertLessEqual(sizes["detail"], 1150)
        self.assertEqual(sizes["full"], render_career_personality(result.data, view="card").height + sizes["detail"])
        self.assertEqual(self.means.await_count, 3)

    async def test_auth_and_target_mismatches_are_fatal(self):
        for fault, status in (("auth", 401), ("role_auth", 401), ("wrong_hero", 502),
                              ("wrong_account", 502), ("role_account", 502), ("list_account", 502),
                              ("list_scope", 502)):
            with self.subTest(fault=fault):
                with self.assertRaises(ModuleError) as err:
                    await self.fetch(MiniProgramFixture(fault), focus="安娜")
                self.assertEqual(err.exception.status_code, status)
                self.assertNotIn("test-ticket", str(err.exception))

    async def test_optional_supplements_fall_back_safely(self):
        for fault in ("unavailable", "wrong_season", "wrong_mode", "roles_unavailable", "role_scope"):
            with self.subTest(fault=fault):
                d = (await self.fetch(MiniProgramFixture(fault), focus="安娜")).data
                self.assertEqual(d["persona"]["status"], "ready")
                if fault.startswith("role"):
                    self.assertEqual(d["combat"]["role_radar"], [])
                    self.assertEqual(stats(d)["消灭"]["personal"], 12)
                else:
                    self.assertEqual(d["statistics"], [])
                    self.assertEqual(specialty(d), {})

    async def test_invalid_view_absent_hero_and_compare_compatibility(self):
        for focus, view, status in (("安娜", "other", 400), ("西格玛", "detail", 404), ("未知", "full", 404)):
            with self.assertRaises(ModuleError) as err:
                await self.fetch(MiniProgramFixture(), focus=focus, view=view)
            self.assertEqual(err.exception.status_code, status)
        fake = MiniProgramFixture()
        compare = CareerCompareModule(transport=httpx.MockTransport(fake))
        result = await compare.query_compare(CareerCompareQuery(
            "123456789", xcxtoken="test-ticket", hero="安娜", mode="competitive"))
        self.assertEqual(result.data["sections"][0]["hero_name"], "安娜")
        self.assertEqual(result.data["comparison"], "top20")
        self.assertFalse(any(path == "/season/total/hexagon" for path, _ in fake.requests))
