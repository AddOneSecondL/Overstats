"""Object stream reader for the 156318 replay format."""
import re
import struct
from dataclasses import dataclass

from .format import HEADER, records

MASK = 0xffffffff
LSB = tuple(f"{n:08b}"[::-1] for n in range(256))


class Invalid(ValueError):
    pass


def bits(i, width):
    return format(i, f"0{width}b")[::-1]


def var(i):
    return ("0" + bits(i, 8) if i < 256 else "10" + bits(i, 16)
            if i < 65536 else "11" + bits(i, 32))


class Reader:
    def __init__(self, data, start=0, end=None):
        self.data = data
        self.p = start
        self.end = len(data) if end is None else end
        if not 0 <= start <= self.end <= len(data):
            raise Invalid("bad bit range")

    def take(self, n):
        start = self.p
        if n < 0 or start + n > self.end:
            raise Invalid("short bit field")
        self.p += n
        return start

    def g(self, n=1):
        at = self.take(n)
        return int(self.data[at:self.p][::-1], 2)

    def block(self, size):
        at = self.take(size)
        return Reader(self.data, at, self.p)

    def v(self, a=8, b=16, c=32):
        return self.g((c if self.g() else b) if self.g() else a)

    def obj(self):
        return 0x80000000 | (self.g(2) << 29) | self.v()

    def flt(self):
        return struct.unpack("<f", struct.pack("<I", self.g(32)))[0]

    def vec(self):
        return self.flt(), self.flt(), self.flt()

    def delta(self):
        if not self.g():
            return None
        return self.g(4 if self.g() else 10 if self.g() else 32)

    def signed(self, widths=(8, 10, 16)):
        if not self.g():
            return 0
        w = next((i for i in widths if self.g()), 32)
        sign = 1 << (w - 1)
        return (self.g(w) ^ sign) - sign


def actions(b, *, with_view=False):
    # 140B09250 -> 141135350. Unknown code meanings are kept numeric.
    stamp = 0
    while b.g():
        stamp = stamp + b.v(4, 8, 32) if stamp else b.v()
        subtype = b.v(4, 8, 32)
        if b.g():
            b.take(32)
        def short():
            return b.v(4, 8, 16)

        if b.g():
            code = (short(), b.obj())
            if b.g():
                b.take(96)
        else:
            code = (short(), short(), b.g(6), short(), 1 if b.g() else short(), short())
        xyz = b.vec()
        view_word = b.g(32)
        if b.g():
            b.take(96)
        related = []
        if b.g():
            count = short()
            if count:
                related.append(b.obj())
            for _ in range(1, count):
                step = 1 if b.g() else (-1 if b.g() else 1) * b.v(4, 8, 32)
                related.append((related[-1] + step) & MASK)
        if b.g():
            b.take(96)
        values = stamp, subtype, code, xyz, related
        yield (*values, view_word) if with_view else values


@dataclass
class Entry:
    oid: int
    start: int
    end: int
    frame: int | None
    gap: int | None
    kind: int
    create: Reader | None
    update: Reader | None
    scalar: int | None
    events: list
    notices: list


class Stop(Invalid):
    pass


def entry(b, *, message_reader=None, object_reader=None, action_reader=actions):
    start = b.p
    oid = b.obj()
    notices = []
    if b.g():
        count = b.g(32)
        if count > (b.end - b.p) // 16:
            raise Invalid("bad message count")
        for _ in range(count):
            tag = b.g(8), b.g(8)
            # Empirical widths, tested against the next entry and record end.
            if message_reader is not None:
                notices.append(message_reader(b, tag))
            elif tag == (2, 3):
                notices.append((tag, b.g(32), b.flt(), b.g(8), b.g(32)))
            elif tag == (3, 0):
                notices.append((tag, *(b.g(32) for _ in range(10))))
            else:
                raise Stop(f"message_{tag[0]}_{tag[1]}")
    frame = gap = None
    if b.g():
        b.take(1)
        frame = b.v(16, 24, 32)
        gap = b.v()
        if b.g():
            b.v(4, 8, 16)
            b.take(1)
        b.take(b.v())
    events = list(action_reader(b)) if b.g() else []
    if b.g():
        if object_reader is None:
            raise Stop("object_3b")
        notices.append(object_reader(b))
    kind = b.g(2)
    create = b.block(b.g(14)) if kind in (1, 2) else None
    update = b.block(b.g(12) - 12) if b.g() else None
    scalar = b.g(16) if b.g() else None
    return Entry(oid, start, b.p, frame, gap, kind, create, update, scalar, events, notices)


