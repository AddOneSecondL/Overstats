"""Offline regression suite. Run with python -m unittest src.modules.career_personality.checks."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from . import mechanics
from .engine import analyze_career
from .render import render_career_personality
from .service import CareerPersonalityModule, CareerPersonalityQuery
from .tags import catalog_coverage, load_catalog
from .titles import PAIRS, SIGNATURES


CATALOG = load_catalog()


def row(name, hours, role=None):
    tag = CATALOG["heroes"].get(name, {})
    return {"hero_name": name, "hero_id": tag.get("hero_id", ""),
            "hero_role_type": role or tag.get("source_class"),
            "simple_summary": [{"item_name": "游戏时间", "item_value": hours}]}


def report(*rows):
    return analyze_career(list(rows), {"display_name": "测试玩家"}, "quick", catalog=CATALOG)


def profile(**hours):
    return report(*(row(name, value) for name, value in hours.items()))["persona"]


class PersonalityChecks(unittest.TestCase):
    def test_index_and_title_coverage(self):
        config = json.loads((Path(__file__).resolve().parents[3] / "res/query_tool.json").read_text("utf-8-sig"))
        coverage = catalog_coverage(CATALOG, config)
        self.assertEqual(coverage["missing"] + coverage["extra"], [])
        self.assertEqual(set(SIGNATURES), set(CATALOG["heroes"]))
        table = mechanics.load_f1()
        self.assertEqual(set(table["heroes"]), {h["config_guid"] for h in CATALOG["heroes"].values()})
        titles = set()
        for name, hero in CATALOG["heroes"].items():
            with self.subTest(hero=name):
                guid = hero["config_guid"]
                current = config["heroConfig"][guid]
                self.assertEqual(current["Class"], hero["source_class"])
                self.assertEqual(current["Subrole"]["displayName"], hero["subrole"])
                self.assertEqual({r["GUID"] for r in current["Loadouts"] if r["Category"] not in ("Subrole", "HeroStats")},
                                 {r["id"] for r in table["heroes"][guid]})
                p = profile(**{name: 10})
                self.assertEqual(p["status"], "ready")
                self.assertEqual(p["anchors"], [name])
                self.assertEqual(p["score"], 100)
                self.assertEqual(p["bonus"]["title"], SIGNATURES[name][0])
                titles.add(p["title"])
        self.assertEqual(titles, {s.title for s in mechanics.STYLES})

    def test_combo_and_explanation(self):
        p = profile(安娜=84, 雾子=66, 天使=30, 禅雅塔=20)
        self.assertEqual(p["title"], "团战导演")
        self.assertEqual(p["score"], 73.6)
        self.assertEqual([a["hours"] for a in p["evidence"]], [200, 104, 200, 104])
        self.assertEqual([a["points"] for a in p["evidence"]], [20, 10.4, 25, 18.2])
        skill = p["evidence"][3]
        self.assertEqual(skill["matched_tags"], ["沉睡", "增幅输入"])
        self.assertEqual(skill["hits"][0]["matches"][0]["source"], "麻醉镖")
        self.assertEqual(p["bonus"]["title"], "禁疗售后部")
        self.assertEqual(p["alternate"]["total_hours"], 116)
        self.assertEqual(p["alternate"]["title"], profile(雾子=66, 天使=30, 禅雅塔=20)["title"])
        self.assertTrue(all(h["hero"] != "安娜" for a in p["alternate"]["axes"] for h in a["hits"]))

    def test_pair_catalog_and_boundaries(self):
        for pair, (title, _) in PAIRS.items():
            p = profile(**dict.fromkeys(pair, 20))
            self.assertEqual(p["bonus"]["title"], title)
            self.assertIsNone(p["alternate"])
        self.assertIsNone(profile(安娜=40, 雾子=30, 猎空=30)["bonus"])
        self.assertIsNone(profile(安娜=35, 雾子=14, 猎空=13, 天使=13, 卢西奥=13, 禅雅塔=12)["bonus"])
        self.assertIsNone(profile(猎空=10, 源氏=9)["alternate"])
        self.assertEqual(profile(安娜=50, 雾子=30, 猎空=20)["bonus"]["kind"], "signature")

    def test_real_f1_changes_result_for_same_hero_hours(self):
        # Remove a weapon or skill feature in memory. A name-only rule would not notice.
        values = dict(安娜=84, 雾子=66, 天使=30, 禅雅塔=20)
        trio = dict(安娜=45, 雾子=38, 天使=17)
        self.assertEqual(profile(**trio)["title"], "团战导演")
        for source, keyword in (("生物步枪", "延时飞行"), ("麻醉镖", "沉睡")):
            table = deepcopy(mechanics.load_f1())
            rows = table["heroes"][CATALOG["heroes"]["安娜"]["config_guid"]]
            entry = next(r for r in rows if r["name"] == source)
            entry["keys"] = [k for k in entry["keys"] if table["keywords"][k] != keyword]
            with patch.object(mechanics, "load_f1", return_value=table):
                result = profile(**values)
                if source == "生物步枪":
                    # Zenyatta still qualifies. Both top scores lose 25 × 84 / 200.
                    self.assertEqual((result["title"], result["score"]), ("团战导演", 63.1))
                    self.assertEqual(result["runner_up"]["score"], 55.65)
                else:
                    self.assertEqual(result["title"], "团灭撤销键")
                self.assertEqual(profile(**trio)["title"], "团灭撤销键")
                self.assertEqual(result["bonus"]["title"], "禁疗售后部")

    def test_multi_tag_no_double_count_and_category_separation(self):
        p = profile(**{"D.Va": 15, "温斯顿": 15, "破坏球": 10})
        for axis in p["evidence"]:
            self.assertEqual(len(axis["hits"]), 3)
            self.assertEqual(axis["hours"], 40)
        self.assertIn("飞行", p["evidence"][3]["matched_tags"])
        self.assertIn("位移", p["evidence"][3]["matched_tags"])
        for a in p["evidence"][2:]:
            for hit in a["hits"]:
                for match in hit["matches"]:
                    self.assertEqual(match["category"] == "Weapon", a["key"] == "weapon")
                    self.assertEqual(mechanics.load_f1()["keywords"][match["keyword_id"]], match["tag"])
        for kind in ("weapon_tags", "skill_tags"):
            self.assertTrue(all(r["hours"] <= 40 for r in p["f1"][kind]))

    def test_exact_matching_and_provenance(self):
        ana = profile(安娜=30)
        self.assertIn("可净化", {x["tag"] for x in ana["f1"]["skill_tags"]})
        self.assertNotIn("强效净化", {x["tag"] for x in ana["f1"]["skill_tags"]})
        self.assertIn("可部署*", profile(伊拉锐=12)["evidence"][3]["matched_tags"])
        p = profile(死神=20)
        self.assertTrue(p["runner_up"]["tied"])
        self.assertEqual(p["score"], p["runner_up"]["score"])

    def test_no_partial_or_synthetic_title(self):
        for rows, status in (([], "empty"), ([row("安娜", 0)], "empty"), ([row("猎空", 9)], "low_sample"),
                             ([row("猎空", 30), row("未知", 1)], "incomplete_tags"),
                             ([row("猎空", 30), row("猎空", 2)], "incomplete_tags"),
                             ([row("黑影", 20, "Damage")], "incomplete_tags")):
            p = report(*rows)["persona"]
            self.assertEqual(p["status"], status)
            self.assertFalse(p["evidence"])
            self.assertIsNone(p["bonus"])
            self.assertIsNone(p["alternate"])

    def test_cross_role_and_order_stability(self):
        hours = {"猎空": 120, "源氏": 65, "温斯顿": 50, "雾子": 35, "安娜": 10, "艾什": 20}
        a = profile(**hours)
        self.assertEqual(a, profile(**dict(reversed(hours.items()))))
        self.assertEqual(a["title"], "后排常驻嘉宾")
        self.assertEqual(a["score"], 78.33)
        self.assertEqual([part["hours"] for part in a["evidence"]], [205, 185, 250, 270])

    def test_pending_and_missing_portraits(self):
        with patch("src.modules.career_personality.render._portrait_image", return_value=None):
            for rows in ([], [row("安娜", 5)], [row("源氏", 33), row("安娜", 17)]):
                data = report(*rows)
                data["player"]["display_name"] = "很长的名字" * 20
                self.assertEqual(render_career_personality(data).width, 1120)


class ServiceChecks(unittest.IsolatedAsyncioTestCase):
    async def test_mocked_read_and_png(self):
        reader = AsyncMock()
        reader.fetch_player.return_value = {"player": {"display_name": "测试", "secret": "not-in-response"},
                                            "heroes_raw": [row("安娜", 84), row("雾子", 66),
                                                           row("天使", 30), row("禅雅塔", 20)]}
        service = CareerPersonalityModule(reader=reader)
        output = await service.query_personality(CareerPersonalityQuery("测试#12345", "sample-ticket", "competitive"),
                                                 render=True)
        reader.fetch_player.assert_awaited_once()
        dumped = json.dumps(output.to_dict(), ensure_ascii=False, allow_nan=False)
        self.assertNotIn("sample-ticket", dumped)
        self.assertNotIn("not-in-response", dumped)
        self.assertEqual(output.to_dict()["persona"]["score"], 73.6)
        with Image.open(BytesIO(output.image.content)) as img:
            self.assertEqual(img.format, "PNG")
            img.verify()
