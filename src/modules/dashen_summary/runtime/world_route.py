"""Approximate map locations in (latitude, longitude), for display only."""
import json
from collections import Counter
from functools import lru_cache
from math import cos, hypot, log2, radians, sin
from pathlib import Path

from PIL import Image, ImageDraw


# Fictional locations use regional anchors. Variants share a single marker.
_GROUPS = [
    (30.66, 104.06, "五行大学 五行大学水学院"),  # 中国成都 · 城市
    (25.74, 32.6, "墓园"),  # 埃及 · 卢克索遗址区域示意，未确认具体遗址
    (29.98, 31.14, "阿努比斯神殿 阿努比斯王座"),  # 埃及吉萨 · 金字塔区域
    (51.51, -0.12, "国王大道 泰晤士区"),  # 英国伦敦 · 城市
    (35.68, 139.69, "花村 花冈 铁坂 霓虹枢纽"),  # 日本东京 · 都市圈示意
    (36.14, -5.35, "监测站：直布罗陀 直布罗陀"),  # 直布罗陀 · 地区
    (7.4, 4.6, "努巴尼"),  # 西非尼日利亚附近 · 虚构城市，区域示意
    (59.94, 30.31, "沃斯卡娅工业区"),  # 俄罗斯圣彼得堡近郊 · 城市
    (34.1, -118.33, "好莱坞"),  # 美国洛杉矶好莱坞 · 街区
    (19.20, -96.14, "多拉多 城堡"),  # 墨西哥东海岸 · 韦拉克鲁斯港示意，城堡俯瞰多拉多湾
    (27.8, 86.7, "尼泊尔 尼泊尔圣所 尼泊尔村庄 尼泊尔圣坛 圣诞节尼泊尔村庄 香巴里寺院"),  # 尼泊尔喜马拉雅山区 · 区域示意
    (35.4, -113.6, "66号公路 火药桶矿井"),  # 美国亚利桑那州 · 66 号公路沿线示意
    (29.56, 106.55, "漓江塔 漓江塔夜市 漓江塔庭院 漓江塔控制中心"),  # 中国现代都市 · 重庆夜景为美术参考，未确认故事城市
    (36.46, 25.38, "伊利奥斯 伊利奥斯深井 伊利奥斯灯塔 伊利奥斯废墟"),  # 希腊爱琴海 · 圣托里尼风格参考
    (48.78, 9.18, "艾兴瓦尔德 阿德勒斯布鲁恩 怪鼠复仇"),  # 德国斯图加特郊外 · 含虚构活动变体
    (30.4, 44.3, "绿洲城 绿洲城中心 绿洲城花园 绿洲城大学"),  # 伊拉克境内阿拉伯沙漠 · 区域示意
    (-22.91, -43.17, "帕拉伊苏 里约热内卢 弗格体育场"),  # 巴西里约热内卢 · 城市
    (-68, -65, "南极半岛 生态监测站：南极洲"),  # 南极半岛 · 区域示意
    (48.70, 9.10, "黑森林"),  # 德国艾兴瓦尔德外围 · 斯图加特附近示意
    (45.9, 6.15, "吉拉德堡"),  # 法国安讷西附近 · 湖区示意
    (-23.7, 133.87, "渣客镇 新渣客城"),  # 澳大利亚中部内陆 · 爱丽斯泉附近示意
    (33.68, -117.83, "暴雪世界"),  # 美国加州尔湾 · 城市
    (14.35, 100.57, "阿育陀耶"),  # 泰国大城 · 城市
    (35.18, 129.08, "釜山 釜山寺院 寺院 釜山城区 釜山体育场 高架车站"),  # 韩国釜山 · 寺院按釜山子图推定
    (43.74, 7.43, "皇家赛道"),  # 摩纳哥蒙特卡洛 · 街区
    (45.44, 12.34, "里阿尔托 塞伦扎"),  # 意大利威尼斯 · 塞伦扎按运河场景估算
    (30.33, 35.44, "佩特拉"),  # 约旦佩特拉 · 遗址
    (48.86, 2.35, "巴黎 拉克瓦广场"),  # 法国巴黎 · 城市
    (23.11, -82.37, "哈瓦那"),  # 古巴哈瓦那 · 城市
    (43.65, -79.38, "新皇后街 多伦多"),  # 加拿大多伦多 · 城市
    (41.89, 12.49, "斗兽场 维多利亚竞技场"),  # 意大利罗马 · 城市
    (40.75, -73.98, "中城"),  # 美国纽约曼哈顿中城 · 街区
    (57.71, 11.97, "哥德堡"),  # 瑞典哥德堡 · 城市
    (43.10, 11.78, "马莱温多"),  # 意大利乡村 · 托斯卡纳小镇美术参考
    (-33.86, 151.21, "悉尼海港竞技场"),  # 澳大利亚悉尼 · 海港
    (26.9, 75.8, "苏拉瓦萨"),  # 印度 · 斋浦尔附近示意，未确认所在邦
    (41.15, -8.61, "埃斯佩兰萨"),  # 葡萄牙 · 波尔图示意，未确认城市
    (-13.5, -71.97, "鲁纳塞彼"),  # 秘鲁安第斯山区 · 库斯科附近示意
    (-13.83, -171.75, "萨摩亚"),  # 萨摩亚 · 阿皮亚附近示意
    (36.14, -5.35, "红杉水坝"),  # 直布罗陀 · 社区地图目录归类，可能仅指地图变体，低置信度
    (64.416, -17.316, "格里姆火山 监测站：格里姆火山"),  # 冰岛格里姆火山 · 现实火山坐标
    (31.63, -8, "阿特利斯"),  # 摩洛哥 · 马拉喀什附近示意，未确认城市
]
LOCATIONS = {name: (lat, lon) for lat, lon, names in _GROUPS for name in names.split()}


