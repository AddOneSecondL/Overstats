"""Offline pytest invariants for the 156318 event join. No server or assets required."""
from collections import Counter
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import zlib
from types import SimpleNamespace

import pytest

from src.http_server.replays import event_check, event_export, event_index, signals, statuses, tactical
from src.http_server.replays.barriers import Barricades, word
from src.http_server.replays.deployables import Entity, Entities
from src.http_server.replays.format import Locator
from src.http_server.replays.ledger import Ledger
from src.http_server.replays.motion import Reader
from src.http_server.replays.objectives import push_distance


def marker(t=3, p=1, q=2):
    return dict(tick=t, kind="death_candidate", label="死亡关联事件（推定）",
                event_id="0x01B0D179", player=None, source=p, target=q, params={}, byte_offset=0)


def match(marks=()):
    m = SimpleNamespace(start=1, end=1000, rows={p: bytearray(8000) for p in (1, 2, 3)},
                        heroes=["", "安娜", "卡西迪", "天使", "安燃"], origin=[0, 0, 0], scale=16,
                        teams={1: "B", 2: "A", 3: "A"}, entities=Entities(),
                        record=dict(events=list(marks), rounds=[[1, 1000]], map="国王大道",
                                    map_id=1713, mode_id=22, warnings=[], kind="events"),
                        roster=[[1, [1, 2, 3]]], signals=signals.Signals([1, 2, 3], marks),
                        counts=Counter())
    m.hero_at = lambda p, t: tactical.Match.hero_at(m, p, t)
    for p, buf in m.rows.items():
        buf[:] = tactical.PACK.pack(p, 2, 3, p, 0)*1000
    return m


def message(idx, tag, p, *, t=3, oid=15, raw="0c", **extra):
    return dict(id=idx, tag=tag, t=t, p=p, oid=oid, k=False, raw_hex=raw,
                bit_length=8, bit_offset=0, part=0, offset=0, entry=0, s=t,
                h=None, o=None, **extra)


def test_game_index_is_scoped_to_hero_and_prefix():
    assert len(signals.PERKS) == 220
    assert Counter(r["hero"] for r in signals.PERKS.values()).most_common()[-1][1] == 4
    assert event_index.ultimate("半藏") == ("竜", "8")
    assert event_index.ultimate("安燃") == (None, None)
    assert event_index.ultimate("安燃", "朱魂返")[1] == "E0E"
    assert event_index.ultimate("D.Va", "竜") == (None, None)
    assert event_index.volley(1, (1, 8, 0, 0, 1, 1))["skill"] == "脉冲双枪"
    assert event_index.volley(1, (1, 8)) is None
    assert event_index.indexed_impact("回声", "74AD,74AE,73C4,8E4F,0")["skill"] == "黏性炸弹"
    assert event_index.indexed_impact("安娜", "74AD,74AE,73C4,8E4F") is None
    assert signals.LABELS.match("安娜", "74E,8CF,4FFB,11FB0")[0] is None
    assert signals.LABELS.match("源氏", "3BF,19C4,EC44")[0] == "闪"


def test_hanzo_contact_variant_is_not_guessed_from_a_recent_shot():
    base = "161,3BF,9A2,1E1E,2D38,3A6C,4D2A,"
    assert signals.LABELS.match("半藏", base+"112C3,0")[0] == "散"
    assert signals.LABELS.match("半藏", base+"1336D,0")[0] == "岚"
    assert signals.LABELS.match("半藏", base+"112C30,0")[0] != "散"


def test_late_perk_requires_matching_snapshot_on_the_same_player():
    s = signals.Signals([1, 2], [])
    code, row = next(iter(signals.PERKS.items()))
    select = signals.PERK_SELECT+signals.bits(code)+signals.bits(12, 7)
    key = signals.PERK_SNAPSHOT+signals.bits(code)
    s.slot(1, None, select, False, 12)
    s.slot(1, row["hero"], key[:-1], True, 14)
    s.slot(2, row["hero"], key, True, 16)
    assert not s.events
    s.slot(1, row["hero"], key, True, 19)
    s.slot(1, row["hero"], key, True, 40)
    assert [(e[0], e[2], e[4]) for e in s.events] == [(12, 1, row["name"])]
    assert s.perks[1][0][-1] == 19


