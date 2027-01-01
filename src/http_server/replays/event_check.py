"""Check an event export directly against local source bytes, independently
of event labels. No dependence on the gameplay decoder or network services.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from .events import parse_events
from .format import HEADER, MAX_JSON, check_part, parse_manifest, parts, records, require, unpack_chunk


def verify_bits(payload, start, width, raw):
    """Extract little-endian bits even when a field spans unaligned bytes."""
    require(0 <= start and 0 < width and start+width <= len(payload)*8, "消息越过帧体边界")
    data = payload[start//8:(start+width+7)//8]
    value = (int.from_bytes(data, "little") >> (start % 8)) & ((1 << width)-1)
    require(value.to_bytes((width+7)//8, "little") == raw, "消息与源分段位串不符")


def _verify(db, path):
    with path.open("rb") as handle:
        body = handle.read(MAX_JSON+1)
    doc, loc = parse_manifest(body)
    summary = json.loads(db.execute("SELECT value FROM metadata WHERE key='summary'").fetchone()[0])
    require(summary["instance"] == loc.key and summary["manifest_sha256"] == hashlib.sha256(body).hexdigest(),
            "归档与事件包不是同一份清单")

    def segment(chunk):
        with (path.parent / chunk["hash"]).open("rb") as handle:
            data = handle.read(chunk["size"]+1)
        check_part(data, chunk)
        return unpack_chunk(data, "zstd")[0]

    stats = dict(signals=0, timeline=0, records=0, signal_bits=0)
    pending = iter(db.execute("""
        SELECT part,byte_offset,tick,seq,keyframe,entry_no,bit_offset,bit_length,raw
        FROM signals ORDER BY id
    """))
    row = next(pending, None)
    for index, chunk in enumerate(parts(doc, 1)):
        data = memoryview(segment(chunk))
        for r in records(data):
            stats["records"] += 1
            start = r["offset"] + HEADER.size
            payload = data[start:start+r["size"]]
            last = 0
            while row and row[:2] == (index, r["offset"]):
                _, _, tick, seq, key, entry, pos, bits, raw = row
                require((tick, seq, key) == (r["field04"], r["sequence"], r["keyframe"]),
                        "帧号、序号或关键帧标记不一致")
                require(0 <= entry < r["entry_count"] and pos >= last, "消息重叠或对象序号无效")
                verify_bits(payload, pos, bits, raw)
                stats["signals"] += 1
                stats["signal_bits"] += bits
                last = pos+bits
                row = next(pending, None)
    require(row is None and stats["signals"] == summary["signals"], "存在无来源的主通道消息")
    require(stats["records"] == summary["frames"]["records"], "主通道帧总数不相符")
    timeline = bytearray()
    for chunk in parts(doc, 5):
        timeline.extend(segment(chunk))
        require(len(timeline) <= 16*1024**2, "事件通道过长")
    _, markers = parse_events(bytes(timeline))
    rows = db.execute("""
        SELECT t.id,t.tick,t.marker,t.byte_offset,t.raw,e.timeline_id
        FROM timeline t JOIN events e ON t.event_id=e.id ORDER BY t.id
    """)
    for i, (r, m) in enumerate(zip(rows, markers, strict=True), 1):
        tick, off = m["tick"], m["byte_offset"]
        end = markers[i]["byte_offset"] if i < len(markers) else len(timeline)
        require(r == (i, tick, m["event_id"], off, timeline[off:end], i), "时间轴记录与源分段不符")
        stats["timeline"] += 1
    require(stats["timeline"] == summary["timeline"], "时间轴关联不完整")
    require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "关联外键不存在")
    return stats


def verify(archive, database):
    path = Path(archive)
    if path.is_dir():
        path = path / "manifest.json"
    url = Path(database).resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as db:
        return _verify(db, path)