def itinerary(names):
    normalized = (name.replace(" - ", "") for name in names)
    return [name if name in LOCATIONS else None for name in normalized]


@lru_cache(maxsize=1)
def _land():
    # Natural Earth 1:110m land, public domain, outer rings rounded to 0.1°.
    # https://www.naturalearthdata.com/downloads/110m-physical-vectors/110m-land/
    return json.loads(Path(__file__).with_name("world_land.json").read_text("utf-8"))


def _distance_key(a, b):
    """Haversine of the central angle, monotonic in great-circle distance."""
    lat1, lat2 = radians(a[0]), radians(b[0])
    return (sin((lat2-lat1)/2)**2
            + cos(lat1)*cos(lat2)*sin(radians(b[1]-a[1])/2)**2)


def _spanning_tree(points):
    """Prim's algorithm with deterministic tie breaking, one node per location."""
    remaining = set(points)
    if not remaining:
        return
    current = min(remaining)
    remaining.remove(current)
    best = {}
    while remaining:
        for point in remaining:
            candidate = (_distance_key(current, point), current)
            if point not in best or candidate < best[point]:
                best[point] = candidate
        current = min(remaining, key=lambda p: (best[p], p))
        remaining.remove(current)
        yield best[current][1], current


def _route_legs(stops):
    """Count all games for thresholds, retaining gaps in chronological paths."""
    if len(stops) > 30:
        return Counter(_spanning_tree(LOCATIONS[name] for name in stops if name))

    first_only = len(stops) > 12
    seen = set()
    legs = Counter()
    previous = None
    for name in stops:
        if not name:
            previous = None
            continue
        if first_only and name in seen:
            continue
        seen.add(name)
        point = LOCATIONS[name]
        if previous and previous != point:
            legs[previous, point] += 1
        previous = point
    return legs


def globe_data(stops):
    counts = Counter(name for name in stops if name)
    last = next(name for name in reversed(stops) if name)
    return {
        "land": _land(),
        "legs": list(_route_legs(stops)),
        "points": [{"name": name, "location": LOCATIONS[name], "count": count, "last": name == last}
                   for name, count in counts.items()],
    }