@pytest.mark.parametrize("hero,code,x,skill", [
    ("安娜", 0x8028, 12, "麻醉镖"), ("安娜", 0x8028, 14, "麻醉镖"),
    ("末日铁拳", 0x8128, 6.5, "裂地重拳"), ("末日铁拳", 0x8910, 7, "悍猛格挡"),
    ("温斯顿", 0x8990, 11, "屏障发射器"), ("温斯顿", 0x8990, 13, "屏障发射器"),
    ("温斯顿", 0x8990, 5, "喷射背包"),
])
def test_clocks_separate_layouts_and_rulesets(hero, code, x, skill):
    payload = signals.bits(code)+word(x)
    assert [(a, b, n) for a, b, n, _ in signals.timers(payload, hero, False)] == [(skill, x, x)]


def test_identical_multihits_count_twice_but_feedback_and_spectator_copies_do_not():
    m = match()
    for _ in range(2):
        m.signals.add(3, "d", 1, 2, "命中", 8, "受击")
    def hit(i, player):
        return message(i, "2.0", player, oid=15 if player else 22, slot_p=1, actor=42,
                       resources=[1], fields_a=8 << 23, point_target=(1, 2, 3))

    def reply(i):
        return message(i, "2.3", 1, actor=2, actor_p=2, value=8, flags=1)

    rows = [hit(1, None), hit(2, 2), reply(3), hit(4, 2), hit(5, None), reply(6),
            message(7, "2.1", 2, point=(1, 2, 3))]
    book = Ledger(m, {}).collect(rows)
    assert not book.issues and len(book.links) == len(rows)
    assert sum(e["amount"] for e in book.events.values()) == 16
    assert [book.links[n][0] for n in (1, 2, 3, 4, 5, 6)] == [1, 1, 1, 2, 2, 2]
    assert book.links[7][1] == "impact"


def test_one_death_per_timeline_marker_and_no_second_hit_for_helpers():
    m = match([marker()])
    m.signals.add(2, "d", 1, 2, "命中", 12, "受击", death=1)
    m.signals.participants[1] = [3]
    args = dict(target_p=2, model_guid="0400000000000022",
                rows=[dict(p=1, value=12, ratio=.5), dict(p=3, value=12, ratio=.5)])
    m.rows[2][(30-1)*8+7] = 1
    rows = [message(1, "2.0", 2, t=2, actor=40, slot_p=1, resources=[], fields_a=12 << 23),
            message(2, "2.7", 2, slot_p=1, flags=2),
            message(3, "2.8", 1, **args), message(4, "2.8", 3, **args),
            message(5, "2.9", 2, t=31, rotation=(0, 0, 0, 1))]
    book = Ledger(m, {}).collect(rows)
    assert not book.issues
    assert [r["kind"] for r in book.events.values()] == ["damage", "death", "respawn"]
    death = book.events[2]
    assert (death["detail"]["hit"], death["detail"]["participant_copies"]) == (1, 2)
    assert death["end"] == 31
    assert death["detail"]["return_event"] == 3
    assert {book.links[k][0] for k in (2, 3, 4)} == {2}


def test_device_loss_requires_linked_actor_owner_and_last_hit():
    m = match()
    m.entities.aliases[72] = (190, 0x25C3)
    m.entities.records.append(Entity(190, 0x25C3, 2, 3, None, None, False, 20, 6, 1, 3))
    data = dict(target=72, target_p=None, other_p=3, model_guid="04000000000025c3",
                flags=3, rows=[dict(p=1, value=6, ratio=.5)])
    signals_ = [message(1, "2.8", 1, **data), message(2, "2.8", 2, **data),
                message(3, "2.3", 1, value=6, actor=190, actor_m=0x25C3, actor_p=None, flags=0)]
    book = Ledger(m, {}).collect(signals_)
    assert not book.issues
    assert [e["kind"] for e in book.events.values()] == ["deploy", "remove", "device_loss", "object_damage"]
    assert book.links[1] == book.links[2] == (3, "device_participants")
    m.entities.records[0].last = 2
    other = Ledger(m, {}).collect(signals_[:1])
    assert other.issues == {"unpaired_death": 1}


