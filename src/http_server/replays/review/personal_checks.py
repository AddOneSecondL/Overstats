"""Offline checks for personal coaching, encounter navigation and the shared web endpoint."""
from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
import gzip
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from ... import replay_review as review
from .overview import Track
from .personal import personal_job, personal_report
from .web import web_job, web_messages, web_report
from .web_checks import answer, fixture


def advice(job):
    return dict(match_id=job.match["id"], scope_id="personal",
                summary=dict(headline="留好退路", takeaway="先看队友", exercise="下一轮先看接应再出手"),
                findings=[dict(category="明星球", title="给队友留出机会", anchor="T101",
                               evidence_ids=["T101", "T103"], observed="半藏出手", impact="形成减员",
                               alternative="确认可跟进的目标再出手")])


def team_data():
    # Six actors, two waves, an isolated event and two simultaneous opening losses.
    slots = [1, 5, 3, 4, 2, 6]
    data = dict(start=1, end=450, tick_ms=100, version=2, slots=slots, heroes=["", "安娜", "半藏"],
                names={str(p): ["未公开#111", "A" if p <= 3 else "B"] for p in slots},
                objective=dict(map="训练图",kind="control",rounds=[[1, 320], [350, 450]],
                               score=[[18,1,50,42],[104,1,55,42],[401,2,22,23]]),
                hud=dict(charge={"1":[[20,"半藏",100,5],[60,"半藏",100,5],[69,"半藏",0,0]]}),
                hp={},scene={"points":[dict(id="A1", kind="objective", label="城区", x=-79, z=0)]},
                events=[[69, "u", 1, None, "大招", None],
                        [72, "u", 1, None, "大招", None],
                        [70, "d", 1, 4, "弓", 40, None, None, 0],
                        [70, "d", 1, 4, "弓", 40, None, None, 0],
                        [70, "d", 5, 3, "箭", 70, None, None, 1],
                        [65, "d", 2, 4, "命中", 50],
                        [63, "d", 6, 2, "命中", 10],
                        [268, "d", 4, 1, "箭", 100, None, None, 2],
                        [262, "d", 1, 5, "命中", 20],
                        [263, "d", 6, 2, "命中", 22],
                        [340, "d", 4, 2, "回合外", 40, None, None, 3],
                        [399, "d", 5, 2, "单人交火", 50, None, None, 4]])
    raw = b"".join(pack("<hhhBB",20*p,10*p,0,2 if p==1 else 1,0)*450 for p in slots)
    return data, raw