def prefix(data, row, decode_entry=entry):
    markers = [m.start() for m in re.finditer(bits(0x1dea, 32), data)]
    if not markers or len(markers) > 16:
        raise Invalid("invalid marker count")
    trials = []
    for mark in markers:
        b = Reader(data, mark + 32)
        items = []
        status = "ok"
        try:
            for _ in range(row["entry_count"]):
                items.append(decode_entry(b))
            if b.end - b.p >= 8:
                status = "trailing"
        except Stop as e:
            status = str(e)
        except Invalid:
            status = "invalid"
        trials.append((status, items, mark + 32))
    # When no branch reaches the end, prefer the observed preamble size.
    # Ambiguous-marker fallbacks are never counted as aligned records.
    good = [trial for trial in trials if trial[0] == "ok"]
    if len(good) > 1:
        raise Invalid("ambiguous marker")
    if len(markers) > 1 and not good:
        # Full 156318 replays can carry a 368-bit extension after the flags.
        # Require the same flags and offset seen in independent single-marker
        # records, plus at least one complete item in that alternative.
        def is_preamble(trial):
            offset = trial[2] - 32
            if row["keyframe"]:
                return offset % 32 == 20 and trial[2] < 1024
            return offset == 6 or (data.startswith("110000") and offset == 374 and bool(trial[1]))
        plausible = [x for x in trials if is_preamble(x)]
        if len(plausible) != 1:
            raise Invalid("ambiguous preamble")
        return plausible[0], len(markers)
    return (good or trials)[0], len(markers)


def resource(b):
    return b.g(12 if b.g() else 20 if b.g() else 32)


def creation(b):
    # 14068EBxx -> 140692050 -> 14068E160. Handle only inline definitions.
    if b.g():
        b.take(32)
        return None, 2 * b.g()
    if b.g():
        cached = b.g()
        b.take(5)
        if cached:
            raise Invalid("requires creation dictionary")
    model = resource(b)
    flags = b.g(12)
    if flags & 1:
        if flags & 64:
            if flags & 512:
                b.take(32 if b.g() else 49)
                b.take(1)
            else:
                b.take(32)
            b.take(8)
        else:
            resource(b)
    if flags & 1024:
        b.take(64)
    if flags & 2048:
        resource(b)
    if flags & 256:
        b.take(8 * b.g(8).bit_count())
    if flags & 8:
        b.take(224)
        if b.g():
            b.take(96)
    elif flags & 4:
        b.take(96)
    return model, flags


def payloads(raw):
    for row in records(raw):
        if not row["size"] or not 0 <= row["entry_count"] <= 8192:
            raise Invalid("unsupported record")
        off = row["offset"] + HEADER.size
        data = "".join(LSB[x] for x in raw[off:off + row["size"]])
        yield row, data


