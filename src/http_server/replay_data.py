"""Local replay library for the web preview. Only numeric data and images are imported."""
from __future__ import annotations

import argparse
import base64
import gzip
import io
import json
import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "cache" / "replays"
CODE = re.compile(r"(?:[A-Z0-9]{6}|PUSH-[0-9]{1,10}|[a-f0-9]{16}-[a-f0-9]{16})")
SAMPLE = Path(__file__).with_name("replays") / "sample.gz"
SAMPLE_CODE = "PUSH-10684"
FILES = {"timeline.gz", "tactical.gz", "positions.gz", "floor.png", "heat.png"}
MAP_ASSET = re.compile(r"maps/(?:index\.gz|[0-9A-F]{4}(?:-[123])?\.avif)")
KINDS = {"escort": "攻击 / 护送", "push": "机动推进", "control": "占领要点", "flash": "闪点作战"}


def _write(path: Path, body: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(body)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _inflate(data, limit=64 << 20):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("回放数据超出大小限制")
    return raw


def _safe_file(root, code, filename):
    if not CODE.fullmatch(code):
        raise ValueError("无效的回放编号")
    folder = root / code
    path = folder / filename
    if folder.resolve() != root.resolve() / code or path.resolve() != folder.resolve() / filename:
        raise ValueError("回放文件不能是外部链接")
    return path


def save_timeline(record, root=LIBRARY):
    code, kind = record["code"], record["kind"]
    start, end = record["start"], record["end"]
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end:
        raise ValueError("无效的帧范围")
    if not isinstance(record["map"], str) or not record["map"].strip() or kind not in KINDS:
        raise ValueError("地图或模式无效")
    series = record["track" if kind in ("push", "escort") else "score"]
    if not series or any(a[0] > b[0] for a, b in zip(series, series[1:])):
        raise ValueError("缺少有序时间轴")
    if kind == "push" and not all(record.get("walls", {}).get(side) for side in ("left", "right")):
        raise ValueError("需要包含路障数据的新版目标时间轴")
    meta = dict(code=code, map=record["map"], kind=kind, mode=KINDS[kind], start=start, end=end,
                tick_ms=16, build=156318, samples=len(series))
    # Older exports embedded a 2400 x 1040 floor grid. The map is shared now.
    timeline = {k: v for k, v in record.items() if k != "terrain"}
    _write(_safe_file(root, code, "timeline.gz"), gzip.compress(_encode(timeline), mtime=0))
    _write(_safe_file(root, code, "record.json"), _encode(meta))


def import_timelines(path, root=LIBRARY):
    # Never render an imported document. Extract the known gzip stream as JSON.
    raw = path.read_bytes()
    if path.suffix.lower() in (".html", ".htm"):
        match = re.search(rb"atob\('([A-Za-z0-9+/=]+)'\)", raw)
        if not match:
            raise ValueError("未找到目标回放数据")
        raw = _inflate(base64.b64decode(match[1], validate=True))
    records = json.loads(raw)
    if isinstance(records, dict):
        records = [records]
    for record in records:
        save_timeline(record, root)
    return len(records)


def tactical_assets(path):
    # The current tactical renderer and its registration are specific to King's Row.
    code = "F1MR8V"
    source = path.read_bytes()
    blobs = re.findall(rb"unpack\('([A-Za-z0-9+/=]+)'\)", source)
    images = re.findall(rb"\.src='data:image/png;base64,([A-Za-z0-9+/=]+)'", source)
    if len(blobs) != 2 or len(images) != 3:
        raise ValueError("无法识别战术回放数据")
    info, pos = [base64.b64decode(x, validate=True) for x in blobs]
    data = json.loads(_inflate(info))
    if (data["objective"]["code"] != code or len(data["names"]) != 12
            or (data["start"], data["end"]) != (1915, 69680)
            or len(_inflate(pos)) != 12 * (data["end"] - data["start"] + 1) * 8):
        raise ValueError("仅支持已标定的 F1MR8V 战术回放")
    # Keep the match-specific coverage and heat layers. The middle PNG was
    # the same scene on every import and used a different world rectangle.
    art = [base64.b64decode(images[i], validate=True) for i in (0, 2)]
    if any(not x.startswith(b"\x89PNG\r\n\x1a\n") for x in art):
        raise ValueError("战术底图格式错误")
    if path.name == "replay.html" and path.parent.name == "tactical":
        if __package__:
            from .replays.legacy import refine
        else:
            from replays.legacy import refine
        if refine(data, path.parent.parent / "full_events"):
            info = gzip.compress(_encode(data), compresslevel=5, mtime=0)
    assets = {"floor.png": art[0], "heat.png": art[1], "positions.gz": pos, "tactical.gz": info}
    return data["objective"], assets


def import_tactical(path, root=LIBRARY):
    objective, assets = tactical_assets(path)
    code = objective["code"]
    if not _safe_file(root, code, "record.json").exists():
        save_timeline(objective, root)
    for name, body in assets.items():
        _write(_safe_file(root, code, name), body)


def sample_record():
    return json.loads(_inflate(SAMPLE.read_bytes()))


def sample_info():
    sample = sample_record()
    return dict(code=SAMPLE_CODE, map=sample["map"], kind="push", mode=KINDS["push"],
                start=sample["start"], end=sample["end"], build=156318, tick_ms=16,
                samples=len(sample["track"]), tactical=False, sample=True)


def catalog(root=LIBRARY):
    items = []
    if root.is_dir():
        for folder in sorted(root.iterdir()):
            code = folder.name
            if not CODE.fullmatch(code):
                continue
            try:
                meta = json.loads(_safe_file(root, code, "record.json").read_bytes())
                if meta["code"] != code or not _safe_file(root, code, "timeline.gz").is_file():
                    continue
                if not all(isinstance(meta[field], str) for field in ("kind", "map", "mode")):
                    continue
                meta["tactical"] = all(
                    _safe_file(root, code, f).is_file() for f in FILES)
                stats = meta.get("tactical_stats")
                outdated = isinstance(stats, dict) and stats.get("version") != 2
                meta["can_rebuild"] = ((not meta["tactical"] or outdated) and len(code) == 33
                                       and (_safe_file(root, code, "archive") / "manifest.json").is_file())
                items.append(meta)
            except (ValueError, TypeError, KeyError, OSError):
                continue
    return sorted(items, key=lambda item: (not item["tactical"], item["kind"] != "push", item["map"], item["code"]))


def local_request(handler):
    host, port = handler.server.server_address[:2]
    authority = handler.headers.get("Host", "").lower()
    return (host == "127.0.0.1" and handler.client_address[0] == "127.0.0.1"
            and authority in (f"127.0.0.1:{port}", f"localhost:{port}")
            and handler.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and handler.headers.get("Origin", "http://" + authority) == "http://" + authority
            and not any(k in handler.headers for k in ("Forwarded", "X-Forwarded-For", "X-Real-IP")))


def resolve(key, root=LIBRARY):
    if MAP_ASSET.fullmatch(key):
        path = SAMPLE.parent / key
        try:
            return path.read_bytes(), "image/avif" if key.endswith(".avif") else "application/gzip"
        except OSError:
            return None
    if key == "index":
        items = catalog(root)
        if root == LIBRARY:
            items = [sample_info()] + [item for item in items if item["code"] != SAMPLE_CODE]
        return _encode({"items": items}), "application/json; charset=utf-8"
    if key == SAMPLE_CODE + "/timeline.gz" and root == LIBRARY:
        return SAMPLE.read_bytes(), "application/gzip"
    code, _, name = key.partition("/")
    if name not in FILES and name != "scene.png":  # Previously saved previews.
        return None
    try:
        path = _safe_file(root, code, name)
        return path.read_bytes(), "image/png" if name.endswith(".png") else "application/gzip"
    except (ValueError, OSError):
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="将已解析的回放导入 Overstats 本机预览")
    parser.add_argument("--timeline", type=Path, help="目标时间轴 HTML 或 JSON")
    parser.add_argument("--tactical", type=Path, help="F1MR8V 战术回放 HTML")
    args = parser.parse_args()
    if args.timeline:
        import_timelines(args.timeline)
    if args.tactical:
        import_tactical(args.tactical)
    for item in catalog():
        print(item["code"], item["map"], item["mode"], "战术" if item["tactical"] else "")