class PersonalTests(unittest.TestCase):
    def setUp(self):
        self.data, self.raw = fixture()
        self.job = web_job(self.data, self.raw, scope="personal", player=2, hero="半藏")

    def test_actor_evidence_and_timeline_are_distinct(self):
        self.assertEqual(self.job.timeline["player"], "A02")
        self.assertEqual([m["tick"] for m in self.job.timeline["marks"]], [101,103,108])
        self.assertEqual(self.job.timeline["counts"],dict(ult=1,finish=1,death=1))
        self.assertNotIn("T106", self.job.evidence)
        self.assertEqual(self.job.evidence["T103"]["value"]["event"], "EV1")
        self.assertEqual(self.job.evidence["T101"]["value"]["xyz"], [-80, .5, 0])
        text = str(web_messages(self.job))
        for private in ("私有名", "X9Y9Z9", "回合外"):
            self.assertNotIn(private,text)
        self.assertEqual(web_report(self.job,advice(self.job))["findings"][0]["tick"],101)

    def test_only_played_heroes_active_stints_and_rounds(self):
        raw = bytearray(self.raw)
        raw[(11+3)*8+6]=1
        self.data["roster"] = [[100,[5,2]],[105,[5]],[107,[5,2]]]
        one = personal_job(self.data,raw,2,"半藏")
        all_roles = personal_job(self.data,raw,2)
        self.assertEqual([(r["start"],r["end"]) for r in one.timeline["periods"]],
                         [(101,102),(104,104),(107,110)])
        self.assertNotIn("T103",one.evidence)
        self.assertIn("T103",all_roles.evidence)
        self.assertNotEqual(one.match["id"], all_roles.match["id"])
        with self.assertRaises(ValueError):
            personal_job(self.data,raw,2,"黑百合")
        with self.assertRaises(ValueError):
            personal_job(self.data,raw,6)
        with self.assertRaises(ValueError):
            web_job(self.data,raw,scope="personal",tick=101,player=2)
        with self.assertRaises(ValueError):
            personal_report(one,advice(self.job))

    def test_single_missing_position_never_interpolates_coordinates_or_substitution(self):
        raw = bytearray(self.raw)
        raw[(11+3)*8+6]=0
        tr = Track(self.data,raw)
        self.assertEqual(tr.role(2,103), "半藏")
        self.assertIsNone(tr.xyz(2,103))
        self.data["roster"] = [[100,[2,5]],[103,[5]],[104,[2,5]]]
        tr = Track(self.data,raw)
        self.assertFalse(tr.role(2,103))
        self.assertEqual([r["start"] for r in tr.periods(2)], [101,104,107])
        self.assertNotIn("T103", personal_job(self.data,raw,2,"半藏").evidence)

    def test_invalid_or_inapplicable_claims(self):
        for change in [dict(category="首锅"), dict(anchor="T108"),dict(evidence_ids=["T101","T990"]),
                       dict(evidence_ids=["T101","T101"]), dict(alternative=" "), dict(anchor=[]),
                       dict(category="大招运营",anchor="T103",evidence_ids=["T103","T108"])]:
            sample = advice(self.job)
            sample["findings"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                personal_report(self.job,sample)
        sample=advice(self.job)
        sample["findings"]*=2
        with self.assertRaises(ValueError):
            personal_report(self.job,sample)
        sample=advice(self.job)
        sample["findings"][0].update(anchor="T108",evidence_ids=["T107","T108"])
        with self.assertRaises(ValueError):
            personal_report(self.job,sample)

    def test_short_stint_keeps_seek_target_without_a_generated_judgement(self):
        self.data["events"]=[]
        job=personal_job(self.data,self.raw,2)
        self.assertFalse(job.tasks)
        self.assertEqual([m["tick"] for m in job.timeline["moments"]],[101,107])
        self.assertEqual(job.timeline["marks"],[])

    def test_navigation_is_not_counted_as_an_ai_finding(self):
        self.data["hud"]["cd"] = {"2": {"音": []}}
        self.data["hp"]["2"] = [[101, 200], [102, 33], [103, 24], [105, 122]]
        self.data["events"] += [[102, "a", 2, None, "音", None], [103, "a", 2, None, "音", None]]
        job = personal_job(self.data, self.raw, 2, "半藏")
        self.assertEqual([(m["tick"], m["kind"]) for m in job.timeline["moments"]],
                         [(101, "appearance"), (102, "low"), (102, "skill"), (107, "appearance")])
        self.assertEqual(job.timeline["counts"], self.job.timeline["counts"])
        self.assertEqual(job.timeline["moments"][2]["id"], "EV4")
        self.assertNotIn("私有名", str(job.evidence))

    def test_wave_membership_first_loss_and_charge(self):
        data,raw=team_data()
        copy=deepcopy(data)
        tr=Track(data,raw)
        a,b,c=tr.battles()
        self.assertEqual(data,copy)
        self.assertEqual(a["first"],["EV2","EV4"])
        self.assertIn("城区",a["place"])
        self.assertEqual(a["ready"],["A01"])
        self.assertEqual(a["marks"][0]["ready"],20)
        self.assertEqual(a["objective"][0][1],"A 50% / B 42%")
        self.assertEqual((b["kind"],b["first"]),("fight",["EV7"]))
        self.assertEqual((c["kind"],c["first"]),("isolated",[]))
        self.assertIsNone(tr.objective(1,360))
        self.assertEqual([m["id"] for f in (a,b,c) for m in f["marks"]],["EV0","EV2","EV4","EV7","EV11"])
        # Charge waits start with the current round, never the previous one.
        self.assertEqual(tr.energy(1,351,350),(None,None))

    def test_wave_scores_use_enemy_deaths_and_single_net_gains(self):
        data,raw=team_data()
        data["events"].extend([
            [32,"h",1,3,"波前",100],
            [33,"h",1,3,"队友",11],
            [66,"h",1,1,"自身",8],
            [68,"m",None,3,None,10,None,None,None,None,[[1,4],[2,8]],"多来源重叠"],
            [70,"m",None,3,None,20,None,None,None,None,[[1,6],[3,2]],"多来源重叠"],
            [71,"h",1,3,None,7,None,None,None,None,None,"急救包窗口"],
            [72,"h",None,3,None,5],
            [73,"m",None,3,None,3,None,None,None,None,[[3,None],[2,3]],"多来源重叠"],
            [74,"h",5,4,None,-4],
            [75,"d",2,2,None,50,None,None,12],
            [100,"h",6,5,None,5],
            [101,"h",6,5,None,100],
        ])
        a,b,c=Track(data,raw).battles()
        self.assertEqual(a["score"]["teams"],{
            "A":dict(kills=1,damage=90,healing=36,selfHeal=13,unattributed=15),
            "B":dict(kills=1,damage=80,healing=5,selfHeal=0,unattributed=0),
        })
        self.assertEqual(a["score"]["outcome"],"tie")
        self.assertEqual(b["score"]["outcome"],"B")
        self.assertNotIn("score",c)
        for e in data["events"]:
            if e[1]=="d" and len(e)>8 and e[0]<100:
                e[8]=None
        self.assertEqual(Track(data,raw).battles()[0]["score"]["outcome"],"unknown")

    def test_survivors_use_substitutions_and_unknowns_are_not_deaths(self):
        data,raw=team_data()
        data["roster"]=[[1,[1,2,3,4,5,6]],[92,[1,2,3,4,5]]]
        score=Track(data,raw).battles()[0]["score"]
        self.assertEqual((score["alive"],score["outcome"]),({"A":3,"B":2},"A"))
        del data["roster"]
        buf=bytearray(raw)
        offset=(data["slots"].index(6)*450+99)*8
        buf[offset+7]=1
        score=Track(data,buf).battles()[0]["score"]
        self.assertEqual((score["alive"]["B"],score["outcome"]),(2,"A"))
        buf[offset-8:offset+8]=bytes(16)
        score=Track(data,buf).battles()[0]["score"]
        self.assertEqual((score["missing"]["B"],score["outcome"]),(1,"tie"))

    def test_flash_capture_first_tick_and_score_reset(self):
        data,raw=team_data()
        data["objective"].update(kind="flash",score=[[30,1,99,0],[33,1,100,0],[85,2,0,1],[92,2,0,2]],
                                 results=[[33,1,100,0]],contest=[[80,100,True]])
        tr=Track(data,raw)
        self.assertEqual(tr.goals.changes,[[80,2,"B"]])
        score=tr.battles()[0]["score"]
        self.assertEqual(score["outcome"],"A")
        self.assertEqual((score["goal"]["A"],score["goal"]["B"]),(1,2))
        self.assertEqual(tr._score(0,tr.events[0],34,100)["outcome"],"B")

    def test_hybrid_attack_swap_capture_and_delivery(self):
        data,_=team_data()
        data["origin"]=[0,0,0]
        data["objective"]=dict(kind="escort",rounds=[[1,320],[350,450]],total=40,checkpoint=20,
            capture=[[[1,0],[51,0],[151,100]],[[350,0],[360,100]]],
            track=[[1,0,0,0,0,0],[160,14,14,0,0,14],[200,20,20,0,0,20],
                   [220,11,11,0,0,20],[300,39.99,40,0,0,39.99],[340,0,0,0,0,0],[400,11,11,0,0,11]])
        near,far=[pack("<hhhBB",x*256,0,0,1,0) for x in [4,60]]
        # The attackers leave their spawn before the first volley.
        raw=b"".join((near*320+far*130 if p<=3 else far*25+near*425) for p in data["slots"])
        tr=Track(data,raw)
        self.assertEqual(tr.goals.attackers,["B","A"])
        first=tr.battles()[0]["score"]
        self.assertEqual((first["goal"]["progress"],first["outcome"]),(49,"B"))
        self.assertEqual(tr.objective(0,151),["运载目标",0.0,"m"])
        self.assertEqual(tr._score(0,[],151,151)["goal"]["milestone"],"占领 A 点")
        self.assertEqual(tr._score(0,[],152,160)["outcome"],"B")
        self.assertEqual(tr._score(0,[],200,200)["goal"]["milestone"],"通过检查点")
        self.assertEqual(tr._score(0,[],201,220)["outcome"],"A")
        self.assertEqual(tr._score(0,[],221,300)["goal"]["milestone"],"送达终点")
        self.assertEqual(tr._score(1,[],390,410)["outcome"],"A")
        ambiguous=Track(data,near*(450*6))
        self.assertEqual(ambiguous.goals.attackers,[None,None])
        self.assertEqual(ambiguous._score(0,[],151,160)["outcome"],"unknown")


class WebPersonalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data,self.raw=fixture()
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.code="C9D8E7"
        folder=self.root/self.code
        folder.mkdir()
        (folder/"record.json").write_bytes(review.library._encode(dict(code=self.code,tactical=True)))
        (folder/"tactical.gz").write_bytes(gzip.compress(review.library._encode(self.data)))
        (folder/"positions.gz").write_bytes(gzip.compress(self.raw))
        self.job=web_job(self.data,self.raw,scope="personal",player=2,hero="半藏")
        self.provider=Mock(review_model=Mock(return_value="unit-test"),
                           request_review_json=AsyncMock(return_value=advice(self.job)))
        self.service=review.ReplayReviews(self.provider,self.root)
        self.body=dict(action="status",scope="personal",code=self.code,player=2,hero="半藏")

    async def test_local_battles_for_saved_and_temporary_playback(self):
        data,raw=team_data()
        assets={"tactical.gz":gzip.compress(review.library._encode(data)), "positions.gz":gzip.compress(raw)}
        for name,content in assets.items():
            (self.root/self.code/name).write_bytes(content)
        body=dict(code=self.code,action="battles",scope="global")
        saved=await self.service.dispatch(body)
        self.assertEqual([w["score"]["outcome"] for w in saved["battles"]],["tie","B"])
        self.assertNotIn("未公开",json.dumps(saved,ensure_ascii=False))
        item=dict(code=self.code,tactical=True)
        self.service.remember(dict(item=item,assets={k:base64.b64encode(v).decode() for k,v in assets.items()}))
        (self.root/self.code/"positions.gz").unlink()
        self.assertEqual(await self.service.dispatch(dict(body,preview=item["review_preview"])),saved)
        self.assertEqual(self.provider.mock_calls,[])
        with self.assertRaises(ValueError):
            await self.service.dispatch(dict(body,scope="local",tick=70))

    async def test_only_explicit_generation_sends_anonymous_evidence(self):
        info=await self.service.dispatch(self.body)
        self.assertTrue(info["canAnalyse"])
        self.assertIsNone(info["report"])
        self.provider.request_review_json.assert_not_awaited()
        request=dict(self.body,action="analyse")
        a,b=await asyncio.gather(self.service.dispatch(request),self.service.dispatch(request))
        self.assertEqual(a["report"],b["report"])
        self.provider.request_review_json.assert_awaited_once_with(web_messages(self.job))
        self.assertTrue((await self.service.dispatch(self.body))["cached"])
        for changes in (dict(hero=""),dict(player=5,hero="安娜")):
            self.assertIsNone((await self.service.dispatch(dict(self.body,**changes)))["report"])
        with self.assertRaises(review.ReviewError):
            await self.service.dispatch(dict(request,player=5,hero="安娜"))
        self.assertIsNone((await self.service.dispatch(dict(self.body,player=5,hero="安娜")))["report"])

    async def test_player_and_hero_must_belong_to_recording(self):
        for changes in (dict(player=False),dict(player=0),dict(tick=103),dict(player=88),
                        dict(hero="未使用"),dict(hero=1),dict(hero="玩家#0000"),
                        dict(hero=" 半藏"),dict(scope="local"),dict(scope="global")):
            with self.subTest(changes=changes), self.assertRaises((ValueError,review.ReviewError)):
                await self.service.dispatch(dict(self.body,action="analyse",**changes))
        self.provider.request_review_json.assert_not_awaited()

    async def test_large_match_keeps_map_and_never_sends_partial_input(self):
        body = dict(action="status", code=self.code, scope="global")
        with patch.object(review, "web_messages", side_effect=ValueError("证据过多")):
            info = await self.service.dispatch(body)
            self.assertFalse(info["canAnalyse"])
            self.assertTrue(info["timeline"]["battles"])
            with self.assertRaises(review.ReviewError):
                await self.service.dispatch(dict(body, action="analyse"))
        self.provider.request_review_json.assert_not_awaited()

    async def test_offline_example_is_scoped_and_coexists_with_global_and_local(self):
        self.provider.review_model.return_value=""
        whole=web_job(self.data,self.raw)
        clip=web_job(self.data,self.raw,scope="local",tick=103)
        review.save_personal_evaluation(self.root,self.code,"offline",2,"半藏",advice(self.job))
        review.save_evaluations(self.root,self.code,"other",[(None,0,answer(whole)),(103,0,answer(clip))])
        review.save_personal_evaluation(self.root,self.code,"offline",2,"半藏",advice(self.job))
        info=await self.service.dispatch(self.body)
        self.assertEqual(len(info["samples"]),3)
        self.assertEqual(info["report"]["source"],"evaluation")
        self.assertFalse(info["ready"])
        self.assertIsNone((await self.service.dispatch(dict(self.body,hero="")))["report"])
        self.assertIsNone((await self.service.dispatch(dict(self.body,player=5,hero="安娜")))["report"])
        for where in (dict(scope="local",tick=103),dict(scope="global")):
            loaded=await self.service.dispatch(dict(code=self.code,action="status",**where))
            self.assertEqual(loaded["report"]["model"],"other")
        self.data["events"][1][4]="其他武器"
        path=self.root/self.code/"tactical.gz"
        path.write_bytes(gzip.compress(review.library._encode(self.data)))
        self.assertIsNone((await self.service.dispatch(self.body))["report"])
        self.provider.request_review_json.assert_not_awaited()