def test_removed_shield_and_ambiguous_timers_do_not_invent_cooldowns():
    entities = Entities()
    obj = Entity(250, 0x3DA, 5, 1, 100, 2, False, 105, amount=22.432)
    entities.records.append(obj)
    entities.timers[1, 8] = [(106, 8), (107, 7.97)]
    assert entities.finish({1: "A", 2: "A"}) == [[5, 1, 2, 100, 22.432, 250, None]]
    m = match()
    m.entities = entities
    entities.actor_ids[100] = 2
    r = message(1, "2.5", 3, t=107, actor=100, actor_p=None, embedded_tick=106, value=0, flags=0)
    book = Ledger(m, {}).collect([r])
    item = book.events[book.links[1][0]]
    assert item["kind"] == "protection" and item["amount"] is None
    assert item["detail"]["ticks_after_removal"] == 2


def test_lifecycle_ignores_snapshot_repetition_and_uses_companion_reference(monkeypatch):
    ent = Entities()
    oid = 0x80000489
    # A logical turret with an arbitrary non-adjacent actor.
    monkeypatch.setattr("src.http_server.replays.motion.creation", lambda b: (0x12B, 0))
    logical = SimpleNamespace(create=Reader("0"*93+signals.bits(oid, 32)+"0"*64), oid=15, kind=1, events=[])
    ent.observe(5, False, [logical], {}, {})
    assert ent.aliases[15] == (oid, 0x28B7)
    monkeypatch.setattr("src.http_server.replays.motion.creation", lambda b: (0x28B7, 0))
    actor = SimpleNamespace(create=Reader("0"*80+signals.bits(100, 32)), oid=oid, kind=1, events=[])
    ent.observe(5, False, [actor], {100: (1, "A")}, {100: 1})
    ent.observe(8, True, [actor], {}, {})
    actor.kind = 2
    ent.observe(9, False, [actor], {}, {})
    actor.kind = 3
    ent.observe(12, False, [actor], {}, {})
    ent.feedback(12, 2, {"actor": oid, "value": 50})
    assert len(ent.records) == 1
    item = ent.records[0]
    assert (item.owner, item.start, item.end, item.last, item.amount) == (1, 5, 12, 12, 50)


def test_unaligned_message_check_rejects_changed_padding_and_overruns():
    payload = bytes((0b10000101, 0b01110011))
    event_check.verify_bits(payload, 6, 5, b"\x0e")
    for offset, width, raw in ((6, 5, b"\x0f"), (6, 5, b"\x8e"), (14, 5, b"\x00"), (0, 0, b"")):
        with pytest.raises(ValueError):
            event_check.verify_bits(payload, offset, width, raw)


def test_export_has_reproducible_links_anonymous_tracks_and_no_overwrite(tmp_path, monkeypatch):
    m = match()
    m.record["players"] = {"1": "do-not-copy-this-name"}
    hud = {"charge": {}, "thresholds": {}, "shields": []}
    wire = [message(1, "2.9", 1, rotation=(0, 0, 0, 1))]
    x = event_export.Extraction(Locator(1, 2, 156318), "test", {"channels": []}, m, hud, b"", wire)
    summary = event_export.save(x, tmp_path)
    assert summary["signals"] == 1 and not summary["issues"]
    path = tmp_path / (x.location.key + ".sqlite")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT kind, raw FROM events e JOIN signals s ON s.event_id=e.id").fetchone() == (
            "orientation", b"\x0c")
        assert zlib.decompress(db.execute("SELECT packed_xyz FROM tracks WHERE player=1").fetchone()[0]) == m.rows[1]
        assert json.loads(db.execute("SELECT value FROM metadata WHERE key='summary'").fetchone()[0]) == summary
    original = path.read_bytes()
    assert b"do-not-copy-this-name" not in original
    with pytest.raises(FileExistsError):
        event_export.save(x, tmp_path)

    def fail_verify(source, target):
        raise ValueError("test source mismatch")

    monkeypatch.setattr(event_check, "verify", fail_verify)
    with pytest.raises(ValueError, match="test source mismatch"):
        event_export.save(replace(x, digest="changed"), tmp_path, replace=True, verify_from=tmp_path)
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


