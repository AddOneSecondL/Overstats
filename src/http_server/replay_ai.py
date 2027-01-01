"""Local-only AI preferences and spending for the replay viewer.

The settings endpoint has no operation accepting arbitrary messages. Replays
use the saved profile, never an endpoint or key from an analyse request.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass, field
import hashlib
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from threading import RLock
from urllib.parse import urlsplit

import httpx

from . import replay_data
from .replays.review.schema import require, shape


DEFAULT_DIR = replay_data.ROOT / "config" / "replay_ai"
PROBE = [{"role": "user", "content": "请只回复 OK"}]


class AIError(Exception):
    def __init__(self, message, status=HTTPStatus.BAD_REQUEST, usage=None):
        super().__init__(message)
        self.status = status
        self.usage = usage


def _windows_blob(data: bytes, protect: bool) -> bytes:
    """Use the current Windows user's data protection API, without an extra package."""
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]

    memory = c.create_string_buffer(data)
    src, dst = Blob(len(data), c.addressof(memory)), Blob()
    api = c.WinDLL("crypt32", use_last_error=True)
    operation = api.CryptProtectData if protect else api.CryptUnprotectData
    if not operation(c.byref(src), None, None, None, None, 1, c.byref(dst)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(dst.data, dst.size)
    finally:
        c.WinDLL("kernel32").LocalFree(c.c_void_p(dst.data))


def _endpoint(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 800, "请填写接口地址。")
    url = value.strip().rstrip("/")
    parsed = urlsplit(url)
    require(parsed.scheme in ("https", "http") and parsed.hostname and parsed.port != 0
            and not parsed.username and parsed.password is None and "@" not in parsed.netloc
            and not any(c in url for c in ("?", "#", "\\")) and url.isascii()
            and url.isprintable() and " " not in url, "请使用完整的 HTTP(S) 地址，不要在地址中填写密钥或查询参数。")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise AIError("远程接口请使用 HTTPS。本机接口可使用 http://127.0.0.1 或 localhost。")
    # A domain alone is a convenient shorthand. Preserve custom gateway paths.
    if not parsed.path.strip("/"):
        url += "/v1"
    return url if url.endswith("/chat/completions") else url + "/chat/completions"


@dataclass(frozen=True)
class Profile:
    url: str = ""
    model: str = ""
    key: str = field(default="", repr=False)
    revision: str = ""
    error: str = ""

    def public(self):
        base = self.url.removesuffix("/chat/completions")
        # Keep custom routes that use /chat/completions directly at the origin.
        if not urlsplit(base).path:
            base = self.url
        return dict(endpoint=base, model=self.model,
                    hasKey=bool(self.key), ready=bool(self.model and self.url),
                    revision=self.revision, error=self.error,
                    protection="windows" if os.name == "nt" else "private-file")


class Preferences:
    def __init__(self, directory):
        self.path = directory / "settings.json"
        self.lock = RLock()

    def load(self):
        with self.lock:
            if not self.path.is_file():
                return Profile()
            try:
                data = self.path.read_bytes()
                if os.name == "nt":
                    data = _windows_blob(data, False)
                obj = json.loads(data)
                shape(obj, "endpoint model key revision")
                require(all(isinstance(v, str) for v in obj.values()), "设置损坏")
                return Profile(_endpoint(obj["endpoint"]), obj["model"], obj["key"], obj["revision"])
            except (OSError, ValueError, TypeError, KeyError, AIError):
                return Profile(error="这台电脑无法读取已保存的复盘设置，请重新填写。")

    def change(self, body):
        clear = body["action"] == "clear"
        shape(body, "action revision" if clear else "action revision endpoint model", "code" if clear else "key code")
        with self.lock:
            old = self.load()
            if body["revision"] != old.revision:
                raise AIError("配置已经改变，请关闭并重新打开设置。", HTTPStatus.CONFLICT)
            if clear:
                self.path.unlink(missing_ok=True)
                return Profile()
            url = _endpoint(body["endpoint"])
            model = body["model"]
            require(isinstance(model, str) and 0 < len(model.strip()) <= 120 and
                    model.strip().isprintable(), "请填写服务商提供的模型名称。")
            key = body.get("key", "")
            require(isinstance(key, str) and len(key) <= 4096 and key.strip().isascii() and
                    key.strip().isprintable() and " " not in key.strip(), "请检查密钥格式。")
            key = key.strip()
            if not key and url == old.url:
                key = old.key
            if not key and urlsplit(url).hostname not in ("127.0.0.1", "::1", "localhost"):
                raise AIError("请填写 API 密钥。更换接口地址时需要重新输入密钥。")
            if old.key and url != old.url and not key:
                raise AIError("更换地址不会复用旧密钥。使用免密本机服务前请先清除旧配置。")
            profile = Profile(url, model.strip(), key, secrets.token_hex(12))
            data = replay_data._encode(dict(endpoint=url, key=key, model=profile.model, revision=profile.revision))
            if os.name == "nt":
                data = _windows_blob(data, True)
            self.path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
            replay_data._write(self.path, data)
            return profile



def estimate_text(text):
    """Offline fallback only. Never fetch a tokenizer when a replay is opened."""
    # Account for compact numeric tables differently from CJK commentary.
    counts = re.findall(r"[0-9]+|[a-zA-Z]+|[\u3400-\u9fff]|[^\w\s]{1,2}|[^\s]", text)
    return sum((len(s)+2)//3 if s[0].isdigit() else (len(s)+3)//4 if s.isascii() and s.isalpha()
               else 1 for s in counts)


def input_estimate(messages):
    return 3 + sum(4 + estimate_text(m["content"]) for m in messages)


def _token_field(obj, *keys):
    if isinstance(obj, dict):
        for k in keys:
            n = obj.get(k)
            if type(n) is int and 0 <= n < 2**45:
                return n


def measure(payload, messages, text, *, received=True):
    """Provider counts take precedence. Never add cache/think tokens twice."""
    obj = payload if isinstance(payload, dict) else {}
    if not obj.get("usage") and isinstance(obj.get("data"), dict):
        obj = obj["data"]
    usage = obj.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    prompt = _token_field(usage, "prompt_tokens", "input_tokens")
    completion = _token_field(usage, "completion_tokens", "output_tokens")
    total = _token_field(usage, "total_tokens")
    cached = _token_field(usage.get("prompt_tokens_details") or usage.get("input_tokens_details"),
                          "cached_tokens")
    if cached is None:
        cached = _token_field(usage, "prompt_cache_hit_tokens", "cached_tokens")
    reasoning = _token_field(usage.get("completion_tokens_details") or usage.get("output_tokens_details"),
                             "reasoning_tokens")
    if reasoning is None:
        reasoning = _token_field(usage, "reasoning_tokens")
    source = "reported"
    if total is not None:
        if prompt is None and completion is not None and completion <= total:
            prompt = total - completion
        if completion is None and prompt is not None and prompt <= total:
            completion = total - prompt
    elif prompt is not None and completion is not None:
        total = prompt + completion
    elif received:
        # Approximation is explicitly separated from measured consumption.
        source = "estimated"
        prompt = input_estimate(messages) if prompt is None else prompt
        completion = estimate_text(text) if completion is None else completion
        total = prompt + completion
    else:
        source = "unknown"
    return dict(input=prompt, output=completion, total=total, cached=cached, reasoning=reasoning, source=source)


def _match_key(code):
    return hashlib.sha256(code.encode()).hexdigest() if code else ""


class UsageLog:
    """An append-only local count of actual calls, without raw messages or keys."""
    def __init__(self, directory):
        self.path = directory / "usage.sqlite3"

    def record(self, model, scope, code, outcome, counts):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                id INTEGER PRIMARY KEY, time TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                model TEXT, scope TEXT, replay TEXT, outcome TEXT, source TEXT,
                input INTEGER, output INTEGER, total INTEGER, cached INTEGER, reasoning INTEGER)""")
            cursor = db.execute("""INSERT INTO calls(model,scope,replay,outcome,source,input,output,total,cached,reasoning)
                VALUES(:model,:scope,:replay,:outcome,:source,:input,:output,:total,:cached,:reasoning)""",
                dict(model=model, scope=scope, replay=_match_key(code), outcome=outcome, **counts))
            return dict(counts, id=cursor.lastrowid, outcome=outcome, scope=scope, model=model)

    def read(self, code="", *, full=False):
        def empty():
            return dict(calls=0, input=0, output=0, total=0, reported=0, estimated=0, estimates=0,
                        unknown=0, incomplete=0, cached=0, reasoning=0)
        result = {"all": empty(), "match": empty() if code else None}
        if full:
            result.update(today=empty(), recent=[])
        if not self.path.is_file():
            return result
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='calls'").fetchone():
                return result

            def sums(where="", args=()):
                row = db.execute("""SELECT COUNT(*) calls, SUM(input) input, SUM(output) output, SUM(total) total,
                  SUM(CASE WHEN source='reported' THEN total ELSE 0 END) reported,
                  SUM(CASE WHEN source='estimated' THEN total ELSE 0 END) estimated,
                  SUM(source='estimated') estimates, SUM(source='unknown') unknown,
                  SUM(total IS NOT NULL AND (input IS NULL OR output IS NULL)) incomplete,
                  SUM(cached) cached, SUM(reasoning) reasoning FROM calls """ + where, args).fetchone()
                return {k: value or 0 for k, value in dict(row).items()}

            result["all"] = sums()
            if code:
                result["match"] = sums("WHERE replay=?", (_match_key(code),))
            if full:
                result["today"] = sums("WHERE date(time,'localtime') = date('now','localtime')")
                result["recent"] = [dict(row) for row in db.execute("""SELECT id, time||'Z' AS time,
                  model, scope, outcome, source, input, output, total, cached, reasoning
                  FROM calls ORDER BY id DESC LIMIT 16""")]
        return result


class ReplayAI:
    def __init__(self, directory=DEFAULT_DIR, *, transport=None):
        self.settings = Preferences(directory)
        self.log = UsageLog(directory)
        self.transport = transport

    def current(self, revision=None):
        profile = self.settings.load()
        if revision is not None and revision != profile.revision:
            raise AIError("复盘 AI 配置已经更新，请重新打开复盘页。", HTTPStatus.CONFLICT)
        return profile

    def summary(self, code="", *, full=False):
        try:
            return self.log.read(code, full=full)
        except (OSError, sqlite3.Error):
            return dict(error="本机用量记录暂时无法读取。")

    async def _send(self, profile, messages, scope, code, accept):
        from ..modules.dashen_match.service import _extract_llm_message_content
        if not profile.model:
            raise AIError("请在本页的 AI 设置中填写接口和模型。")
        headers = {"Accept": "application/json"}
        if profile.key:
            headers["Authorization"] = "Bearer " + profile.key
        probe = scope == "test"
        payload = {"model": profile.model, "messages": messages, "stream": False}
        if probe:
            payload["max_tokens"] = 32
        timeout = 25 if probe else 145
        result, raw, text, error, outcome = None, None, "", None, "ok"
        received = False
        try:
            # One explicit click, one request. No automatic retries or redirects.
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
                                         transport=self.transport, trust_env=False) as http:
                response = await asyncio.wait_for(http.post(profile.url, headers=headers, json=payload), timeout)
            try:
                raw = response.json()
            except (ValueError, RecursionError):
                raw = None
            response.raise_for_status()
            received = True
            text = _extract_llm_message_content(raw)
            if not text:
                raise AIError("接口没有返回可读的对话内容，请检查模型和 Chat Completions 兼容性。",
                              HTTPStatus.BAD_GATEWAY)
            result = accept(text)
        except AIError as exc:
            error = exc
        except (asyncio.TimeoutError, httpx.TimeoutException):
            error = AIError("模型响应超时，未自动重试。", HTTPStatus.GATEWAY_TIMEOUT)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            message = {400: "接口未接受请求。请检查模型、上下文长度和请求格式。",
                       401: "认证失败，请在回放 AI 设置中检查密钥。",
                       403: "该密钥没有使用此模型的权限。",
                       404: "接口路径或模型不存在，请检查服务地址和模型名称。",
                       429: "接口繁忙或额度不足，请稍后再试。"}.get(status, "接口请求未成功。")
            error = AIError(f"HTTP {status} · {message}", HTTPStatus.BAD_GATEWAY)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, RuntimeError, ValueError, TypeError, KeyError,
                RecursionError, ArithmeticError):
            error = AIError("模型结果未通过复盘引用校验。请检查模型的 JSON 输出能力。" if received else
                            "连接失败，请检查回放 AI 地址及本机网络。", HTTPStatus.BAD_GATEWAY)
        if error:
            outcome = "invalid" if received else "failed"
        counts = measure(raw, messages, text, received=received and bool(text))
        try:
            usage = await asyncio.to_thread(self.log.record, profile.model, scope, code, outcome, counts)
        except (OSError, sqlite3.Error):
            usage = dict(counts, model=profile.model, scope=scope, outcome=outcome,
                         warning="本次用量未能保存到累计记录。")
        if error:
            error.usage = usage
            raise error
        return result, usage

    async def review(self, profile, code, job, messages):
        from ..modules.dashen_match.service import _parse_analysis_json
        from .replays.review.web import web_report

        def accept(text):
            require(len(text.encode()) <= 100_000, "回答过长")
            return web_report(job, _parse_analysis_json(text))

        report, usage = await self._send(profile, messages, job.scope, code, accept)
        return dict(report, model=profile.model, source="api", usage=usage)

    async def dispatch(self, body):
        if not isinstance(body, dict):
            raise AIError("无效的设置请求。")
        action = body.get("action")
        usage = None
        code = body.get("code", "")
        require(isinstance(code, str) and (not code or replay_data.CODE.fullmatch(code)), "回放编号无效。")
        if action == "status":
            shape(body, "action", "code")
            profile = self.current()
        elif action in ("save", "clear"):
            profile = self.settings.change(body)
        elif action == "test":
            shape(body, "action revision", "code")
            require(isinstance(body["revision"], str), "配置已变化。")
            profile = self.current(body["revision"])
            _, usage = await self._send(profile, PROBE, "test", "", lambda _text: True)
        else:
            raise AIError("无效的设置操作。")
        totals = await asyncio.to_thread(self.summary, code, full=True)
        return dict(settings=profile.public(), totals=totals, usage=usage)

    def handle_request(self, handler, run):
        handler.close_connection = True
        headers = handler.headers
        if not (replay_data.local_request(handler)
                and headers.get("Origin") == "http://" + headers.get("Host", "")
                and headers.get("X-Overstats-View") == "replay-ai"):
            handler._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "message": "仅支持本机回放页面访问。"})
            return
        try:
            require(headers.get_content_type() == "application/json"
                    and 0 < int(headers.get("Content-Length", 0)) <= 12_288, "设置格式无效。")
            result = run(self.dispatch(handler._read_json_body()))
        except AIError as exc:
            handler._send_json(exc.status, dict(ok=False, message=str(exc), usage=exc.usage))
        except (ValueError, TypeError, RecursionError):
            handler._send_json(HTTPStatus.BAD_REQUEST,
                               dict(ok=False, message="请检查接口地址、模型名称和密钥格式。地址中不能包含密钥或查询参数。"))
        except Exception:
            handler._send_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                               dict(ok=False, message="无法读写本机复盘设置，请检查目录权限。"))
        else:
            handler._send_json(HTTPStatus.OK, dict(ok=True, **result))

