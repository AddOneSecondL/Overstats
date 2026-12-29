"""Run offline with python -m unittest src.modules.ow_guess.f1_checks."""
from itertools import combinations
import unittest
from unittest.mock import Mock, patch

from . import packs
from .catalog import f1_question_pools
from .service import OWGuessModule, OWGuessQuery
from ..career_personality.mechanics import load_f1
from ..career_personality.tags import load_catalog
from ...constants import iter_hero_alias_pairs


HERO = "f1_keyword_hero"
SKILL = "f1_keyword_skill"


class F1Questions(unittest.IsolatedAsyncioTestCase):
    def test_all_keywords_and_triples_match_same_row(self):
        table = load_f1()
        rows = [
            (hero, row["name"], {table["keywords"][key] for key in row["keys"]})
            for hero, meta in load_catalog()["heroes"].items()
            for row in table["heroes"][meta["config_guid"]]
        ]
        for mode, size in ((HERO, 1), (SKILL, 3)):
            pool = f1_question_pools()[mode]
            keys = {key for _, _, tags in rows for key in combinations(sorted(tags), size)}
            self.assertTrue(keys)
            self.assertEqual(len(pool), len(keys))
            self.assertEqual({key for key, _ in pool}, keys)
            for key, names in pool:
                required = set(key)
                expected = {hero if mode == HERO else skill for hero, skill, tags in rows if required <= tags}
                self.assertEqual(list(names), sorted(expected), key)

    async def question(self, label, mode, *tags):
        rng = Mock()

        def choose(pool):
            if isinstance(pool[0], str):
                self.assertIn(mode, pool)
                return mode
            return next(row for row in pool if set(row[0]) == set(tags))

        rng.choice.side_effect = choose
        with patch.object(packs, "questions", return_value=[]):
            result = await OWGuessModule(random_source=rng).query_guess_replies(OWGuessQuery(label))
        payload = result.to_dict()
        self.assertEqual(payload["question_type"], mode)
        self.assertEqual(payload["question"]["media_kind"], "text")
        self.assertCountEqual(payload["question"]["keywords"], tags)
        self.assertEqual(payload["duration_seconds"], 45)
        self.assertEqual(len(payload["stages"]), 1)
        self.assertEqual(payload["replies"], payload["stages"][0]["replies"])
        prompt = payload["replies"][0]["data"]
        self.assertIn("任意", prompt)
        for tag in tags:
            self.assertIn(f"「{tag}」", prompt)
        answer = payload["answer"]
        self.assertEqual(answer["names"], [item["name"] for item in answer["items"]])
        self.assertEqual(set(answer["aliases"]), {a for item in answer["items"] for a in item["aliases"]})
        self.assertEqual(len(answer["aliases"]), len(set(answer["aliases"])))
        for name in answer["names"]:
            self.assertIn(name, answer["aliases"])
            self.assertIn(name, payload["reveal_replies"][0]["data"])
        return answer

    async def test_hero_aliases_for_every_match(self):
        answer = await self.question("词条猜英雄", HERO, "增幅输出")
        self.assertTrue({"天使", "安娜", "朱诺"} <= set(answer["names"]))
        for item in answer["items"]:
            aliases = {a for a, name in iter_hero_alias_pairs() if name == item["name"]}
            self.assertEqual(set(item["aliases"]), aliases)
        self.assertIn("鸡妈", answer["aliases"])
        self.assertIn("Juno", answer["aliases"])

    async def test_skill_accepts_supersets_and_short_names(self):
        answer = await self.question("F1词条猜技能", SKILL, "相移", "强位移", "无敌")
        self.assertTrue({"闪回", "消散"} <= set(answer["names"]))
        self.assertNotIn("猎空", answer["aliases"])
        answer = await self.question("随机", SKILL, "近身攻击", "贯穿", "强射弹")
        self.assertIn("猛拳（天罚形态）", answer["names"])
        self.assertIn("猛拳", answer["aliases"])

    async def test_random_and_exact_starred_label(self):
        answer = await self.question("随机", HERO, "暴击*")
        self.assertIn("源氏", answer["names"])
        self.assertNotIn("士兵：76", answer["names"])