def test_revival_requires_life_transition_matching_cues_and_no_spawn_in_between():
    m = match([marker()])
    m.signals.cue(222, 3, 0x9A)
    m.signals.cue(229, 3, 0x486)
    m.signals.cue(360, 2, 0x5A)
    assert not statuses.revivals(m)
    m.rows[2][(199-1)*8+7] = 1
    assert statuses.revivals(m) == [[200, 3, 2, 1, 222, 360, "复活"]]
    m.signals.stops[2].add(100)
    assert not statuses.revivals(m)


@pytest.mark.parametrize("team,extra,valid", [("A", False, True), ("A", True, False), ("B", False, False)])
def test_nano_requires_a_single_referenced_ally_and_confirmed_cast(team, extra, valid):
    m = match()
    m.teams[1] = team
    status = m.signals.statuses
    status.actors.update({0x80000615: 2, 0x80000087: 3})
    frame = signals.bits(0x80000615, 32)
    if extra:
        frame += signals.bits(0x80000087, 32)
    status.observe(1, "安娜", 52, frame, False, 48, {(1, "纳米激素", 48)}, {1: [40]})
    status.finish(m.signals, m.hero_at, m.record["rounds"], None, m.teams)
    assert status.targets.get((1, 40)) == (2 if valid else None)


def test_voice_receivers_grouped_but_extra_payload_separates_distinct_triggers():
    args = dict(actor=50, other_p=2, words=[0, 0, 0, 1, 0, 0x1C])
    rows = [message(1, "3.1", 1, extra_282_hex="a", **args), message(2, "3.1", 2, extra_282_hex="a", **args),
            message(3, "3.1", 2, extra_282_hex="b", **args)]
    book = Ledger(match(), {}).collect(rows)
    assert not book.issues and len(book.events) == 2
    assert book.links[2] == (1, "voice_copy")
    assert book.events[1]["detail"]["recipients"] == [1, 2]


def test_scatter_children_and_keyframe_repetitions_have_one_origin():
    m = match()
    m.signals.add(3, "a", 2, None, "散", None, "角色和发射动作")
    source = message(1, "action", 2, stamp=3, codes=[13, 85, 1, 0, 1, 69], related=[300], xyz=[0, 1, 0])
    child = message(3, "action", None, t=10, oid=300, stamp=10, codes=[0, 300], related=[301], xyz=[0, 1, 0])
    child["o"] = 0x270F
    book = Ledger(m, {}).collect([source, dict(source, id=2, k=True, t=6), child])
    assert len(book.events) == 2 and book.links[2] == (1, "keyframe_copy")
    assert book.events[2]["p"] == 2 and book.events[2]["detail"]["parent_volley"] == 1


def test_echo_cross_keyframe_requires_two_references_and_caster(monkeypatch):
    m = match()
    base = 0x80000457
    echo = next(k for k, hero in tactical.m.HEROES.items() if hero == "回声")
    m.models, m.slots, m.links = {1: echo}, {}, {1: (base, base, echo)}
    m.entities.models[302] = 0x2A3
    actor = SimpleNamespace(kind=1, frame=3, oid=302, notices=[], events=[])
    monkeypatch.setattr(tactical, "extract", lambda data, entry: (0, data))
    bits = signals.bits(base, 32)
    seen = "0"*3129 + bits + "0"*7065 + bits
    m.signals.casts[1].append(50)
    tactical.Match._short_actors(m, 60, seen, [actor])
    tactical.Match._short_actors(m, 65, seen[:-1], [actor])
    assert not m.entities.duplicates
    tactical.Match._short_actors(m, 65, seen, [actor])
    actor.kind = 3
    m.entities.observe(107, False, [actor], {}, {})
    assert m.entities.duplicates[302] == {"p": 1, "hero": "卡西迪", "start": 65, "cast": 50, "end": 107}
    assert m.entities.actor_hints[302] == (1, "卡西迪", "duplicate_and_actor")


def test_push_ambiguous_meter_requires_valid_coordinate_hint():
    v = "".join("00001"+word(n) for n in (10, .1, 20, .2))
    with pytest.raises(ValueError, match="不唯一"):
        push_distance(v, 100, hint=30)
    assert push_distance(v, 100, hint=10) == 10


