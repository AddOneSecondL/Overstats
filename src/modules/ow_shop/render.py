from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from ...constants.backgrounds import build_random_map_background

from .requests import OWShopSection

try:
    from overstats.src.modules.font_resolver import load_font
except ModuleNotFoundError:
    from src.modules.font_resolver import load_font


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RES_DIR = PROJECT_ROOT / "res"
BACKGROUND_RGB = (25, 30, 40)
CARD_BG_RGB = (50, 60, 75)
TEXT_MUTED = (190, 198, 210)
REFRESH_LABEL = "刷新"
GENERATED_AT_LABEL = "生成时间"
HUGE_BUNDLE_KEYWORD = "超级礼包"


MAX_RENDER_BYTES = 5 * 1024 * 1024
PNG_SCALE_STEPS = (0.985, 0.97, 0.955, 0.94, 0.925, 0.91)
JPEG_QUALITY_STEPS = (96, 94, 92, 90, 88, 86, 84, 82)
JPEG_SCALE_STEPS = (1.0, 0.985, 0.97, 0.955, 0.94, 0.925, 0.91, 0.895, 0.88, 0.865, 0.85)

@dataclass(frozen=True)
class RenderedImage:
    content: bytes
    media_type: str = "image/png"


def render_ow_shop(
    sections: Sequence[OWShopSection],
    *,
    generated_at: str,
    asset_paths: Mapping[str, Path],
) -> RenderedImage:
    try:
        from PIL import Image, ImageDraw
    except ModuleNotFoundError as exc:
        raise RuntimeError("render.py requires Pillow to output images") from exc

    sections = list(sections or [])
    if not sections:
        raise RuntimeError("OW shop render requires at least one section.")

    font_section = _load_font(50)
    font_title = _load_font(27)
    font_price = _load_font(23)
    font_desc = _load_font(19)
    font_meta = _load_font(20)

    cols = 3
    card_w = 380
    card_h = 334
    gap = 20
    padding = 40
    canvas_w = padding * 2 + cols * card_w + (cols - 1) * gap
    current_y = 60
    text_entries = []
    layout_entries = []

    for section in sections:
        text_entries.append(
            {
                "text": section.title,
                "font": font_section,
                "color": "white",
                "x": padding,
                "y": current_y,
            }
        )
        refresh_text = section.expires_text
        if section.refresh_at_ms:
            # An absolute label stays accurate for cached renders.
            refresh_text = datetime.fromtimestamp(
                section.refresh_at_ms / 1000, tz=timezone(timedelta(hours=8))
            ).strftime("%m/%d %H:%M 北京时间")
        if refresh_text:
            text_entries.append(
                {
                    "text": f"{REFRESH_LABEL}  {refresh_text}",
                    "font": font_meta,
                    "color": TEXT_MUTED,
                    "x": canvas_w - padding - 320,
                    "y": current_y + 20,
                }
            )

        current_y += 80
        col_idx = 0
        for index, item in enumerate(section.items):
            # Highlight the lead collection once, not every OWCS team bundle.
            is_huge = index == 0 and (len(item.product_ids) > 8 or HUGE_BUNDLE_KEYWORD in item.title)
            if is_huge:
                width = canvas_w - padding * 2
                height = int(width * 0.5)
                layout_entries.append({"item": item, "x": padding, "y": current_y, "w": width, "h": height})
                current_y += height + gap
                continue

            layout_entries.append(
                {
                    "item": item,
                    "x": padding + col_idx * (card_w + gap),
                    "y": current_y,
                    "w": card_w,
                    "h": card_h,
                }
            )
            col_idx += 1
            if col_idx >= cols:
                current_y += card_h + gap
                col_idx = 0

        if col_idx > 0:
            current_y += card_h + gap
        current_y += 40

    final_img = build_random_map_background(
        (canvas_w, current_y + padding),
        blur_radius=14,
        overlay=(18, 22, 31, 126),
        brightness=0.8,
        color=0.9,
    )
    if final_img is None:
        final_img = Image.new("RGBA", (canvas_w, current_y + padding), BACKGROUND_RGB + (255,))
    draw = ImageDraw.Draw(final_img, "RGBA")
    draw.text(
        (padding, 20),
        f"战网国服商城  ·  {sum(len(section.items) for section in sections)} 件商品",
        font=font_meta, fill=(255, 198, 105),
    )
    draw.text(
        (canvas_w - padding - 320, 20),
        f"{GENERATED_AT_LABEL}  {generated_at}",
        font=font_meta,
        fill=(218, 227, 243),
    )

    for text_entry in text_entries:
        draw.text(
            (text_entry["x"], text_entry["y"]),
            text_entry["text"],
            font=text_entry["font"],
            fill=text_entry["color"],
        )

    for layout in layout_entries:
        item = layout["item"]
        x = int(layout["x"])
        y = int(layout["y"])
        width = int(layout["w"])
        height = int(layout["h"])
        asset_path = asset_paths.get(item.image_url)
        bar_height = 96 if width > card_w else 120
        card_img = _create_card_image(asset_path, width, height - bar_height, CARD_BG_RGB)
        final_img.alpha_composite(card_img, (x, y))
        overlay = _render_text_overlay(
            item=item,
            width=width,
            height=height,
            bar_height=bar_height,
            font_title=font_title,
            font_desc=font_desc,
            font_price=font_price,
        )
        final_img.alpha_composite(overlay, (x, y))

    return _encode_rendered_image(final_img)


