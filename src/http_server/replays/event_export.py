"""Offline build 156318 archive -> auditable, match-local gameplay events.

Only chunk files from an existing manifest are opened. No Battle.net or CDN
connection, no login, and no strings from the channel 5 name table in the DB.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from . import importer, motion, stream, tactical
from .events import parse_events
from .format import (MAX_JSON, Locator, check_part, parse_manifest, parts,
                     require, unpack_chunk)
from .ledger import Ledger, wire_rows


@dataclass
class Extraction:
    location: Locator
    digest: str
    manifest: dict
    match: tactical.Match
    hud: dict
    timeline: bytes
    wire: list

    def join(self):
        return Ledger(self.match, self.hud).collect(self.wire)


def read_archive(path):
    """Validate ALL compressed chunks, then strictly parse channels 1 and 5."""
    path = Path(path)
    if path.is_dir():
        path = path / "manifest.json"
    with path.open("rb") as src:
        data = src.read(MAX_JSON+1)
    doc, loc = parse_manifest(data)
    require(loc.build == importer.BUILD and doc["header"]["tickMS"] == 16,
            "事件索引只适用于 156318 版本的 16 毫秒回放")
    files = {}
    for chunk in parts(doc):
        key = chunk["hash"]
        if key not in files:
            with (path.parent / key).open("rb") as src:
                files[key] = src.read(chunk["size"]+1)
        check_part(files[key], chunk)
    aux = bytearray()
    for part in parts(doc, 5):
        aux.extend(unpack_chunk(files[part["hash"]], "zstd", limit=16*1024**2-len(aux))[0])
    require(aux, "没有通道 5，无法校验玩家和时间轴")
    timeline = bytes(aux)
    names, markers = parse_events(timeline)
    # Reuse the same map, objective, roster, round and frame validation as the
    # importer. Restore full parameters and byte offsets for cross-checking.
    record = importer.parse_match(doc, files, lambda *_: None)
    require(record["players"] == names and len(record["events"]) == len(markers),
            "时间轴解析不一致")
    record["events"] = markers
    match = tactical.Match(record)
    wire = []
    for part, chunk in enumerate(parts(doc, 1)):
        raw = unpack_chunk(files[chunk["hash"]], "zstd")[0]
        for frame, bits in motion.payloads(raw):
            entries, unused = stream.decode_record(bits, frame)
            if unused:
                match.counts["records_with_tail"] += 1
                match.counts["max_tail_bits"] = max(match.counts["max_tail_bits"], unused)
            match.frame(frame, bits, entries)
            for row in wire_rows(match, frame, part, entries):
                row["id"] = len(wire)+1
                wire.append(row)
    rounds = record.get("rounds") or [[match.start, match.end]]
    hud = match.finish_signals(rounds)
    return Extraction(loc, hashlib.sha256(data).hexdigest(), doc, match, hud, timeline, wire)


_SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA user_version=1;
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE players(player INTEGER PRIMARY KEY, team TEXT);
CREATE TABLE events(
 id INTEGER PRIMARY KEY, tick INTEGER NOT NULL, ms INTEGER NOT NULL, round_no INTEGER,
 kind TEXT NOT NULL, label TEXT NOT NULL, player INTEGER, hero TEXT, target INTEGER, target_hero TEXT,
 amount REAL, quality TEXT NOT NULL, actor INTEGER, tactical_id INTEGER UNIQUE,
 timeline_id INTEGER UNIQUE, end_tick INTEGER, detail TEXT NOT NULL);
CREATE TABLE signals(
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id), role TEXT NOT NULL,
 tag TEXT NOT NULL, tick INTEGER NOT NULL, seq INTEGER NOT NULL, part INTEGER NOT NULL,
 byte_offset INTEGER NOT NULL, entry_no INTEGER NOT NULL, bit_offset INTEGER NOT NULL,
 bit_length INTEGER NOT NULL, oid INTEGER NOT NULL, player INTEGER, hero TEXT, model INTEGER,
 keyframe INTEGER NOT NULL, raw BLOB NOT NULL, fields TEXT NOT NULL,
 CHECK(length(raw)=(bit_length+7)/8));
CREATE TABLE timeline(
 id INTEGER PRIMARY KEY, event_id INTEGER UNIQUE NOT NULL REFERENCES events(id),
 tick INTEGER NOT NULL, marker TEXT NOT NULL, kind TEXT NOT NULL,
 source INTEGER, target INTEGER, player INTEGER, byte_offset INTEGER NOT NULL,
 raw BLOB NOT NULL, params TEXT NOT NULL);
CREATE TABLE health(
 player INTEGER NOT NULL, tick INTEGER NOT NULL, hp REAL, max_hp REAL,
 sample TEXT NOT NULL, actor INTEGER);
CREATE TABLE charge(
 player INTEGER NOT NULL, tick INTEGER NOT NULL, hero TEXT,
 percent INTEGER, points REAL);
CREATE TABLE entities(
 actor INTEGER NOT NULL, model INTEGER NOT NULL, label TEXT NOT NULL, owner INTEGER,
 recipient INTEGER, attached INTEGER, first_tick INTEGER NOT NULL, end_tick INTEGER,
 already_present INTEGER NOT NULL, hits INTEGER NOT NULL, reported REAL NOT NULL, last_hit INTEGER);
CREATE TABLE tracks(player INTEGER PRIMARY KEY, packed_xyz BLOB NOT NULL);
"""
_INDEXES = """
CREATE INDEX event_ticks ON events(tick,id);
CREATE INDEX event_kinds ON events(kind,tick);
CREATE INDEX event_players ON events(player,tick);
CREATE INDEX event_targets ON events(target,tick);
CREATE INDEX event_actors ON events(actor,tick) WHERE actor IS NOT NULL;
CREATE INDEX signal_events ON signals(event_id);
CREATE INDEX signal_actors ON signals(oid,tick);
CREATE INDEX signal_tags ON signals(tag,tick);
CREATE INDEX hit_actors ON entities(actor);
CREATE INDEX hp_ticks ON health(player,tick);
CREATE INDEX charge_ticks ON charge(player,tick);
"""
_FIXED = frozenset(("id", "t", "s", "part", "offset", "entry", "oid", "p", "h", "o", "k",
                    "tag", "bit_offset", "bit_length", "raw_hex"))