def test_barricade_waits_for_both_midpoint_and_symmetric_unlock():
    path = SimpleNamespace(total=222.0, at=lambda t: (t, 0, 0))
    lanes = Barricades(path)
    lanes.wait_from = 2
    lanes.origin = [98.55, 120.55]
    lanes.checkpoint, lanes.limit = 50, 98.55
    v = "".join("00001"+word(n) for n in (111, 50, 172, 1, 1, 1, 1, 100, 122))
    assert lanes.activate(9, v) is None and not lanes.ready
    assert lanes.activate(10, v+"00001"+word(111)) == 111
    assert lanes.ready and lanes.unlock_tick == 10 and lanes.rows[0][0][0] == 2


def test_voice_variant_requires_correct_line_and_stimulus():
    assert event_index.voice_label(0xF42, 0x162A5)[0] == "闪点地名·竞技场"
    assert event_index.voice_label(0xF42, 0xF9C3)[0] == "闪点地名·集市"
    assert event_index.voice_label(0xD69, 0xF9C3)[3] is False
    assert "阵亡" not in event_index.voice_label(0x22, 0x31)[0]


@pytest.mark.parametrize("shots,ready,expected", [
    (3, 100, "duplicate_ultimate"), (0, 100, "duplicate_ultimate_cue"), (3, 99, None)
])
def test_duplicate_ultimate_requires_charge_and_separates_callouts(shots, ready, expected):
    m = match([dict(marker(t=10), kind="ultimate", player=2, label="终极技能", source=None, target=None)])
    hud = {"ultimates": {2: [[10, "回声", "人格复制", "29F", None]]},
           "duplicates": [dict(p=2, hero="卡西迪", actor=45, cast=10, start=25, end=411)],
           "charge": {2: [[70, "卡西迪", ready, 1000], [220, "卡西迪", 0, 0]]}}
    book = Ledger(m, hud)
    assert book.at(2, 100) == "卡西迪"
    for tick, cue in ((91, "183F.078"), (93, "1840.078")):
        book.add(tick, "voice", "复制技能·神射手", 2, actor=45, detail=dict(stimulus=cue))
    for i in range(shots):
        book.add(168+6*i, "volley", "神射手", 2, actor=45)
    book.add(128, "volley", "神射手", 2, actor=88)
    book.collect([])
    assert sum(e["kind"] == "ultimate" for e in book.events.values()) == 1
    found = [e for e in book.events.values() if e["kind"].startswith("duplicate_ultimate")]
    assert [e["kind"] for e in found] == ([expected] if expected else [])
    if found:
        assert len(found[0]["detail"]["volleys"]) == shots
        assert len(found[0]["detail"]["cues"]) == 2


def test_pin_release_requires_contact_and_same_attackers_cooldown():
    m = match()
    m.rows[2][(19-1)*8:19*8] = tactical.PACK.pack(6, 0, 0, 2, 0)
    m.rows[2][(21-1)*8:21*8] = tactical.PACK.pack(128, 16, 3500, 2, 0)
    rows = [message(1, "2.11", 2, t=20, rotation=(0, 0, 0, 1)),
            message(2, "2.12", 2, t=20, rotation=(0, 0, 0, 1), actor=170)]
    for attacker, quality in ((3, "partial"), (1, "matched")):
        ledger = Ledger(m, {})
        ledger.cooldowns[20, 1, "冲锋"] = ledger.add(20, "cooldown", "冲锋", 1)
        ledger.add(21, "damage", "冲锋", attacker, 2, 220)
        ledger.collect(rows)
        e = ledger.events[ledger.links[1][0]]
        assert e["quality"] == quality
        assert e["detail"].get("local_before") == (True if attacker == 1 else None)
        assert "displacement" not in e["detail"]


def test_selected_actor_model_in_view_cannot_be_borrowed_from_another_hero():
    m = match()
    sel = message(1, "2.19", 2, hero_guid="1", new_hero="卡西迪")
    view = message(2, "2.12", 2, t=4, rotation=(0, 0, 0, 1), actor=222, actor_m=0x2A3)
    book = Ledger(m, {}).collect([sel, view])
    assert book.events[2]["detail"]["selection"] == 1
    other = Ledger(m, {}).collect([sel, dict(view, actor_m=0x141)])
    assert other.events[2]["quality"] == "partial"


