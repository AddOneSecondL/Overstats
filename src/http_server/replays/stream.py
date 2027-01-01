"""Bit-level event streams in local build 156318 replay files. Fail closed on new branches."""
from . import motion as m

# zhCN STUHero resource index -> gameplay entity, build 156318.
HERO_MODEL = dict(tuple(int(v, 16) for v in pair.split("/")) for pair in """
2/22 3/1 4/E4 5/141 6/28B6 7/24 8/32 9/1C0 A/1C 15/1FD 16/26F0 20/216 29/225
40/28F 42/2A3 65/380 68/3BF 6E/3CF 79/3FC 7A/40A DD/8BA 12E/121C 12F/1235
13B/1424 13E/1498 195/1B1B 1A2/1C46 1CA/200B 1EC/2280 200/251C 206/2593
221/29A6 231/3A46 236/2A84 23B/2AB1 28D/3409 291/35AF 30A/44FA 31C/481D
32A/4A40 32B/4A69 362/5089 365/5106 3C3/5C53 472/60B8 4C4/662B 4D2/6681
4D8/66FA 4DD/67CC 4E3/68D4 516/6AB1 52C/6C15 542/6D8C 570/71A0 57F/7380
""".split())


def raw(b, start):
    width = b.p - start
    return dict(bit_offset=start, bit_length=width,
                raw_hex=int(b.data[start:b.p][::-1], 2).to_bytes((width+7)//8, "little").hex())


def obj_delta(b):
    """Object branch after action array. Preserve deltas, never fill in absent state."""
    start = b.p
    base, step = b.v(), b.v()
    info = dict(tag="object", reference=base, step=step, state_tick=(base+step) & m.MASK)
    mode, flag = b.g(), b.g()
    info.update(mode=mode, flag=flag)
    if mode:
        info["submode"] = b.g(2)
    info["xyz"] = b.vec()
    if not mode and b.g():
        info["vector"] = b.vec()

    def short(n=32):
        return b.g(4 if b.g() else 8 if b.g() else n)

    def array(name, read):
        if b.g():
            reset = b.g()
            rows = []
            while b.g():
                rows.append(read())
            info[name] = dict(reset=reset, rows=rows)

    if b.g():
        info["word"] = b.g(32)
    for key in ("index1", "index2"):
        if b.g():
            info[key] = short()
    array("points", lambda: (b.g(), b.obj(), b.vec()))
    array("objects", b.obj)
    array("pairs", lambda: (b.obj(), b.v()))
    if b.g():
        info["index3"] = short()
    if flag and b.g():
        info["word2"] = b.g(32 if b.g() else 16)
    array("vectors", lambda: (b.obj(), short(16), short(16), b.vec()) if b.g() else None)
    if b.g():
        if b.g() and b.g():
            info["object1"] = b.obj()
        if b.g():
            info["index4"] = short()
        if b.g():
            info["word3"] = b.g(32)
    if b.g():
        info["pair"] = (b.obj(), b.obj())
    if b.g():
        info["timed_object"] = (b.obj(), b.v())
    if b.g():
        info["timed_words"] = (b.g(32), b.g(32), b.v())
    info["flag2"] = b.g()
    if b.g():
        if b.g():
            info["index5"] = short()
        if b.g():
            if b.g():
                info["word4"] = b.g(32 if b.g() else 16)
            if b.g():
                info["counter1"] = b.v()
            if b.g() and b.g():
                info["object2"] = b.obj()
            if b.g() and b.g():
                info["counter2"] = b.v()
            if b.g() and b.g():
                info["vector2"] = b.vec()
            if b.g():
                info["packed"] = (b.g(16), b.g(16))
    return dict(info, **raw(b, start))


def point(b):
    """Observed 22-bit components. The second bit is constant, not part of the magnitude."""
    result = []
    for _ in range(3):
        prefix = b.g(2)
        if prefix not in (2, 3):
            raise m.Stop("unsupported point component")
        result.append((1 if prefix == 3 else -1) * b.g(20) / 256)
    return tuple(result)


def message(b, tag):
    start = b.p - 16
    info = dict(tag="%d.%d" % tag)
    if tag == (2, 0):
        info.update(flag=b.g(), actor=b.obj(), slot=b.obj(), other=b.obj())
        body_start = b.p
        for name in ("axis_a", "vector_a", "point_source", "axis_b", "point_target", "point_extra"):
            if b.g():
                info[name] = b.g(48) if name.startswith("axis") else point(b)
        info["layout"] = b.p - body_start + 189
        info["fields_a"] = b.g(35)
        info["embedded_tick"] = b.g(32)
        info["fields_b"] = b.g(48)
        marker = b.g(74)
        # Two observed variants before the same resource array. Keep the
        # additional five bits explicit. Other signatures remain unsupported.
        if marker == 0x16:
            if b.g(5) != 0x18:
                raise m.Stop("unsupported extended 2.0 layout")
            info.update(layout=info["layout"] + 5, extended_marker=marker)
        elif marker != 3 << 72:
            raise m.Stop("unsupported 2.0 layout")
        info["resources"] = [b.g(32) for _ in range(b.g(8))]
        info["tail"] = b.g()
    elif tag == (2, 1):
        info.update(flags=b.g(6), point=point(b), packed_axis=b.g(49),
                    factors=[b.flt() for _ in range(5)], tail_words=[b.g(16) for _ in range(7)])
    elif tag in ((2, 3), (2, 5)):
        info.update(actor=b.g(32), value=b.flt(), flags=b.g(8), embedded_tick=b.g(32))
    elif tag == (2, 7):
        info.update(flags=b.g(8), slot=b.g(32))
    elif tag == (2, 8):
        info.update(model_guid=f"{b.g(64):016x}", other=b.g(32), target=b.g(32), flags=b.g(2))
        info["rows"] = [dict(slot=b.g(32), victim=b.g(32), value=b.flt(), ratio=b.flt())
                        for _ in range(b.g(8))]
        info["suffix"] = b.g(9)
    elif tag in ((2, 9), (2, 11), (2, 12)):
        info["rotation"] = tuple(b.flt() for _ in range(4))
        if tag == (2, 12):
            info["actor"] = b.g(32)
    elif tag == (2, 19):
        guid = b.g(64)
        model = HERO_MODEL.get(guid & m.MASK) if guid >> 32 == 0x02e00000 else None
        info.update(hero_guid=f"{guid:016x}", new_hero=m.HEROES.get(model))
    elif tag in ((3, 0), (3, 1)):
        info["words"] = [b.g(32) for _ in range(10)]
        w = info["words"]
        info.update(actor=w[0], other=w[2], resource1=f"{w[4]:08x}{w[3]:08x}",
                    resource2=f"{w[6]:08x}{w[5]:08x}")
        # 160 observations across 16 records. The additional bits have a
        # consistent boundary, but their meaning is unknown. Preserve verbatim.
        if tag == (3, 1):
            info["extra_282_hex"] = b.g(282).to_bytes(36, "little").hex()
    else:
        raise m.Stop("unsupported message %s" % info["tag"])
    return dict(info, **raw(b, start))


def action_list(b):
    start = b.p
    for stamp, subtype, code, xyz, related, view_word in m.actions(b, with_view=True):
        yield dict(tag="action", stamp=stamp, subtype=subtype, codes=code,
                   xyz=xyz, related=related, view_word=view_word, **raw(b, start))
        start = b.p


def decode_entry(b):
    return m.entry(b, message_reader=message, object_reader=obj_delta, action_reader=action_list)


def decode_record(data, row):
    (status, entries, start), _ = m.prefix(data, row, decode_entry)
    if status != "ok" or len(entries) != row["entry_count"]:
        raise m.Invalid(f"tick {row['field04']} item {len(entries)}: {status}")
    if any(e.frame is not None and e.frame + e.gap != row["sequence"] for e in entries):
        raise m.Invalid(f"tick {row['field04']}: inconsistent frame")
    return entries, len(data) - (entries[-1].end if entries else start)