def _json(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _event(row, extraction, joined):
    t, p, q = row["tick"], row["p"], row["q"]
    match = extraction.match
    n = next((i for i, (a, b) in enumerate(match.record.get("rounds", ()), 1) if a <= t <= b), None)
    hero = joined.at(p, t)
    if row["kind"] == "hero_selection" and row["quality"] == "recorded":
        hero = row["label"]
    if row["kind"] == "spawn_reset":
        hero = row["detail"].get("selected") or hero
    if row["kind"] == "voice" and (not hero or row["detail"].get("selection")):
        hero = row["detail"].get("speaker_hero") or hero
    if not hero and row["kind"] == "entity_snapshot":
        hero = row["detail"].get("owner_hero")
    if not hero and row["kind"] == "relocation" and row["detail"].get("position_source") == "creation_delta":
        hero = row["detail"]["reference_hero"]
    if row["kind"] == "duplicate":
        hero = "回声"
    if row["kind"] == "perk":
        hero = row["detail"].get("hero") or hero
    if not hero and row["kind"] in ("damage", "contact", "device_damage", "object_state", "object_snapshot"):
        hero = row["detail"].get("firing_hero")
    if row["kind"] in ("volley", "volley_snapshot") and row["detail"].get("actor_source"):
        hero = row["detail"]["firing_hero"]
    return (row["id"], t, (t-match.start)*16, n, row["kind"], row["label"], p,
            hero, q, joined.at(q, t), row["amount"], row["quality"], row["actor"],
            row["tactical"], row["timeline"], row["end"], _json(row["detail"]))


def _signal(r, joined):
    extra = {k: v for k, v in r.items() if k not in _FIXED}
    return (r["id"], *joined.links[r["id"]], r["tag"], r["t"], r["s"], r["part"], r["offset"],
            r["entry"], r["bit_offset"], r["bit_length"], r["oid"], r["p"], r["h"], r["o"],
            r["k"], bytes.fromhex(r["raw_hex"]), _json(extra))


def _timeline(extraction, joined):
    marks = extraction.match.record["events"]
    lookup = {e["timeline"]: e["id"] for e in joined.events.values() if e["timeline"] is not None}
    require(len(lookup) == len(marks), "通道 5 关联不完整")
    for i, r in enumerate(marks, 1):
        start = r["byte_offset"]
        end = marks[i]["byte_offset"] if i < len(marks) else len(extraction.timeline)
        yield (i, lookup[i], r["tick"], r["event_id"], r["kind"], r["source"], r["target"], r["player"],
               start, extraction.timeline[start:end], _json(r["params"]))


def describe(extraction, joined):
    m = extraction.match
    return dict(schema=1, build=extraction.location.build, instance=extraction.location.key,
                manifest_sha256=extraction.digest, map_id=m.record["map_id"], map=m.record["map"],
                mode_id=m.record["mode_id"], start=m.start, end=m.end, tick_ms=16,
                rounds=m.record.get("rounds", []), frames=dict(m.counts), warnings=m.record["warnings"],
                events=len(joined.events), signals=len(extraction.wire), timeline=len(m.record["events"]),
                tactical=len(m.signals.events), entities=len(m.entities.records),
                health=sum(map(len, m.signals.hp.values())),
                charge=sum(map(len, extraction.hud["charge"].values())),
                kinds=dict(Counter(e["kind"] for e in joined.events.values())),
                quality=dict(Counter(e["quality"] for e in joined.events.values())),
                tags=dict(Counter(r["tag"] for r in extraction.wire)),
                roles=dict(Counter(x[1] for x in joined.links.values())), issues=dict(joined.issues))


def _populate(db, extraction, joined):
    import zlib

    m, hud = extraction.match, extraction.hud
    summary = describe(extraction, joined)
    require(summary["signals"] == len(joined.links), "存在未关联的原始消息")
    require(summary["tactical"] == sum(e["tactical"] is not None for e in joined.events.values()),
            "战术事件关联不完整")
    meta = dict(summary=summary, roster=m.roster, heroes=m.heroes, origin=m.origin,
                scale=m.scale, thresholds=hud["thresholds"], shields=hud["shields"],
                objective={k: v for k, v in m.record.items() if k not in ("events", "players")},
                channels=extraction.manifest["channels"])
    db.executescript(_SCHEMA)
    with db:
        db.executemany("INSERT INTO metadata VALUES (?,?)", ((k, _json(v)) for k, v in meta.items()))
        db.executemany("INSERT INTO players VALUES (?,?)", ((p, m.teams.get(p)) for p in sorted(m.rows)))
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (_event(e, extraction, joined) for e in joined.events.values()))
        db.executemany("INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (_signal(r, joined) for r in extraction.wire))
        db.executemany("INSERT INTO timeline VALUES (?,?,?,?,?,?,?,?,?,?,?)", _timeline(extraction, joined))
        db.executemany("INSERT INTO entities VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       ((a.oid, a.model, a.skill, a.owner, a.recipient, a.attached, a.start, a.end,
                         a.snapshot, a.count, a.amount, a.last) for a in m.entities.records))
        db.executemany("INSERT INTO health VALUES (?,?,?,?,?,?)",
                       ((p, *v) for p, samples in m.signals.hp.items() for v in samples))
        db.executemany("INSERT INTO charge VALUES (?,?,?,?,?)",
                       ((p, *v) for p, samples in hud["charge"].items() for v in samples))
        db.executemany("INSERT INTO tracks VALUES (?,?)",
                       ((p, zlib.compress(buf, level=3)) for p, buf in m.rows.items()))
    db.executescript(_INDEXES)
    require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite 数据库完整性校验失败")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(), "消息关联校验失败")
    for name in ("events", "signals", "timeline", "health", "charge", "entities"):
        count = db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        require(count == summary[name], f"{name} 写入条数不一致")
    return summary