def test_shared_space_teleport_does_not_report_a_map_length_displacement():
    m = match()
    m.entities.records = [Entity(105, 0x26F2, 5, 2, None, None, False, 150),
                          Entity(106, 0x272D, 5, 2, None, None, False, 150)]
    m.entities.pads.update({105: (-1, 5, -1), 106: (-43, 95, 148)})
    for t, pos in [(35, (-1, 5, -1)), (37, (-43, 95, 148))]:
        m.rows[3][(t-1)*8:t*8] = tactical.PACK.pack(*(v*16 for v in pos), 3, 0)
    rows = [message(1, "2.11", 3, t=36, rotation=(0, 0, 0, 1)),
            message(2, "2.12", 3, t=36, rotation=(0, 0, 0, 1), actor=222)]
    book = Ledger(m, {}).collect(rows)
    row = book.events[book.links[1][0]]
    assert row["label"] == "传送面板" and row["quality"] == "matched"
    assert row["detail"]["coordinate_change"] and "displacement" not in row["detail"]
    m.entities.pads[106] = (105, 101, 31)
    book = Ledger(m, {}).collect(rows)
    assert book.events[book.links[1][0]]["quality"] == "partial"


@pytest.mark.parametrize("key,reset,expected", [(False, False, True), (True, False, False),
                                                 (False, True, False)])
def test_cryo_active_timer_anchored_to_exit_not_just_feedback(key, reset, expected):
    m = match()
    s = m.signals
    s.statuses.observe(2, "美", 41, statuses.CRYO, key, 10, s.actions, s.casts)
    for tick, amount in [(10, 1.026), (18, 8.205), (30, 12.308), (42, 15)]:
        s.add(tick, "h", 2, 2, "自身恢复", amount, "血量净增")
    if reset:
        s.stops[2].add(85)
    s.clocks[2]["急冻"].append([125, "美", None, [[125, 11.985]]])
    fx = s.statuses.finish(s, lambda p, t: "美", [[1, 1000]], None, m.teams)
    assert bool(fx.get(2)) == expected
    if expected:
        assert fx[2][0][:6] == [10, 125, "b", "急冻", 2, False]
        assert s.clocks[2]["急冻"][0][2] == 10
    healed = [e for e in s.events if e[1] == "h"]
    assert len(healed) == 4 and healed[-1][4] == "自身恢复"
    assert sum(e[4] == "急冻" for e in healed) == (3 if expected else 0)
    row = message(1, "3.0", 2, t=10, actor=41, actor_p=2, words=[0, 0, 0, 0x3D7, 0, 0x10DE2])
    book = Ledger(m, {"fx": fx}).collect([row])
    voice = book.events[book.links[1][0]]
    assert (voice["label"] == "急冻反馈") == expected
    assert voice["quality"] == ("inferred" if expected else "partial")


@pytest.mark.parametrize("actor_player", [2, 3, None])
def test_pre_keyframe_relocation_requires_slot_actor_and_both_pads(actor_player):
    m = match()
    m.entities.records = [Entity(105, 0x26F2, 5, 2, None, None, False, 150),
                          Entity(106, 0x272D, 5, 2, None, None, False, 150)]
    m.entities.pads.update({105: (30, 11, 19), 106: (10, 14, 17)})
    m.rows[3][(35-1)*8:37*8] = bytes(24)
    m.entities.actor_ids[222] = actor_player
    m.entities.early_points[222] = {t: SimpleNamespace(xyz=xyz) for t, xyz in
                                    [(35, (31, 11, 19)), (36, (10, 14, 17)), (37, (9, 14, 17))]}
    rows = [message(1, "2.11", 3, t=36, rotation=(0, 0, 0, 1)),
            message(2, "2.12", 3, t=36, rotation=(0, 0, 0, 1), actor=222, actor_m=0x1B1B)]
    book = Ledger(m, {}).collect(rows)
    move = book.events[book.links[1][0]]
    if actor_player == 3:
        assert move["quality"] == "matched" and move["label"] == "传送面板"
        assert move["detail"]["landing_position"] == (10, 14, 17)
    else:
        assert move["quality"] == "partial" and "landing_position" not in move["detail"]


