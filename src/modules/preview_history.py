"""Opt-in browser preview history. API calls leave namespace unset."""
import asyncio
import gzip
import hashlib
import json
import os
import tempfile
import re
import threading
from contextvars import ContextVar
from pathlib import Path

namespace = ContextVar("preview_history", default=None)
ROOT = Path(__file__).resolve().parents[2] / "cache" / "preview-history"


_lock = threading.Lock()
_generation = 0
request_generation = ContextVar("history_generation", default=None)


def generation():
    return _generation


def storage_info(clear=False):
    """Manage only files matching the history writer's exact layout."""
    global _generation
    size = count = failures = 0
    with _lock:
        root = ROOT.resolve()
        if root != ROOT.absolute():
            raise OSError("Unexpected cache directory")
        if clear:
            _generation += 1
        for folder in root.iterdir() if root.exists() else ():
            if not re.fullmatch("[0-9a-f]{2}", folder.name) or not folder.is_dir() or folder.resolve() != folder:
                continue
            for path in folder.iterdir():
                if not re.fullmatch(folder.name + r"[0-9a-f]{62}\.json\.gz", path.name):
                    continue
                if path.is_symlink() or not path.is_file():
                    continue
                if clear:
                    try:
                        path.unlink(missing_ok=True)
                        continue
                    except OSError:
                        failures += 1
                size += path.stat().st_size
                count += 1
    return {"bytes": size, "count": count, "failed": failures}


def _path(token, kind, key):
    identity = json.dumps([namespace.get(), str(token), kind, str(key)]).encode()
    digest = hashlib.sha256(identity).hexdigest()
    return ROOT / digest[:2] / (digest + ".json.gz")


def _clean(value, token):
    if isinstance(value, list):
        return [_clean(item, token) for item in value]
    if isinstance(value, dict):
        return {k: _clean(v, token) for k, v in value.items()
                if not any(s in str(k).lower() for s in ("token", "cookie", "authorization", "password", "credential"))}
    return None if value == token else value


def _read(path):
    try:
        with gzip.open(path, "rt", encoding="utf8") as stream:
            return json.load(stream)
    except (OSError, ValueError, EOFError):
        return None


def _write(path, value, token):
    try:
        data = gzip.compress(json.dumps(_clean(value, token), ensure_ascii=False).encode(), compresslevel=1)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(data)
        try:
            with _lock:
                if request_generation.get() in (None, _generation):
                    os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass  # A read-only deployment can still render the live result.


async def detail(token, match_id, fight, fetch):
    if not namespace.get():
        return await fetch()
    path = _path(token, "fight" if fight else "match", match_id)
    cached = await asyncio.to_thread(_read, path)
    if isinstance(cached, dict) and cached.get("data"):
        return cached
    payload = await fetch()
    if isinstance(payload, dict) and payload.get("code") == 0 and payload.get("data"):
        await asyncio.to_thread(_write, path, payload, token)
    return payload


async def season_rows(runtime, token, season):
    from .dashen_summary.engine import _fetch_weather_season_matches, _get_weather_matches
    from .errors import ModuleError
    from .preview_progress import report

    if namespace.get() is None:
        return await _get_weather_matches(runtime, token, False, [], logical_season=season)
    path = _path(token, "season", season)
    cached = await asyncio.to_thread(_read, path) if namespace.get() else None
    if cached and season < runtime.dashen.get_live_dashen_season() and cached.get("closed"):
        report(f"正在读取第 {season} 赛季本地缓存", 3)
        return cached["rows"]
    if cached:
        report(f"正在检查第 {season} 赛季新增对局", 3)
    try:
        rows = await _fetch_weather_season_matches(
            runtime, token, logical_season=season, previous=cached["rows"] if cached else None)
    except Exception:
        raise ModuleError(error="summary_season_history_unavailable",
                          message="赛季比赛概览获取不完整，请稍后重试。", status_code=502) from None
    if namespace.get() and rows:
        await asyncio.to_thread(_write, path, {"rows": rows, "closed": season < runtime.dashen.get_live_dashen_season()}, token)
    return rows