HEROES = {
    0x1: "猎空",
    0x1C: "黑百合",
    0x22: "死神",
    0x24: "莱因哈特",
    0x32: "法老之鹰",
    0xE4: "天使",
    0x141: "半藏",
    0x1C0: "温斯顿",
    0x1FD: "堡垒",
    0x216: "禅雅塔",
    0x225: "源氏",
    0x28F: "路霸",
    0x2A3: "卡西迪",
    0x380: "狂鼠",
    0x3BF: "查莉娅",
    0x3CF: "士兵：76",
    0x3FC: "卢西奥",
    0x40A: "D.Va",
    0x8BA: "美",
    0x121C: "黑影",
    0x1235: "末日铁拳",
    0x1424: "安娜",
    0x1498: "奥丽莎",
    0x1B1B: "布丽吉塔",
    0x1C46: "莫伊拉",
    0x200B: "破坏球",
    0x2280: "索杰恩",
    0x251C: "艾什",
    0x2593: "回声",
    0x26F0: "秩序之光",
    0x28B6: "托比昂",
    0x29A6: "巴蒂斯特",
    0x2A84: "渣客女王",
    0x2AB1: "西格玛",
    0x3409: "拉玛刹",
    0x35AF: "生命之梭",
    0x3A46: "雾子",
    0x44FA: "毛加",
    0x481D: "伊拉锐",
    0x4A40: "弗蕾娅",
    0x4A69: "探奇",
    0x5089: "骇灾",
    0x5106: "朱诺",
    0x5C53: "无漾",
    0x60B8: "斩仇",
    0x662B: "金驭",
    0x6681: "西拉",
    0x66FA: "埃姆雷",
    0x67CC: "安燃",
    0x68D4: "瑞稀",
    0x6AB1: "飞天猫",
    0x6C15: "死怨",
    0x6D8C: "D.Mon",
    0x71A0: "血律",
    0x7380: "哈德逊",
}


@dataclass(frozen=True)
class State:
    mask: int
    xyz: tuple
    tick: int
    alternate: int
    yaw: int = 0
    pitch: int = 0


def motion(b, tick, prev=None):
    # 140F9BD50 through the vector at +70. Later fields intentionally opaque.
    mask = prev.mask if prev else 0
    if b.g():
        for i in range(4):
            if b.g():
                mask ^= b.g(8) << (8 * i)
    coarse = b.g()
    distance = b.delta()
    stamp = tick if distance is None else (tick - distance) & MASK
    # View deltas use the same reference as XYZ, not necessarily tick - 1.
    # 65536 units per turn. Positive pitch looks down, yaw 0 points to +Z.
    pitch = (prev.pitch if prev else 0) + b.signed()
    if not mask & 0x08000000 or mask & 0x06000000:
        raise Invalid("different motion layout")
    alt = stamp
    if b.g():
        alt = prev.alternate if prev else 0
        if b.g():
            if b.g():
                alt = (alt + ((b.g(8) ^ 128) - 128)) & MASK
            else:
                alt = b.g(32)
    for _ in range(2 if alt == stamp else 4):
        if b.g():
            b.take(8)
    yaw = (prev.yaw if prev else 0) + b.signed()
    b.signed()
    b.signed()
    # 140FABAE0 -> 140FAB800. Width tables 144B02DD0 / 144B02DE0.
    base = prev.xyz if prev else (0, 0, 0)
    scale = 256 if coarse else 1024
    xyz = []
    for axis, old in enumerate(base):
        narrow = axis == 1 and coarse and not mask & 0x80000c
        xyz.append(old + b.signed((7 if narrow else 8, 10, 24)) / scale)
    return State(mask, tuple(xyz), stamp, alt, (yaw+32768) % 65536-32768, pitch)


def linked(item):
    # Empirical slot reference, validated independently against the motion
    # object's tick. No BattleTag or account identifier is read.
    b = item.create
    if not b or item.kind != 1:
        return None
    ids = set()
    for pos in range(b.p + 28, min(b.p + 1300, b.end - 95), 8):
        if b.data[pos:pos+32] == b.data[pos+32:pos+64]:
            value = Reader(b.data, pos).g(32)
            third = Reader(b.data, pos + 64).g(32)
            if value >> 29 == 4 and third >> 29 == 4:
                ids.add((value, third))
    return ids.pop() if len(ids) == 1 else None


def initial(item, tick):
    if item.kind != 1 or item.create is None:
        raise Invalid("no creation block")
    b = Reader(item.create.data, item.create.p, item.create.end)
    model, flags = creation(b)
    if not flags & 2:
        raise Invalid("no initial state")
    state = motion(b, MASK)
    if state.tick != tick:
        raise Invalid("creation tick mismatch")
    return state
