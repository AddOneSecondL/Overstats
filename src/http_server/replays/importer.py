"""Import a complete, verified replay. No disk writes until an explicit save."""
from __future__ import annotations

import base64
import gzip
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Lock

import httpx

from .. import replay_data as library
from . import objectives
from .events import parse_events
from .format import (Locator, MAX_JSON, check_part, parts, parse_manifest, records,
                     require, unpack_chunk)

BUILD = 156318
# Only verified CN replay origins. Advance on a missing manifest, never
# redirect a segment request or carry credentials between hosts.
REGIONS = {
    "https://ow-replays.necdn.leihuo.netease.com": "杭州",
    "https://ow-replays-chengdu.necdn.leihuo.netease.com": "成都",
    "https://ow-replays-shenzhen.necdn.leihuo.netease.com": "深圳",
    "https://ow-replays-beijing.necdn.leihuo.netease.com": "北京",
}
ORIGINS = tuple(REGIONS)
# Optional read-only source for workstations with the older offline archive.
LEGACY = library.ROOT.parent / "research" / "ow_replay_lookup" / "local"
MODES = {20: "攻防作战", 21: "运载目标", 22: "攻击 / 护送", 23: "占领要点",
         64: "机动推进", 109: "闪点作战", 292: "占领要点", 293: "攻防阵线",
         294: "闪点作战", 295: "攻击 / 护送", 296: "运载目标", 297: "机动推进"}
F1 = "f9b7610a33dc000b-00dafaec315c7cbc"
IMPORT_SLOT = Lock()


def locator(value):
    require(isinstance(value, str) and re.fullmatch(r"[\da-fA-F]{16}[:-][\da-fA-F]{16}", value.strip(), re.ASCII),
            "请输入完整实例号，两组 16 位十六进制数之间用冒号或短横线分隔。")
    return Locator.from_pair(value.strip().lower().replace(":", "-"), BUILD)


def _read(path, limit):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= limit,
            "本机归档文件缺失或大小异常")
    with path.open("rb") as stream:
        body = stream.read(limit + 1)
    require(len(body) <= limit, "本机归档文件过大")
    return body


def _legacy(loc, root):
    if not root or not root.is_dir():
        return None
    for folder in (root, root / "dashen_replays"):
        if not folder.is_dir() or folder.is_symlink():
            continue
        for directory in folder.iterdir():
            if directory.is_symlink() or not library.CODE.fullmatch(directory.name):
                continue
            try:
                raw = _read(directory / "manifest.json", MAX_JSON)
                doc, _ = parse_manifest(raw, loc)
                if all((directory / part["hash"]).is_file() for part in parts(doc)):
                    return directory, raw, doc
            except (ValueError, TypeError, OSError):
                continue
    return None


def _fetch_once(client, url, limit, *, manifest):
    with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
        if manifest and response.status_code == 404:
            return None
        require(response.status_code == 200, f"回放服务返回 HTTP {response.status_code}，未完成导入。")
        data = bytearray()
        for block in response.iter_bytes(65536):
            require(len(data) + len(block) <= limit, "回放服务返回的内容过大。")
            data.extend(block)
        return bytes(data)


def _fetch(client, url, limit, *, manifest=False):
    for attempt in range(3):
        try:
            client.cookies.clear()
            return _fetch_once(client, url, limit, manifest=manifest)
        except (httpx.TransportError, httpx.StreamError):
            if attempt == 2:
                raise


