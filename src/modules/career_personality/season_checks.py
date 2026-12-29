"""Offline season scope, F1 grouping and card regression checks."""
from __future__ import annotations

from io import BytesIO
import json
from math import fsum
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from ..errors import ModuleError
from ..query_tool import read_query_tool
from .averages import CORE_IDS
from .checks import CATALOG, row
from .combat_checks import dim, hero, item
from .engine import analyze_career
from .mechanics import STYLES, load_f1
from .detail_render import _common
from .render import _duration
from .season import _hero_rows
from .season_pool import FAMILIES, FAMILY_BY_KIT
from .season_render import _plot_groups
from .service import CareerPersonalityModule, CareerPersonalityQuery


PLAYER = {"display_name": "模拟#1234", "bnet_id": "123456789"}
QUEUE = "presetsHeroUseSummaryList"
SLEEP = "603482350067647506"
ACCURACY = "603482350067647962"


def season(*heroes, **kwargs):
    return analyze_career(list(heroes), PLAYER, "competitive", catalog=CATALOG, season_id=26, **kwargs)


def report(hours):
    return season(*(row(k, v) for k, v in hours.items()))


def raw(name="安娜", seconds=36000, **fields):
    return {"heroGuid": CATALOG["heroes"][name]["hero_id"], "gameTime": seconds, **fields}