def _render_text_overlay(
    *,
    item: Any,
    width: int,
    height: int,
    bar_height: int,
    font_title: Any,
    font_desc: Any,
    font_price: Any,
) -> Any:
    from PIL import Image, ImageDraw

    title = re.sub(r"^《守望先锋》(?:——)?", "", item.title) or item.title
    team = re.fullmatch(r"(.+?)“守望先锋冠军系列赛”(20\d\d)合作战队(.+)", title)
    if team:
        title_lines = _wrap_text(team[1].strip(), font_title, width - 30)
        title_lines.extend(_wrap_text(f"OWCS {team[2]} · {team[3]}", font_title, width - 30))
    else:
        title_lines = _wrap_text(title, font_title, width - 30)
    bar_height = max(bar_height, 54 + 31 * len(title_lines))
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    top = height - bar_height
    draw.rounded_rectangle((0, top - 10, width - 1, height - 1), radius=16, fill=(20, 32, 50, 252))
    draw.rectangle((0, top - 20, width - 1, top + 15), fill=(20, 32, 50, 252))
    label_text, badge_color = _price_label(item.price_raw, item.price_currency)
    if item.price_from and item.price_raw > 0:
        label_text += "起"
    draw.text((width - 15, top + 4), label_text, font=font_price, fill=badge_color, anchor="rt")
    desc = item.description.replace(" | ", " · ")
    desc_max = width - 45 - _text_width(label_text, font_price)
    if _text_width(desc, font_desc) > desc_max:
        desc = desc.split(" · ", 1)[-1]
    if desc:
        draw.text((15, top + 6), desc, font=font_desc, fill=TEXT_MUTED, anchor="lt")
    for row, line in enumerate(title_lines):
        draw.text((15, top + 41 + row * 31), line, font=font_title, fill="white", anchor="lt")
    if int(item.price_discount_percentage or 0) > 0:
        _draw_badge(draw, width - 10, 10, f"-{int(item.price_discount_percentage)}%", font_desc, (184, 43, 53), "white")
    return overlay