def acquire(loc, progress, legacy=LEGACY, transport=None):
    progress("查找回放清单", 2)
    local = _legacy(loc, legacy)
    with httpx.Client(follow_redirects=False, trust_env=False, transport=transport,
                      timeout=httpx.Timeout(25, connect=7)) as client:
        if local:
            directory, raw, doc = local
        else:
            directory = None
            for index, origin in enumerate(ORIGINS, 1):
                progress(f"查找回放清单（{REGIONS[origin]} {index}/{len(ORIGINS)}）", 2)
                raw = _fetch(client, origin + loc.relative, MAX_JSON, manifest=True)
                if raw is not None:
                    break
            require(raw is not None,
                    f"已查的 {len(ORIGINS)} 个国服节点都没有这局的 {loc.build} 回放清单（404）。"
                    "请核对实例号和版本。若游戏内仍可播放，可能还有未支持的节点。")
            doc, _ = parse_manifest(raw, loc)
            base = origin + loc.relative.rsplit("/", 1)[0] + "/"
        require(doc["header"]["tickMS"] == 16, "当前仅支持 16 毫秒帧间隔的回放。")
        files = {"manifest.json": raw}
        chunks = parts(doc)
        for n, chunk in enumerate(chunks, 1):
            key = chunk["hash"]
            if key not in files:
                if directory:
                    data = _read(directory / key, chunk["size"])
                else:
                    data = _fetch(client, base + key, chunk["size"])
                check_part(data, chunk)
                files[key] = data
            stage = "读取本机归档" if directory else "下载回放"
            progress(f"{stage}并校验分段 {n} / {len(chunks)}", 3 + n * 40 // len(chunks))
        return doc, files, directory


def _map_name(mid):
    for name in ("query_tool.runtime.json", "query_tool.json"):
        try:
            maps = json.loads((library.ROOT / "res" / name).read_text("utf-8-sig"))["mapList"]
            for item in maps:
                if int(item["guid"]) == 0x0800000000000000 | mid:
                    return item["name"]
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return objectives.MAPS.get(mid, f"地图 {mid:04X}")


def _primary(doc, files, progress, bounds, *, tactical=False):
    total = 0
    main = parts(doc, 1)
    last = None
    for i, chunk in enumerate(main):
        if tactical:
            progress(f"解析战术数据 {i+1} / {len(main)}", 62 + 33 * i // len(main))
        else:
            progress(f"解析对局帧 {i+1} / {len(main)}", 45 + 17 * i // len(main))
        require(chunk["offset"] == total, "主通道偏移不连续。")
        raw = unpack_chunk(files[chunk["hash"]], "zstd")[0]
        total += len(raw)
        require(total <= 2**31, "主通道解压结果过大。")
        keys = []
        for row in records(raw):
            tick = row["field04"]
            require(last is None or tick >= last, "主通道帧号回退。")
            if last is None:
                bounds.append(tick)
            last = tick
            if row["keyframe"]:
                keys.append((row["offset"], tick))
        require(keys and keys[0][0] == 0 and len(keys) == len(chunk.get("keyframes", ())),
                "关键帧数量与清单不符。")
        for (offset, tick), ref in zip(keys, chunk["keyframes"]):
            require(ref["o"] == offset and abs(ref["t"] - tick * .016) <= .0011,
                    "关键帧与清单不符。")
        yield raw
    require(last is not None and last > bounds[0], "完整回放没有有效的帧范围。")
    bounds.append(last)


def parse_match(doc, files, progress):
    header = doc["header"]
    mid, mode = header["map"], header["mode"]
    aux = bytearray()
    for part in parts(doc, 5):
        aux.extend(unpack_chunk(files[part["hash"]], "zstd", limit=16 * 1024**2 - len(aux))[0])
    warnings = []
    names, events = {}, []
    if aux:
        try:
            names, events = parse_events(bytes(aux))
        except ValueError:
            warnings.append("该局事件通道的格式尚未支持。")
    else:
        warnings.append("该局没有玩家事件通道。")
    spans = []
    start = None
    for event in events:
        if event["kind"] == "start":
            start = event["tick"]
        elif event["kind"] == "end" and start is not None:
            spans.append((start, event["tick"]))
            start = None
    bounds = []
    stream = _primary(doc, files, progress, bounds)
    record = {"kind": "events"}
    supported = (mode in (23, 109) or (mode in (22, 295) and mid in (1713, 4140))
                 or (mid == 2868 and mode in (64, 297)))
    if supported:
        try:
            record = objectives.build(stream, mid, mode, spans)
        except (ValueError, IndexError, KeyError, ArithmeticError):
            # A failed objective decode must never mask a broken archive.
            warnings.append("该局目标轨迹未通过校验。")
    else:
        warnings.append("当前地图或模式尚未适配目标轨迹。")
    for _ in stream:
        pass
    require(len(bounds) == 2, "主通道未完整解析。")
    record.setdefault("rounds", spans)
    record.update(start=bounds[0], end=bounds[1], map=_map_name(mid), map_id=mid, mode_id=mode,
                  players=names, warnings=warnings,
                  events=[{k: event[k] for k in ("tick", "kind", "label", "source", "target", "player")}
                          for event in events])
    return record


def _commit(root, key, files, assets, meta):
    root.mkdir(parents=True, exist_ok=True)
    final = library._safe_file(root, key, "record.json").parent
    require(not final.exists(), "该实例已保存，请刷新列表。")
    with tempfile.TemporaryDirectory(dir=root, prefix=".import-") as folder:
        stage = Path(folder) / key
        raw = stage / "archive"
        raw.mkdir(parents=True)
        for name, body in files.items():
            (raw / name).write_bytes(body)
        for name, body in assets.items():
            (stage / name).write_bytes(body)
        (stage / "record.json").write_bytes(library._encode(meta))
        os.rename(stage, final)


def _saved(loc, root, progress):
    archive = library._safe_file(root, loc.key, "archive")
    require(archive.is_dir(), "没有本地原始分段，无法补生成。")
    raw = _read(archive / "manifest.json", MAX_JSON)
    doc, _ = parse_manifest(raw, loc)
    require(doc["header"]["tickMS"] == 16, "当前仅支持 16 毫秒帧间隔的回放。")
    files = {"manifest.json": raw}
    chunks = parts(doc)
    for i, ch in enumerate(chunks, 1):
        key = ch["hash"]
        if key not in files:
            files[key] = _read(archive / key, ch["size"])
        check_part(files[key], ch)
        progress(f"校验本机归档 {i} / {len(chunks)}", 2 + i*40//len(chunks))
    return doc, files


def run(loc, save, progress, *, root=library.LIBRARY, legacy=LEGACY, transport=None, rebuild=False):
    key = loc.key
    cached = next((item for item in library.catalog(root) if item["code"] == key), None)
    if rebuild:
        require(cached and cached.get("can_rebuild"), "当前录像没有可补生成的本机归档。")
        save = True
    if cached and not cached.get("can_rebuild"):
        return {"item": cached, "source": "saved"}
    if cached:
        doc, files = _saved(loc, root, progress)
        directory = None
    else:
        doc, files, directory = acquire(loc, progress, legacy, transport)
    record = parse_match(doc, files, progress)
    record["code"] = key
    assets, stats = {}, {}
    mode = MODES.get(record["mode_id"], f'模式 {record["mode_id"]}')
    if key == F1 and directory and record["kind"] == "escort":
        tactical = directory / "tactical" / "replay.html"
        if tactical.is_file() and not tactical.is_symlink():
            try:
                _, assets = library.tactical_assets(tactical)
            except (OSError, ValueError, KeyError):
                record["warnings"].append("战术底图不可用。")
    if record["players"]:
        from .tactical import Match
        try:
            match = Match(record).scan(_primary(doc, files, progress, [], tactical=True))
            progress("生成战术图层与时间轴", 96)
            if assets:
                # Preserve the calibrated legacy map and events for King's Row.
                data = json.loads(library._inflate(assets["tactical.gz"]))
                match.add_geometry(data)
                assets["tactical.gz"] = gzip.compress(library._encode(data), compresslevel=4, mtime=0)
            else:
                assets, stats = match.finish(mode)
        except (ValueError, IndexError, KeyError, ArithmeticError) as exc:
            if rebuild:
                raise ValueError("未能生成战术数据，原回放已保留。") from exc
            record["warnings"].append("此局未能补充瞄准和落点。" if assets else "此局未能生成战术数据。")
    if cached and not assets:
        require(not rebuild, "没有可用的玩家轨迹，原回放已保留。")
        return {"item": cached, "source": "saved"}
    assets["timeline.gz"] = gzip.compress(library._encode(record), compresslevel=5, mtime=0)
    meta = dict(code=key, map=record["map"], kind=record["kind"],
                mode=mode,
                start=record["start"], end=record["end"], tick_ms=16, build=BUILD,
                samples=len(record.get("track", record.get("score", record["events"]))),
                chunks=len(parts(doc)), size=sum(len(b) for b in files.values()),
                event_count=len(record["events"]), player_count=len(record["players"]),
                tactical="tactical.gz" in assets, saved=save)
    if stats:
        meta["tactical_stats"] = stats
    if save and not assets:
        meta["can_rebuild"] = True
    if cached and save:
        progress("保存战术回放", 98)
        for name, body in assets.items():
            library._write(library._safe_file(root, key, name), body)
        library._write(library._safe_file(root, key, "record.json"), library._encode(meta))
        return {"item": meta, "source": "saved"}
    if save:
        progress("保存完整回放和解析结果", 98)
        _commit(root, key, files, assets, meta)
    result = {"item": meta, "source": "archive" if directory or cached else "cdn"}
    if not save:
        result["assets"] = {name: base64.b64encode(body).decode("ascii") for name, body in assets.items()}
    return result


def handle_request(handler, remember=None):
    """One progress stream per import. The last line holds the preview or an error."""
    from http import HTTPStatus

    handler.close_connection = True
    if not library.local_request(handler):
        handler._send_json(HTTPStatus.FORBIDDEN, {"message": "仅支持本机网页访问。"})
        return
    try:
        require(handler.headers.get_content_type() == "application/json"
                and 0 < int(handler.headers.get("Content-Length", 0)) <= 1024, "无效的导入请求。")
        body = handler._read_json_body()
        loc = locator(body.get("instance"))
        save = body.get("save", False)
        rebuild = body.get("rebuild", False)
        require(type(rebuild) is bool and (not rebuild or save), "补生成需要保存到本机。")
        require(type(save) is bool, "保存选项必须为布尔值。")
    except ValueError as exc:
        handler._send_json(HTTPStatus.BAD_REQUEST, {"message": str(exc)})
        return
    if not IMPORT_SLOT.acquire(blocking=False):
        handler._send_json(HTTPStatus.CONFLICT, {"message": "正在导入另一份回放，请稍后重试。"})
        return

    def emit(payload):
        handler.wfile.write(library._encode(payload) + b"\n")
        handler.wfile.flush()

    def progress(message, percent):
        emit({"progress": percent, "message": message})

    try:
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        handler.send_header("Cache-Control", "private, no-store")
        handler.send_header("Connection", "close")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.end_headers()
        try:
            result = run(loc, save, progress, rebuild=rebuild)
        except ConnectionError:
            return
        except (httpx.HTTPError, httpx.StreamError):
            emit({"error": "无法连接回放服务器，请检查网络后重试。"})
        except ValueError as exc:
            emit({"error": str(exc)})
        except OSError:
            emit({"error": "本机回放库读写失败，请检查文件权限与剩余空间。"})
        except Exception:
            emit({"error": "该回放格式尚未支持，导入失败。"})
        else:
            if remember and result.get("assets"):
                remember(result)
            emit(result)
    except ConnectionError:
        pass
    finally:
        IMPORT_SLOT.release()

