"""Manifest, integrity and stream readers shared by local and CDN imports."""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from dataclasses import dataclass


HEADER = struct.Struct("<IIIif")
MAGIC = b"\x28\xb5\x2f\xfd"
# Resource limits for this tool only, not inferred game limits.
MAX_INPUT = 64 * 1024 * 1024
MAX_OUTPUT = 128 * 1024 * 1024


def unpack_chunk(data, encoding="auto", limit=MAX_OUTPUT):
    if encoding not in ("auto", "raw", "zstd"):
        raise ValueError("未知编码")
    if encoding == "auto":
        encoding = "zstd" if data.startswith(MAGIC) else "raw"
    if encoding == "raw":
        if len(data) > limit:
            raise ValueError("原始数据超过检查器上限")
        return data, encoding
    try:
        import zstandard
    except ImportError as exc:
        raise ValueError("读取压缩分段需要 Python 包 zstandard") from exc
    if not data:
        raise ValueError("Zstd 输入为空")
    output = bytearray()
    decoder = None
    try:
        context = zstandard.ZstdDecompressor(max_window_size=MAX_OUTPUT)
        # Feed small pieces and require frame completion, including concatenated frames.
        for pos in range(0, len(data), 512):
            block = data[pos:pos + 512]
            while block:
                if decoder is None:
                    decoder = context.decompressobj()
                decoded = decoder.decompress(block)
                if len(output) + len(decoded) > limit:
                    raise ValueError("解压结果超过检查器上限")
                output.extend(decoded)
                block = decoder.unused_data
                if decoder.eof:
                    decoder = None
                elif block:
                    raise ValueError("Zstd 帧未消费完输入")
    except zstandard.ZstdError as exc:
        raise ValueError(f"Zstd 解压失败，{exc}") from exc
    if decoder is not None:
        raise ValueError("Zstd 帧不完整")
    return output, encoding


def records(raw):
    """Yield metadata only. Offsets refer to decompressed bytes, in input order."""
    offset = 0
    last_sequence = None
    relative_time = 0.0
    started = False
    if not raw:
        raise ValueError("分段为空")
    while offset < len(raw):
        if len(raw) - offset < HEADER.size:
            raise ValueError(f"偏移 {offset} 处的记录头不足 20 字节")
        word, field04, size, count, delta = HEADER.unpack_from(raw, offset)
        sequence = word & 0x7FFFFFFF
        if last_sequence is not None and sequence < last_sequence:
            raise ValueError(f"偏移 {offset} 处的序号回退")
        last_sequence = sequence
        end = offset + HEADER.size + size
        if end > len(raw):
            raise ValueError(f"偏移 {offset} 处的记录体被截断")
        # A zero size takes an early branch before time and keyframe handling.
        if size:
            if not math.isfinite(delta) or not 0 <= delta <= 86400:
                raise ValueError(f"偏移 {offset} 处的时间增量异常")
            if started:
                relative_time += delta
            started = True
        yield dict(offset=offset, sequence=sequence, field04=field04, size=size,
                   entry_count=count if size else None, delta=delta if size else None,
                   relative_time=relative_time, keyframe=bool(size and word & 0x80000000))
        offset = end


MAX_JSON = 4 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024
MAX_PARTS = 4096


def require(ok, text):
    if not ok:
        raise ValueError(text)


def uint(n, maximum=0xFFFFFFFF):
    return type(n) is int and 0 <= n <= maximum


def seconds(v):
    return type(v) in (int, float) and 0 <= v <= 86400 and math.isfinite(v)


@dataclass(frozen=True)
class Locator:
    # The manifest names the FIRST integer seq and the SECOND src.
    seq: int
    src: int
    build: int

    @property
    def relative(self):
        require(uint(self.build, 2**31-1) and self.build and (self.seq or self.src), "无效的实例号或版本")
        shard = f"{self.src & 0xffff:04x}"[::-1]
        return f"/{shard}/{self.build}/{self.key}/manifest.json"

    @property
    def key(self):
        return f"{self.seq:016x}-{self.src:016x}"

    @classmethod
    def from_pair(cls, pair, build):
        require(isinstance(pair, str) and re.fullmatch(r"[a-fA-F0-9]{16}-[a-fA-F0-9]{16}", pair),
                "实例应为顺序与回放路径一致的 16 位十六进制数-16 位十六进制数")
        seq, src = (int(i, 16) for i in pair.split("-"))
        loc = cls(seq, src, build)
        _ = loc.relative
        return loc

    @classmethod
    def from_header(cls, header):
        require(isinstance(header, dict), "缺少清单头")
        obj = header.get("instance_id")
        require(isinstance(obj, dict) and all(uint(obj.get(k)) for k in
                ("seq_hi", "seq_lo", "src_hi", "src_lo")), "清单中的实例号不完整")
        return cls.from_pair(f"{obj['seq_hi']:08x}{obj['seq_lo']:08x}-{obj['src_hi']:08x}{obj['src_lo']:08x}",
                             header.get("build"))


def parse_manifest(data, expected=None):
    require(len(data) <= MAX_JSON, "清单过大")
    doc = json.loads(data)
    require(isinstance(doc, dict) and type(doc.get("version")) is int and doc["version"] == 1
            and doc.get("final") is True, "需要已完成的 v1 回放清单")
    header = doc.get("header")
    loc = Locator.from_header(header)
    require(expected is None or expected == loc, "返回的实例号或版本不匹配")
    require(all(uint(header.get(k)) for k in ("map", "mode", "tickMS")) and
            0 < header["tickMS"] <= 1000, "地图、模式或逻辑帧时长异常")
    channels = doc.get("channels")
    require(isinstance(channels, list) and 0 < len(channels) <= 64, "通道列表异常")
    ids = set()
    total = count = 0
    for channel in channels:
        require(isinstance(channel, dict) and uint(channel.get("channel")) and
                channel["channel"] not in ids, "通道编号异常或重复")
        ids.add(channel["channel"])
        chunks = channel.get("chunks")
        require(isinstance(chunks, list) and chunks, "空通道")
        last = -1
        for ch in chunks:
            require(isinstance(ch, dict) and isinstance(ch.get("hash"), str) and
                    re.fullmatch("[a-f0-9]{64}", ch["hash"]), "分段名称须为 SHA-256 小写十六进制")
            require(uint(ch.get("size"), MAX_INPUT) and ch["size"] > 0 and
                    uint(ch.get("offset"), 2**40), "分段大小或偏移异常")
            require(seconds(ch.get("time")) and seconds(ch.get("end")) and
                    last <= ch["time"] <= ch["end"], "分段时间异常")
            last = ch["time"]
            keys = ch.get("keyframes", [])
            require(isinstance(keys, list) and all(isinstance(k, dict) and uint(k.get("o")) and
                    seconds(k.get("t")) for k in keys), "关键帧索引异常")
            total += ch["size"]
            count += 1
            require(total <= MAX_TOTAL and count <= MAX_PARTS, "归档超过该工具的大小或分段数量上限")
    require(1 in ids, "没有主回放通道")
    return doc, loc


def parts(doc, number=None):
    return [ch for group in doc["channels"] if number is None or group["channel"] == number
            for ch in group["chunks"]]


def check_part(data, ch):
    require(len(data) == ch["size"], "分段长度不匹配")
    require(hashlib.sha256(data).hexdigest() == ch["hash"], "分段校验不通过")
