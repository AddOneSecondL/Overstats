"""Offline Overwatch stat artwork shared by image renderers (game build 156318)."""
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageDraw, ImageOps

_ROOT = Path(__file__).resolve().parents[2] / "res" / "stat_icons"
_ALIASES = {
    "K": "消灭", "击杀": "消灭", "击杀数": "消灭", "单杀": "单独消灭",
    "最终击杀": "最后一击", "英雄伤害": "对英雄伤害量", "伤害": "对英雄伤害量",
    "伤害量": "对英雄伤害量", "对英雄伤害": "对英雄伤害量", "治疗": "治疗量",
    "抵挡": "抵挡伤害量", "抵挡伤害": "抵挡伤害量", "阻挡伤害": "阻挡伤害量",
    "游玩时间": "游戏时间", "游玩时长": "游戏时间", "时长": "游戏时间",
    "累计游戏时间": "游戏时间", "获胜": "英雄获胜", "胜场": "英雄获胜",
    "命中率": "武器命中率", "死亡": "阵亡", "D": "阵亡", "A": "助攻",
}


# Last resort only. These are shared artwork keys from the bundled game archive.
# Match the metric at the end, not a skill name such as "辅助攻击" or "死亡绽放".
_CATEGORY_ICONS = (
    (("最后一击", "最终击杀"), "vABF"),
    (("单独消灭", "单杀"), "v7E0"),
    (("消灭", "击杀"), "v7BD"),
    (("助攻",), "v8B2"),  # Offensive assist artwork also covers plain assists.
    (("抵挡伤害", "阻挡伤害", "格挡伤害", "吸收伤害", "抵挡", "阻挡"), "v7DC"),
    (("暴击伤害", "暴击", "暴击率", "暴击命中率"), "v7DE"),
    (("治疗", "治愈"), "v7BF"),
    (("伤害",), "v7DD"),
)


def _category_icon(label):
    metric = re.sub(r"(?:次数|数量|总数|数|量)?(?:占比|贡献率)?$", "", label.strip())
    if metric.endswith(("受到伤害", "承受伤害", "所受伤害", "受到治疗", "被治疗", "减免伤害")):
        return None
    for endings, key in _CATEGORY_ICONS:
        if metric.endswith(endings):
            return key
    return None


@lru_cache(maxsize=1)
def _index():
    try:
        return json.loads((_ROOT / "index.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=1)
def _archive():
    return ZipFile(_ROOT / "icons.zip")


def stat_icon_key(label="", *, hero="", guid="", team_deathmatch=False):
    """Resolve explicit IDs first. Mini-program metrics may have only a hero name and label."""
    index = _index()
    hero = str(hero or "")
    hero = index.get("heroes", {}).get(hero, hero)
    labels = index.get("labels", {}).get(hero, {})
    text = str(label or "").strip()
    short = re.sub(r"^(?:每(?:10|十)分钟|场均|平均每10分钟|单场最高)\s*", "", text)
    short = _ALIASES.get(short, short)
    value = str(guid or "")
    if not value.isdigit():
        value = labels.get(text) or labels.get(short) or ""
    if team_deathmatch:
        special = index.get("teams", {}).get(hero, {}).get(value)
        if special:
            return special
    return (index.get("profiles", {}).get(hero, {}).get(value)
            or index.get("stats", {}).get(value)
            or index.get("common", {}).get(text)
            or index.get("common", {}).get(short)
            or _category_icon(short))


@lru_cache(maxsize=512)
def _mask(key, size):
    if key:
        try:
            with Image.open(BytesIO(_archive().read(key + ".png"))) as im:
                alpha = im.convert("RGBA").getchannel("A")
                return ImageOps.contain(alpha.crop(alpha.getbbox()), (size, size), Image.Resampling.LANCZOS)
        except (BadZipFile, OSError, KeyError, ValueError):
            pass
    # A single neutral bar chart for metrics without artwork.
    mask = Image.new("L", (64, 64))
    draw = ImageDraw.Draw(mask)
    for x, top in ((5, 33), (26, 9), (47, 21)):
        draw.rounded_rectangle((x, top, x + 12, 56), radius=3, fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def draw_stat_icon(draw, left, center_y, size, label="", *, hero="", guid="",
                   fill=(177, 207, 232), team_deathmatch=False):
    """Draw in a square, preserving the proportions of wide weapon icons."""
    key = stat_icon_key(label, hero=hero, guid=guid, team_deathmatch=team_deathmatch)
    mask = _mask(key, size)
    draw.bitmap((round(left + (size - mask.width) / 2), round(center_y - mask.height / 2)), mask, fill=fill)



@lru_cache(maxsize=512)
def stat_icon_png(key):
    """Small transparent image for the interactive match report."""
    mask = _mask(key, 40)
    image = Image.new("RGBA", mask.size, (66, 101, 139))
    image.putalpha(mask)
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