def draw_route(canvas, x, y, width, stops, colors, font):
    scale = 3
    w = width * scale
    h = w // 2
    layer = Image.new("RGBA", (w, h))
    pen = ImageDraw.Draw(layer)
    pen.rounded_rectangle((0, 0, w-1, h-1), 10*scale, colors.SURFACE_RAISED)
    pad = 12 * scale
    span = w - 2*pad

    def project(lat, lon):
        return pad + (lon+180)*span/360, pad + (90-lat)*span/360

    def blend(color, amount):
        return tuple(round(a*(1-amount)+b*amount)
                     for a, b in zip(colors.SURFACE_RAISED[:3], color[:3]))

    for ring in _land():
        pen.polygon([project(lat, lon) for lon, lat in ring],
                    blend(colors.INFO, .10), blend(colors.MUTED, .58), width=2)

    names = list(dict.fromkeys(name for name in stops if name))
    if not names:
        return
    legs = _route_legs(stops)
    compact = len(stops) > 12
    stops = [LOCATIONS.get(name) for name in stops]
    visits = Counter(p for p in stops if p)
    routes = Image.new("RGBA", (span, h))
    lines = ImageDraw.Draw(routes)
    for (a, b), count in legs.items():
        ax, ay = project(*a)
        bx, by = project(*b)
        dx = (bx-ax+span/2) % span - span/2
        dy = by-ay
        lift = min((22 if compact else 32)*scale, hypot(dx, dy)*.16, min(ay, by)-pad/2)
        ink = blend(colors.INFO, min(.78, (.44 if compact else .55)+log2(count)*.1))
        thickness = min(7, 3+int(log2(count)))
        # Clip translated copies at the date line for Pacific crossings.
        points = [(ax-pad+dx*t, ay+dy*t-4*lift*t*(1-t))
                  for t in (step/48 for step in range(49))]
        lines.line(points, ink, thickness)
        if abs(bx-ax) > span/2:
            shift = span if dx < 0 else -span
            lines.line([(px+shift, py) for px, py in points], ink, thickness)
    layer.alpha_composite(routes, (pad, 0))

    last = next(p for p in reversed(stops) if p)
    for p in sorted(visits, key=lambda point: point == last):
        cx, cy = project(*p)
        r = scale * min(5, 2.8+log2(visits[p])*.65)
        if p == last:
            outer = r + 3*scale
            pen.ellipse((cx-outer, cy-outer, cx+outer, cy+outer), outline=colors.ACCENT, width=4)
        pen.ellipse((cx-r, cy-r, cx+r, cy+r), colors.ACCENT if p == last else colors.INFO,
                    colors.SURFACE_RAISED, width=3)
    anchors = {name: project(*LOCATIONS[name]) for name in names}
    boxes = [(cx-7*scale, cy-7*scale, cx+7*scale, cy+7*scale)
             for cx, cy in anchors.values()]
    labels = []
    # Reserve the most crowded neighborhoods first. Keep text off every marker.
    def density(name):
        px, py = anchors[name]
        return sum(hypot(px-u, py-v) < 45*scale for u, v in anchors.values())

    for name in sorted(names, key=density, reverse=True):
        px, py = anchors[name]
        label = name.removeprefix("监测站：")
        tw = pen.textlength(label, font=font) + 6*scale
        th = font.size + 5*scale
        for dx, dy in _offsets():
            cx = max(tw/2+12, min(w-tw/2-12, px + dx*scale))
            cy = max(th/2+12, min(h-th/2-12, py + dy*scale))
            left, top = cx-tw/2, cy-th/2
            right, bottom = left+tw, top+th
            if any(left < r and right > l and top < b and bottom > t
                   for l, t, r, b in boxes):
                continue
            boxes.append((left, top, right, bottom))
            tx = max(left, min(right, px))
            ty = max(top, min(bottom, py))
            if hypot(px-tx, py-ty) > 8*scale:
                pen.line((px, py, tx, ty), blend(colors.INK, .55), width=3)
            labels.append((cx, cy, label))
            break
    for cx, cy, label in labels:
        pen.text((cx, cy), label, font=font, anchor="mm", fill=colors.INK,
                 stroke_width=5, stroke_fill=colors.SURFACE_RAISED[:3])
    canvas.alpha_composite(layer.resize((width, width//2), Image.Resampling.LANCZOS), (x, y))


@lru_cache(maxsize=1)
def _offsets():
    return sorted(((dx, dy) for dx in range(-600, 601, 6) for dy in range(-306, 307, 6)),
                  key=lambda xy: hypot(xy[0]*.65, xy[1]))