def test_relocation_voice_without_clock_cannot_be_confirmed_as_a_cast():
    m = match()
    m.rows[2][(33-1)*8:33*8] = tactical.PACK.pack(316, 0, 0, 2, 0)
    rows = [message(1, "2.11", 2, t=32, rotation=(0, 0, 0, 1)),
            message(2, "2.12", 2, t=32, rotation=(0, 0, 0, 1), actor=55, actor_m=0x22),
            message(3, "3.0", 2, t=79, actor=55, other_p=2, words=[0, 0, 0, 0x7D, 0, 0x11475])]
    book = Ledger(m, {}).collect(rows)
    move = book.events[book.links[1][0]]
    assert move["quality"] == "inferred" and not move["detail"]["cooldown_confirmed"]
    assert move["detail"]["voice_event"] == book.links[3][0]
    assert all(e["kind"] != "cooldown" for e in book.events.values())


def test_pad_exit_alone_gets_lower_confidence_without_distance():
    m = match()
    m.entities.records = [Entity(105, 0x26F2, 5, 2, None, None, False, 150),
                          Entity(106, 0x272D, 5, 2, None, None, False, 150)]
    m.entities.pads.update({105: (-150, -92, -66), 106: (-158, -90, -44)})
    m.rows[3][(37-1)*8:37*8] = tactical.PACK.pack(-158*16, -90*16, -44*16, 3, 0)
    rows = [message(1, "2.11", 3, t=36, rotation=(0, 0, 0, 1)),
            message(2, "2.12", 3, t=36, rotation=(0, 0, 0, 1), actor=222)]
    book = Ledger(m, {}).collect(rows)
    move = book.events[book.links[1][0]]
    assert move["quality"] == "inferred" and move["detail"]["endpoint_only"]
    assert "displacement" not in move["detail"]


def test_voice_pair_catalog_and_cage_hit():
    index = event_index._voice_index()
    assert len(index) == 3710 and sum(len(x[3]) for x in index.values()) == 55691
    assert event_index.voice_label(0x16A9, 0x18072)[:2] == ("轨道射线", "graph")
    m = match()
    m.entities.records = [Entity(67, 0x478F, 2, 2, None, None, False, 87)]
    row = message(1, "2.3", 3, actor=67, actor_p=None, actor_m=0x478F, flags=9, value=23.25)
    book = Ledger(m, {}).collect([row])
    obj = book.events[book.links[1][0]]
    assert obj["kind"] == "object_damage" and obj["label"] == "笼中斗"
    assert obj["detail"]["owner"] == 2 and not book.issues


@pytest.mark.parametrize("tag,value,duration", [
    (0x8039, 0x40E00000, 7), (0x803D, 0x41000000, 8),
    (0x8910, 0x41000000, 8), (0x8B10, 0x40E00000, 7)
])
def test_block_variants_are_hero_specific_and_not_wall_voices(tag, value, duration):
    raw = signals.bits(tag) + signals.bits(value, 32)
    assert list(signals.timers(raw, "末日铁拳", False)) == [("悍猛格挡", duration, duration, -1)]
    assert not list(signals.timers(raw, "美", False))
    assert event_index.voice_label(0x11BF, 0x13F55)[:2] == ("悍猛格挡反馈", "cue")
    assert event_index.voice_label(0x11BE, 0x13F5E)[:2] == ("拳套充能反馈", "cue")
    assert event_index.voice_label(0x9BE, 0xAAF0)[:2] == ("鼓舞士气反馈", "cue")


def test_selected_hero_gap_must_end_on_same_hero_and_obey_clear_and_round():
    def resolve(hero, clear=False, boundary=False):
        m = match()
        m.rows[2][10*8:80*8] = bytes(70*8)
        if boundary:
            m.record["rounds"] = [[1, 50], [51, 1000]]
        rows = [message(1, "2.19", 2, t=10, hero_guid="01", new_hero=hero)]
        if clear:
            rows.append(message(2, "2.19", 2, t=55, hero_guid="0", new_hero=None))
        return Ledger(m, {}).collect(rows)
    b = resolve("卡西迪")
    assert b.at(2, 65) == "卡西迪" and b.gap_heroes[2, 65] == ("卡西迪", 1, 81)
    assert not resolve("天使").at(2, 65)
    assert not resolve("卡西迪", clear=True).at(2, 65)
    assert not resolve("卡西迪", boundary=True).at(2, 65)