def _create_card_image(image_path: Path | None, target_w: int, target_h: int, bg_color: tuple[int, int, int]) -> Any:
    from PIL import Image, ImageDraw

    card = Image.new("RGBA", (target_w, target_h), bg_color + (255,))
    if image_path is not None and image_path.exists():
        try:
            with Image.open(image_path) as source_image:
                source = source_image.convert("RGB")
                src_w, src_h = source.size
                ratio = max(target_w / float(src_w), target_h / float(src_h))
                resized = source.resize((max(1, int(src_w * ratio)), max(1, int(src_h * ratio))), _resampling_lanczos())
                left = max(0, (resized.width - target_w) // 2)
                top = max(0, (resized.height - target_h) // 4)
                cropped = resized.crop((left, top, left + target_w, top + target_h))
                card.paste(cropped, (0, 0))
        except Exception:
            pass

    mask = Image.new("L", (target_w, target_h), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle((0, 0, target_w, target_h), radius=20, fill=255)
    card.putalpha(mask)
    return card


def _encode_rendered_image(image: Any, *, max_bytes: int = MAX_RENDER_BYTES) -> RenderedImage:
    rgb_image = image.convert("RGB")
    png_bytes = _save_png_bytes(rgb_image)
    if len(png_bytes) <= max_bytes:
        return RenderedImage(content=png_bytes, media_type="image/png")
    return _compress_rendered_image(rgb_image, max_bytes=max_bytes, fallback_bytes=png_bytes)


def _compress_rendered_image(image: Any, *, max_bytes: int, fallback_bytes: bytes) -> RenderedImage:
    best_bytes = fallback_bytes
    best_media_type = "image/png"
    scaled_images: dict[float, Any] = {1.0: image}

    # Once PNG exceeds the transport budget, avoid repeatedly optimizing
    # several huge PNGs. Prefer a full-resolution JPEG before reducing size.
    for scale in JPEG_SCALE_STEPS:
        candidate = _scaled_image(image, scale=scale, cache=scaled_images)
        for quality in JPEG_QUALITY_STEPS:
            jpeg_bytes = _save_jpeg_bytes(candidate, quality=quality)
            if len(jpeg_bytes) < len(best_bytes):
                best_bytes = jpeg_bytes
                best_media_type = "image/jpeg"
            if len(jpeg_bytes) <= max_bytes:
                return RenderedImage(content=jpeg_bytes, media_type="image/jpeg")

    return RenderedImage(content=best_bytes, media_type=best_media_type)


def _scaled_image(image: Any, *, scale: float, cache: dict[float, Any]) -> Any:
    if scale in cache:
        return cache[scale]
    source_width = max(1, int(image.width))
    source_height = max(1, int(image.height))
    scaled = image.resize(
        (
            max(1, int(source_width * scale)),
            max(1, int(source_height * scale)),
        ),
        _resampling_lanczos(),
    )
    # Keep the source and one resized candidate, not every full-size bitmap.
    for previous in list(cache):
        if previous != 1.0:
            del cache[previous]
    cache[scale] = scaled
    return scaled


def _save_png_bytes(image: Any) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG", optimize=False, compress_level=3)
    return output.getvalue()


def _save_jpeg_bytes(image: Any, *, quality: int) -> bytes:
    output = BytesIO()
    try:
        image.save(
            output,
            format="JPEG",
            quality=max(70, int(quality)),
            optimize=False,
            progressive=False,
            subsampling=0,
        )
    except OSError:
        output = BytesIO()
        image.save(
            output,
            format="JPEG",
            quality=max(70, int(quality) - 4),
            optimize=False,
            progressive=False,
            subsampling=0,
        )
    return output.getvalue()


def _price_label(price_raw: int | float, currency: str) -> tuple[str, tuple[int, int, int]]:
    currency = str(currency or "").upper()
    if price_raw <= 0 or currency in {"", "UNK"}:
        return "查看详情", (222, 231, 242)
    if currency == "XWC":
        return f"{price_raw:,} 金币", (255, 188, 64)
    if currency == "CPT":
        return f"{price_raw:,} 元", (255, 188, 156)
    if currency == "XVT":
        return f"{price_raw:,} 光子水晶", (120, 200, 255)
    return f"{price_raw} 代币", (200, 200, 200)


def _draw_badge(draw: Any, right_x: int, top_y: int, text: str, font: Any, bg_color: Any, text_color: Any) -> None:
    bbox = font.getbbox(text)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    width = text_w + 32
    height = text_h + 16
    x = right_x - width
    y = top_y
    draw.rounded_rectangle((x, y, x + width, y + height), radius=height / 2, fill=bg_color)
    draw.text((x + width / 2, y + height / 2 - 2), text, font=font, fill=text_color, anchor="mm")


def _wrap_text(text: str, font: Any, max_width: int) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    current_line = ""
    for char in str(text):
        test_line = current_line + char
        if _text_width(test_line, font) <= max_width:
            current_line = test_line
            continue
        if current_line:
            lines.append(current_line)
        current_line = char
    if current_line:
        lines.append(current_line)
    return lines


def _text_width(text: str, font: Any) -> float:
    if hasattr(font, "getlength"):
        return float(font.getlength(text))
    bbox = font.getbbox(text)
    return float((bbox[2] - bbox[0]) if bbox else 0)


def _load_font(size: int) -> Any:
    return load_font(
        size,
        name="simhei.ttf",
        fallback="en2.ttf",
        prefer_cjk=True,
        extra=("en.ttf", "GrotaRoundedExtraBold.otf", "BigNoodleToo.ttf"),
    )


def _resampling_lanczos() -> Any:
    from PIL import Image

    resampling = getattr(Image, "Resampling", Image)
    return getattr(resampling, "LANCZOS")