class SeasonPoolChecks(unittest.TestCase):
    def test_same_main_different_rest(self):
        dive = report({"安娜": 12, "温斯顿": 10, "猎空": 8, "源氏": 6, "D.Va": 2, "艾什": 2})
        peel = report({"安娜": 12, "西格玛": 10, "雾子": 8, "布丽吉塔": 6, "莱因哈特": 2, "艾什": 2})
        for data, direction, hours, share, cover, title in [
            (dive, "机动切入", 26, 65, "温斯顿", "后排观光团"),
            (peel, "控场保护", 36, 90, "安娜", "团战刹车手"),
        ]:
            with self.subTest(direction=direction):
                pool = data["season_pool"]
                self.assertEqual(data["heroes"][0]["name"], "安娜")
                self.assertEqual(data["total_hours"], 40)
                self.assertEqual(pool["direction"], direction)
                self.assertEqual(pool["groups"][0]["hours"], hours)
                self.assertEqual(pool["groups"][0]["share_pct"], share)
                self.assertEqual(len(pool["groups"][0]["heroes"]), 4)
                self.assertEqual(pool["examples"][0], cover)
                self.assertEqual(data["persona"]["cover_hero"], cover)
                self.assertEqual(data["combat"]["focus"], cover)
                self.assertEqual(data["combat"]["featured"], pool["examples"])
                self.assertEqual(data["persona"]["title"], title)
                self.assertEqual(pool["title_source"], "season_pool")
        self.assertEqual(dive["season_pool"]["examples"], ["温斯顿", "猎空", "安娜"])

    def test_all_kits_each_second_counted_once(self):
        self.assertEqual(set(FAMILY_BY_KIT), {kit.title for kit in STYLES})
        self.assertEqual(sum(map(len, FAMILIES.values())), len(STYLES))
        hours = {n: (361 + i) / 60 for i, n in enumerate(CATALOG["heroes"])}
        data = report(hours)
        pool = data["season_pool"]
        self.assertEqual(pool["direction"], "多面轮换")
        self.assertEqual({g["style"] for g in pool["groups"]}, set(FAMILIES))
        self.assertCountEqual([n for g in pool["groups"] for n in g["heroes"]], list(hours))
        self.assertAlmostEqual(fsum(g["hours"] for g in pool["groups"]), data["total_hours"])
        self.assertEqual(report(dict(reversed(list(hours.items()))))["season_pool"], pool)
        table = load_f1()
        for h in data["heroes"]:
            entry = h["season_style"]
            with self.subTest(name=h["name"]):
                sources = {r["id"]: r for r in table["heroes"][h["style"]["config_guid"]]}
                for source in (entry["weapon"], entry["skill"]):
                    same = sources[source["source_id"]]
                    self.assertEqual(same["name"], source["source"])
                    self.assertIn(source["keyword_id"], same["keys"])
                    self.assertEqual(table["keywords"][source["keyword_id"]], source["tag"])
        self.assertEqual(report({"死神": 10})["season_pool"]["groups"][0]["share_pct"], 100)
        self.assertEqual(report({"安娜": 10})["season_pool"]["direction"], "控场保护")
        self.assertEqual(report({"禅雅塔": 10})["season_pool"]["direction"], "团队增援")

    def test_chart_keeps_members_and_hours_in_tail(self):
        for names in (list(CATALOG["heroes"]), ["温斯顿", "D.Va", "猎空", "源氏", "破坏球"]):
            data = report({n: i + 1 for i, n in enumerate(names)})
            groups = data["season_pool"]["groups"]
            chart = _plot_groups(groups, {h["name"]: h for h in data["heroes"]})
            self.assertEqual(len(chart), 4)
            self.assertEqual(chart[-1]["style"], "其他")
            self.assertCountEqual([n for g in chart for n in g["heroes"]], names)
            self.assertEqual(fsum(g["hours"] for g in chart), data["total_hours"])
            self.assertNotIn("其他", [g["style"] for g in groups])

    def test_duration_does_not_round_up_to_threshold(self):
        self.assertEqual(_duration(35999 / 3600), "9 小时 59 分")
        self.assertEqual(_duration(17999 / 3600), "4 小时 59 分")
        self.assertEqual(_duration(29 / 60), "29 分钟")
        self.assertEqual(_duration(1 / 3600), "不足 1 分钟")

    def test_dual_and_distributed_thresholds(self):
        pool = report({"安娜": 12, "猎空": 10, "黑百合": 7, "温斯顿": 5, "美": 3, "西格玛": 3})["season_pool"]
        self.assertEqual(pool["direction"], "双线轮换")
        self.assertEqual([g["share_pct"] for g in pool["groups"][:2]], [37.5, 37.5])
        self.assertCountEqual(pool["leading_styles"], ["机动切入", "控场保护"])
        for weights, expected in [([40, 30, 30], "机动切入"), ([38, 31, 31], "多面轮换"),
                                  ([32, 28, 18, 12, 10], "双线轮换"), ([32, 28, 19, 11, 10], "多面轮换"),
                                  ([39, 24, 19, 18], "多面轮换"), ([41, 39, 20], "双线轮换")]:
            with self.subTest(weights=weights):
                heroes = dict(zip(("温斯顿", "雾子", "莱因哈特", "天使", "美"), weights))
                self.assertEqual(report(heroes)["season_pool"]["direction"], expected)

    def test_small_or_unknown_pool_keeps_hours_without_forcing_a_title(self):
        low = report({"温斯顿": .5, "猎空": .25})
        self.assertEqual(low["persona"]["status"], "low_sample")
        self.assertEqual(low["season_pool"]["groups"][0]["hours"], .75)
        for other in [row("未知", 2), row("猎空", 2, "tank")]:
            data = season(row("安娜", 18), other)
            self.assertEqual(data["total_hours"], 20)
            self.assertEqual(data["persona"]["status"], "incomplete_tags")
            self.assertIsNone(data["season_pool"]["direction"])
            self.assertEqual(data["season_pool"]["groups"][1]["style"], "未归类")
            self.assertEqual(data["season_pool"]["groups"][0]["share_pct"], 90)
        self.assertEqual(season()["season_pool"]["groups"], [])

    def test_f1_evidence_and_per_ten_can_match_alternate_sources(self):
        data = season(hero("猎空", specialties=[item("低生命值闪回", 4.86)]),
                      hero("西格玛", specialties=[item("拦截终极技能次数", .73)]))
        info = {h["name"]: h["season_style"] for h in data["heroes"]}
        self.assertEqual(info["猎空"]["skill"]["source"], "闪回")
        self.assertEqual(info["猎空"]["skill"]["tag"], "强位移")
        self.assertEqual(info["西格玛"]["skill"]["source"], "动能俘获")
        self.assertEqual(info["西格玛"]["skill"]["tag"], "拦截射弹")
        self.assertEqual(info["西格玛"]["metric"]["value"], .73)

    def test_majority_combat_changes_title_without_changing_pool(self):
        groups = []
        for solo, final, title in [(4, 13, "单人闪送员"), (1, 13, "残血签收员"), (1, 7, "后排观光团")]:
            tracer = hero("猎空", 21, metrics=[item("消灭", 20), item("最后一击", final), item("单独消灭", solo)])
            data = season(tracer, row("源氏", 6), row("雾子", 4))
            pool = data["season_pool"]
            groups.append(pool["groups"])
            self.assertEqual(data["persona"]["title"], title)
            self.assertEqual(pool["direction"], "机动切入")
            self.assertEqual(pool["title_source"], "playstyle" if final == 13 else "season_pool")
            self.assertEqual("evidence" in data["heroes"][0]["season_style"], final == 13)
            if solo == 4:
                self.assertEqual([m["axis"] for m in _common(data, data["heroes"][0])],
                                 ["消灭", "最后一击", "单独消灭"])
        self.assertEqual(groups[0], groups[1])
        self.assertEqual(groups[1], groups[2])

    def test_pair_title_needs_both_heroes_in_the_leading_family(self):
        pair = report({"温斯顿": 12, "D.Va": 11, "猎空": 7, "天使": 4})
        self.assertEqual(pair["season_pool"]["title_source"], "hero_pair")
        self.assertEqual(pair["persona"]["title"], "高台清退办")
        self.assertEqual(pair["season_pool"]["examples"][:2], ["温斯顿", "D.Va"])
        for case in [{"安娜": 12, "源氏": 11, "温斯顿": 7, "猎空": 4},
                     {"温斯顿": 12, "D.Va": 11, "猎空": 10, "天使": 8, "艾什": 5}]:
            data = report(case)
            self.assertEqual(data["persona"]["bonus"]["kind"], "combo")
            self.assertEqual(data["season_pool"]["title_source"], "season_pool")
        measured = season(*(hero(n, 10, metrics=[item("消灭", 20), item("最后一击", 14)])
                            for n in ["源氏", "猎空"]))
        self.assertEqual(measured["season_pool"]["title_source"], "playstyle")

    def test_unlinked_specialty_does_not_create_votes(self):
        data = season(hero("黑百合", 20, specialties=[item("开镜暴击消灭", 8.4)]))
        self.assertEqual(data["heroes"][0]["season_style"]["metric"]["label"], "开镜暴击消灭")
        self.assertEqual(data["season_pool"]["title_source"], "season_pool")

    def test_one_specialty_cannot_speak_for_the_rest(self):
        for hours in (10, 10.01):
            data = season(hero("安娜", hours, specialties=[item("麻醉敌人", 7)]),
                          row("雾子", 6), row("猎空", 4))
            self.assertEqual(data["persona"]["playstyle"]["title"], "敌方作息管理员")
            expected = "敌方作息管理员" if hours > 10 else "团战刹车手"
            self.assertEqual(data["persona"]["title"], expected)
            self.assertEqual(data["season_pool"]["direction"], "控场保护")
            self.assertIsNone(data["persona"]["alternate"])

    def test_ignore_lifetime_charts(self):
        h = hero("安娜", 12, metrics=[item("治疗量", 12000), item("对英雄伤害量", 6800)],
                 axes=[dim("伤害", 6800, 3000), dim("治疗", 12000, 6000), dim("存活", 29, 10)])
        data = season(h, role_charts=[{"role": "支援", "dimensions": [dim("治疗", 100, 20)]}])
        self.assertEqual(data["combat"]["sample"]["status"], "different_scope")
        self.assertEqual(data["combat"]["role_radar"], [])
        self.assertEqual(data["heroes"][0]["radar_axes"], [])
        self.assertTrue(all(r["reference"] is None for r in data["statistics"]))
        self.assertEqual(data["persona"]["kind"], "season_pool")
        self.assertEqual(data["heroes"][0]["season_style"]["metric"]["label"], "治疗")
        self.assertNotIn("生涯时长", data["persona"]["bonus"]["summary"])


class SeasonSourceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = read_query_tool(default={})

    def test_guid_per_ten_not_averages_or_percentages(self):
        record = raw(seconds="36361", matchSum=41, winRate="51.2", kda="2.80",
                     statPerTenMinCount={"statMap": {SLEEP: {"value": "6.2"}, ACCURACY: .52,
                                                     CORE_IDS["消灭"]: 14, CORE_IDS["治疗"]: 8091}},
                     statAveCount={SLEEP: 75, CORE_IDS["伤害"]: 6599})
        heroes = _hero_rows({QUEUE: [record, raw("温斯顿", 60), raw("雾子", 0)],
                             "openHeroUseSummaryList": [raw("猎空", 86400)]},
                            "competitive", CATALOG, self.config)
        data = season(*heroes)
        self.assertEqual(data["hero_count"], 2)
        self.assertAlmostEqual(data["total_hours"] * 3600, 36421)
        self.assertEqual([r["axis"] for r in data["statistics"]], ["消灭", "治疗"])
        ana, winston = data["heroes"]
        self.assertEqual(ana["record"], {"games": 41, "win_rate": 51.2, "kda": 2.8})
        self.assertEqual([r["key"] for r in ana["specialties"]], ["麻醉敌人"])
        self.assertEqual(ana["season_style"]["metric"]["value"], 6.2)
        self.assertEqual(data["persona"]["title"], "敌方作息管理员")
        self.assertAlmostEqual(winston["hours"], 1 / 60)
        self.assertIsNone(winston["season_style"]["metric"])

    def test_legacy_mode_keys_and_list_form(self):
        fields = [{"valueGuid": SLEEP, "value": 3.82}, {"statGuid": "aveCure", "value": 9012}]
        data = {"presetsyList": [raw(statPerTenMinCount=fields)], "presetsHeroList": [raw("猎空")]}
        quick = season(*_hero_rows(data, "quick", CATALOG, self.config))
        self.assertEqual(quick["statistics"][0]["personal"], 9012)
        self.assertEqual(quick["heroes"][0]["season_style"]["metric"]["value"], 3.82)
        self.assertEqual(_hero_rows(data, "competitive", CATALOG, {})[0]["hero_name"], "猎空")
        with self.assertRaises(ModuleError) as error:
            _hero_rows({**data, QUEUE: []}, "quick", CATALOG, self.config)
        self.assertEqual(error.exception.status_code, 404)

    def test_absent_or_ambiguous_data_does_not_inflate_the_pool(self):
        for data in [{}, {QUEUE: [raw(seconds=0)]}, {"openHeroUseSummaryList": [raw()]},
                     {"matchList": [raw()]}, {"v6HeroUseSummaryList": [raw()]}]:
            with self.assertRaises(ModuleError) as error:
                _hero_rows(data, "quick", CATALOG, {})
            self.assertEqual(error.exception.error, "season_pool_empty")
        for invalid in [{}, [None], [raw(), raw()], [{"gameTime": 60}], [raw(seconds=None)],
                        [raw(seconds=-1)], [raw(seconds=True)], [raw(seconds="NaN")], [raw(seconds="inf")]]:
            with self.subTest(value=invalid), self.assertRaises(ModuleError) as error:
                _hero_rows({QUEUE: invalid}, "quick", CATALOG, {})
            self.assertEqual(error.exception.error, "invalid_season_pool")


class SeasonRequestChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.search, self.client, self.reader = AsyncMock(), AsyncMock(), AsyncMock()
        self.search.search.return_value = SimpleNamespace(result=SimpleNamespace(
            bnet_id=PLAYER["bnet_id"], full_id=PLAYER["display_name"], customer_token="mock-customer-only"))
        self.data = {"bnetId": int(PLAYER["bnet_id"]), "season": 26, "gameMode": "sport",
                     QUEUE: [raw(statPerTenMinCount={SLEEP: 7.0, "aveCure": 9000}),
                             raw("温斯顿", 24000), raw("猎空", 22800), raw("雾子", 300)]}
        self.client.query_count_info.return_value = {"code": 0, "success": True, "data": self.data}
        self.module = CareerPersonalityModule(reader=self.reader, season_client=self.client,
                                              search_module=self.search, catalog=CATALOG)
        clock = patch(__package__ + ".season.get_live_dashen_season", return_value=26)
        clock.start()
        self.addCleanup(clock.stop)

    async def fetch(self, render=False, **fields):
        values = {"player": PLAYER["display_name"], "mode": "competitive", "season": "current", **fields}
        return await self.module.query_personality(CareerPersonalityQuery(**values), render=render)

    async def test_no_mini_program_or_lifetime_fallback(self):
        with patch(__package__ + ".service.attach_means") as means:
            result = await self.fetch(xcxtoken="ignored-mini-input")
            means.assert_not_called()
        self.reader.fetch_player.assert_not_awaited()
        self.search.search.assert_awaited_once_with(PLAYER["display_name"], render=False)
        self.client.query_count_info.assert_awaited_once_with("mock-customer-only", "sport", season=None)
        data = result.to_dict()
        self.assertEqual((data["scope"], data["season_id"], data["data_source"]), ("season", 26, "dashen"))
        self.assertEqual(data["source_scope"], {"mode": "competitive", "season_id": 26, "queue": "presets",
                                                 "time_precision": "seconds"})
        self.assertEqual(data["mode_label"], "S26 · 竞技比赛")
        self.assertEqual(data["view"], "card")
        text = json.dumps(data, allow_nan=False)
        self.assertNotIn("mock-customer-only", text)
        self.assertNotIn("ignored-mini-input", text)
        self.data["gameMode"] = "leisure"
        fast = (await self.fetch(mode="quick", player=PLAYER["bnet_id"])).data
        self.assertEqual(fast["mode_label"], "S26 · 快速比赛")
        self.client.query_count_info.assert_awaited_with("mock-customer-only", "leisure", season=None)

    async def test_pinning_other_hero_never_changes_personality(self):
        default = (await self.fetch()).data
        pin = (await self.fetch(hero="kiriko")).data
        self.assertEqual(pin["persona"], default["persona"])
        self.assertEqual(pin["season_pool"], default["season_pool"])
        self.assertEqual(pin["view"], "detail")
        self.assertEqual(pin["combat"]["focus"], "雾子")
        with self.assertRaises(ModuleError) as error:
            await self.fetch(hero="黑百合")
        self.assertEqual(error.exception.status_code, 404)

    async def test_incompatible_requests_never_hit_the_upstream(self):
        for options in [{"season": "26"}, {"season": 26}, {"season": "previous"}, {"player": ""},
                        {"mode": "stadium_quick"}, {"mode": "stadium_competitive"}, {"mode": "open"},
                        {"mode": "quick6v6"}, {"season": "total"}, {"season": None}]:
            with self.subTest(options=options), self.assertRaises(ModuleError) as error:
                await self.fetch(**options)
            self.assertEqual(error.exception.status_code, 400)
        self.search.search.assert_not_awaited()
        self.client.query_count_info.assert_not_awaited()

    async def test_current_mode_empty_never_uses_previous_season(self):
        self.data[QUEUE] = []
        self.data["openHeroUseSummaryList"] = [raw()]
        with self.assertRaises(ModuleError) as error:
            await self.fetch()
        self.assertEqual(error.exception.error, "season_pool_empty")
        self.client.query_count_info.assert_awaited_once()
        self.reader.fetch_player.assert_not_awaited()

    async def test_validate_identity_season_mode_and_response(self):
        for change in [{"seasonId": 25}, {"gameMode": "leisure"}, {"season": "27"},
                       {"bnetId": 123456788}, {"bnetId": ""}]:
            with self.subTest(change=change), patch.dict(self.data, change), self.assertRaises(ModuleError) as err:
                await self.fetch()
            self.assertEqual(err.exception.status_code, 502)
        for payload in [None, {"code": 0, "success": False, "data": self.data}, {"code": 1}, {"code": 0}]:
            self.client.query_count_info.return_value = payload
            with self.assertRaises(ModuleError) as err:
                await self.fetch()
            self.assertEqual(err.exception.error, "season_pool_unavailable")
        self.client.query_count_info.side_effect = httpx.ReadTimeout("unavailable")
        with self.assertRaises(ModuleError) as err:
            await self.fetch()
        self.assertEqual(err.exception.status_code, 502)
        self.client.query_count_info.reset_mock()
        with self.assertRaises(ModuleError) as err:
            await self.fetch(player="123456788")
        self.assertEqual(err.exception.error, "season_target_mismatch")
        self.search.search.return_value.result = None
        with self.assertRaises(ModuleError) as err:
            await self.fetch()
        self.assertEqual(err.exception.status_code, 404)
        self.client.query_count_info.assert_not_awaited()

    async def test_http_facade_and_png(self):
        from ...server import OverstatsCoreService
        service = OverstatsCoreService()
        payload = {"bnetID": PLAYER["bnet_id"], "mode": "competitive", "season": "current"}
        with patch(__package__ + ".career_personality_module", self.module):
            data = await service.handle_career_personality(payload)
            self.assertEqual(data["scope"], "season")
            heights = {}
            for view in ("card", "detail", "full"):
                image = await service.handle_career_personality({**payload, "hero": "安娜", "view": view}, render=True)
                with Image.open(BytesIO(image)) as im:
                    self.assertEqual((im.format, im.width), ("PNG", 1120))
                    heights[view] = im.height
                    im.verify()
            self.assertGreaterEqual(heights["full"], heights["card"] + heights["detail"])


if __name__ == "__main__":
    unittest.main()