def test_two_selections_before_keyframe_only_attach_matching_speaker():
    m = match()
    m.rows[2][10*8:80*8] = bytes(70*8)
    rows = [message(1, "2.19", 2, t=10, hero_guid="01a2", new_hero="莫伊拉"),
            message(2, "2.9", 2, t=10, rotation=(0, 0, 0, 1)),
            message(3, "3.0", 2, t=20, actor=41, actor_m=0x1C46, other_p=2,
                    words=[0, 0, 0, 0x2B, 0, 0x1352E]),
            message(4, "2.19", 2, t=30, hero_guid="0042", new_hero="卡西迪"),
            message(5, "3.0", 2, t=40, actor=41, actor_m=0x1C46, other_p=2,
                    words=[0, 0, 0, 0x2B, 0, 0x1352E])]
    b = Ledger(m, {}).collect(rows)
    x = SimpleNamespace(match=m)
    def at(idx):
        return event_export._event(b.events[b.links[idx][0]], x, b)[7]
    assert [at(idx) for idx in range(1, 6)] == ["莫伊拉"]*3+["卡西迪"]*2
    assert b.events[b.links[3][0]]["detail"]["selection"] == b.links[1][0]
    assert "speaker_hero" not in b.events[b.links[5][0]]["detail"]
    assert not b.at(2, 20)  # no model to fill this entire life from a cue



def test_matching_swap_overrides_stale_slot_only_for_confirmed_actor():
    m = match()
    m.rows[3][(35-1)*8:37*8] = bytes(24)
    m.entities.records = [Entity(105, 0x26F2, 5, 2, None, None, False, 150),
                          Entity(106, 0x272D, 5, 2, None, None, False, 150)]
    m.entities.pads.update({105: (30, 11, 19), 106: (10, 14, 17)})
    m.entities.actor_ids[222] = 3
    m.entities.early_points[222] = {t: SimpleNamespace(xyz=xyz) for t, xyz in
                                    [(20, (32, 11, 19)), (35, (31, 11, 19)),
                                     (36, (10, 14, 17)), (37, (9, 14, 17))]}
    rows = [message(1, "2.19", 3, t=20, new_hero="布丽吉塔", hero_guid="0195"),
            message(2, "2.11", 3, t=36, rotation=(0, 0, 0, 1)),
            message(3, "2.12", 3, t=36, rotation=(0, 0, 0, 1), actor=222, actor_m=0x1B1B)]
    rows[1]["h"] = "禅雅塔"
    book = Ledger(m, {}).collect(rows)
    move = book.events[book.links[2][0]]
    assert move["label"] == "传送面板" and move["detail"]["selection"] == book.links[1][0]
    rows[0]["t"] = 19
    book = Ledger(m, {}).collect(rows)
    assert book.events[book.links[2][0]]["quality"] == "partial"


def test_ashe_effect_needs_actual_projectile_and_remains_distinct_from_dynamite():
    m = match()
    m.signals.add(3, "a", 2, None, "艾什投掷物", None, "发射节点与弹体类型")
    source = message(1, "action", 2, stamp=3, codes=[61, 1, 1, 0, 1, 100], related=[755], xyz=[0, 1, 0])
    source["o"] = 0x251C
    obj = message(2, "object", None, t=4, oid=755, state_tick=4, mode=2, xyz=[0, 1, 0])
    obj["o"] = 0x6296
    book = Ledger(m, {}).collect([source, obj])
    shot = book.events[book.links[1][0]]
    assert shot["kind"] == "weapon_effect" and not shot["detail"]["named_skill"]
    assert shot["label"] == "瑰丽铅玫 · 武器特效"
    assert shot["detail"]["observed_entities_003"] == ["6296"]
    assert book.events[book.links[2][0]]["detail"]["launch"] == shot["id"]
    obj["o"] = 0x2533
    book = Ledger(m, {}).collect([source, obj])
    assert book.events[book.links[1][0]]["quality"] == "partial"