def save(extraction, folder, *, replace=False, verify_from=None):
    """Only publish a complete, checked database. No edits to the source."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (extraction.location.key + ".sqlite")
    if not replace and target.exists():
        raise FileExistsError(f"已存在 {target}，请改用空目录或指定 --replace")
    joined = extraction.join()
    with tempfile.TemporaryDirectory(dir=folder, prefix=".event-") as stage:
        temp = Path(stage) / target.name
        with closing(sqlite3.connect(temp)) as db:
            summary = _populate(db, extraction, joined)
        if verify_from is not None:
            from .event_check import verify

            summary["verified"] = verify(verify_from, temp)
        if replace:
            os.replace(temp, target)
        else:
            # Same filesystem. A concurrent export cannot replace an existing DB.
            os.link(temp, target)
    return summary


def _export_one(job):
    path, folder, replace = job
    return save(read_archive(path), folder, replace=replace, verify_from=path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线提取 156318 回放事件。每局一个匿名 SQLite 文件。")
    parser.add_argument("archives", type=Path, nargs="+", help="本地归档文件夹或 manifest.json 路径")
    parser.add_argument("-o", "--output", type=Path, required=True, help="输出文件夹")
    parser.add_argument("--replace", action="store_true", help="允许替换同实例的导出文件")
    parser.add_argument("-j", "--jobs", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args(argv)
    jobs = [(p, args.output, args.replace) for p in args.archives]

    def report(results):
        for result in results:
            print(_json(result), flush=True)

    if args.jobs == 1:
        report(map(_export_one, jobs))
    else:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            report(pool.map(_export_one, jobs))


if __name__ == "__main__":
    main()


