"""Strict, byte-aligned reader for observed build 156318 channel 5.

Names are match-local display names. Event parameters use observed wire
order; no interpretation of account identifiers or encrypted transports.
"""
from __future__ import annotations

import struct

from .format import require

# 01B0.114 is the timeline enum. The packed low 16 bits select an
# identifier. 01B5.114 defines the nested pickup variant. See verify_labels.py.
PAIR = 0x01B0D179
ULTIMATE = 0x01B06864
PICKUP = 0x01B016D1
START = 0x01B0D06A
OVERTIME = 0x01B0D85A
END = 0x01B0D06B
POTG = 0x01B065C4
LABELS = {
    START: ("start", "开始"), END: ("end", "结束"), OVERTIME: ("overtime", "加时"),
    ULTIMATE: ("ultimate", "终极技能"), POTG: ("play_of_the_game", "全场最佳"),
    0x01B0D178: ("death", "阵亡"), 0x01B0D9FD: ("level_up", "升级"),
    0x01B0D9C4: ("tower_destroyed", "塔楼摧毁"), 0x01B0722C: ("checkpoint", "检查点"),
    0x01B06FAB: ("capture", "占领目标点"), 0x01B0DB26: ("control_robot", "控制机器人"),
    0x01B0DB27: ("control_payload", "控制运载目标"),
    0x01B500C7: ("health_pack", "拾取急救包"), 0x01B56864: ("charge_pack", "拾取充能包"),
    0x01B5D17A: ("badge", "徽章")
}


class Cursor:
    def __init__(self, raw):
        self.raw = raw
        self.off = 0

    def take(self, size):
        start = self.off
        self.off += size
        require(self.off <= len(self.raw), f"通道 5 在 {start} 字节处截断")
        return self.raw[start:self.off]

    def number(self, size):
        return int.from_bytes(self.take(size), "little")

    def cstring(self):
        end = self.raw.find(b"\0", self.off, self.off + 256)
        require(end > self.off, "昵称为空或缺少终止符")
        name = self.take(end - self.off + 1)[:-1].decode("utf-8")
        require(name.isprintable(), "昵称包含控制字符")
        return name

    def value(self):
        offset = self.off
        kind = self.number(1)
        if kind == 0xff:
            return None
        if kind == 2:
            return self.number(1)
        if kind == 4:
            return self.number(8)
        if kind == 0x0d:
            n = self.number(1)
            require(n <= 64, "事件参数过多")
            result = {}
            for _ in range(n):
                tag = self.number(1)
                if tag == 0xff:
                    key = None
                elif tag == 2:
                    key = self.take(2).hex()
                else:
                    raise ValueError(f"通道 5 未支持的参数标记 {tag:#x}，偏移 {self.off-1}")
                value_type = self.number(1)
                require(value_type in (2, 4), f"通道 5 未支持的值类型 {value_type:#x}")
                val = self.number(1 if value_type == 2 else 8)
                if key is not None:
                    require(key not in result, "事件参数键重复")
                    result[key] = val
                else:
                    require(not val, "通道 5 缺键的参数有非零值")
            return result
        raise ValueError(f"通道 5 未支持的记录类型 {kind:#x}，偏移 {offset}")


def parse_events(raw):
    cur = Cursor(raw)
    names = {}
    count = cur.number(4)
    require(count <= 512, "通道 5 名单超限")
    for _ in range(count):
        index = cur.number(4)
        require(index not in names, "名单中有重复的局内编号")
        names[index] = cur.cstring()
    count = cur.number(4)
    require(count <= 100000, "通道 5 事件数量超限")
    events = []
    for _ in range(count):
        start = cur.off
        tick, event = struct.unpack("<IQ", cur.take(12))
        params = cur.value()
        label, name = LABELS.get(event, ("raw", "未识别"))
        source = target = player = None
        if event == PAIR and isinstance(params, dict):
            source, target = params.get("4188"), params.get("4218")
            require(source in names and target in names, "事件引用了名单外的玩家")
            label, name = "death_candidate", "死亡关联事件（推定）"
        elif event in (ULTIMATE, PICKUP, POTG) and isinstance(params, dict):
            player = params.get("4c6b")
            require(player in names, "单人事件缺少局内编号")
            if event == PICKUP:
                nested = params.get("56d1", 0)
                label, name = "player_marker", "单人标记"
                if nested >> 16 == 0x1b5:
                    label, name = LABELS.get(nested, (label, name))
        events.append(dict(tick=tick, event_id=f"0x{event:08X}", kind=label, label=name,
                           source=source, target=target, player=player,
                           params=params, byte_offset=start))
    require(cur.off == len(raw), f"通道 5 剩余 {len(raw)-cur.off} 字节")
    return names, events
