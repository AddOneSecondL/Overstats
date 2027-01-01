"""Local-only replay review. The browser can select saved data, never a prompt or an API URL."""
from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import hashlib
from http import HTTPStatus
import json
import secrets
import threading

import httpx

from . import replay_data as library
from .replay_ai import AIError, ReplayAI, input_estimate
from .replays.review.personal import PERSONAL
from .replays.review.overview import Track
from .replays.review.schema import require, shape
from .replays.review.web import historical_messages, web_job, web_messages, web_report


class ReviewError(Exception):
    def __init__(self, message, status=HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = status


def _read(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "文件过大")
    return data


def _saved(root, code):
    def read(name, limit=64 << 20):
        return _read(library._safe_file(root, code, name), limit)

    record = json.loads(read("record.json", 1 << 20))
    require(record["code"] == code, "回放编号不符")
    return read("tactical.gz"), read("positions.gz"), record


def _prepare(source, tick, player, hero=None):
    tactical, positions, record = source
    scope = PERSONAL if hero is not None else "global" if tick is None else "local"
    return web_job(json.loads(library._inflate(tactical)), library._inflate(positions), record,
                   scope=scope, tick=tick, player=player, hero=hero or "")


def _digest(messages):
    return hashlib.sha256(library._encode(messages)).hexdigest()


def save_evaluations(root, code, model, answers):
    """Install offline evaluations from a trusted local run. There is no HTTP write endpoint."""
    source = _saved(root, code)
    entries = [e for e in _examples(root, code) if "hero" in e]
    for tick, player, answer in answers:
        job = _prepare(source, tick, player)
        web_report(job, answer)
        entries.append(dict(tick=tick, player=player, model=model,
                            digest=_digest(web_messages(job)), answer=answer))
    library._write(library._safe_file(root, code, "review-examples.json"), library._encode(entries))


def save_personal_evaluation(root, code, model, player, hero, answer):
    """Install one reviewed local example without replacing prior global and clip answers."""
    job = _prepare(_saved(root, code), None, player, hero)
    web_report(job, answer)
    entries = [e for e in _examples(root, code) if (e["player"], e.get("hero")) != (player, hero)]
    entries.append(dict(tick=None, player=player, hero=hero, model=model,
                        digest=_digest(web_messages(job)), answer=answer))
    encoded = library._encode(entries)
    require(len(entries) <= 32 and len(encoded) <= 512 << 10, "试跑样例过多")
    library._write(library._safe_file(root, code, "review-examples.json"), encoded)


def _examples(root, code):
    try:
        path = library._safe_file(root, code, "review-examples.json")
        if not path.is_file():
            return []
        entries = json.loads(_read(path, 512 << 10))
        require(isinstance(entries, list) and len(entries) <= 32, "无效的离线复盘")
        for e in entries:
            shape(e, "tick player model digest answer", "hero receipt")
            require((e["tick"] is None or type(e["tick"]) is int) and type(e["player"]) is int
                    and isinstance(e["model"], str) and len(e["model"]) <= 80, "无效的样例信息")
            if "hero" in e:
                require(isinstance(e["hero"], str) and len(e["hero"]) <= 40 and e["tick"] is None
                        and e["player"] > 0, "无效的个人样例")
        return entries
    except (OSError, ValueError, TypeError, RecursionError):
        return []


def _selection(body):
    shape(body, "action code scope", "tick player hero refresh preview example revision")
    action, code, scope = body["action"], body["code"], body["scope"]
    require((action in ("status", "analyse") and scope in ("global", "local", PERSONAL))
            or (action == "battles" and scope == "global"), "无效操作")
    require(isinstance(code, str) and library.CODE.fullmatch(code), "无效编号")
    tick, player, preview = body.get("tick"), body.get("player", 0), body.get("preview", "")
    require(isinstance(preview, str) and len(preview) <= 40, "无效预览")
    require(type(player) is int and 0 <= player <= 999, "无效玩家")
    require(type(body.get("refresh", False)) is bool, "无效选项")
    require(isinstance(body.get("revision", ""), str) and len(body.get("revision", "")) <= 64, "无效设置版本")
    require(type(body.get("example", False)) is bool and (action == "status" or not body.get("example")),
            "试跑报告只支持查看")
    hero = None
    if scope == PERSONAL:
        hero = body.get("hero", "")
        require(player > 0 and tick is None and isinstance(hero, str) and len(hero) <= 40
                and hero == hero.strip() and (not hero or hero.isprintable()) and "#" not in hero, "无效玩家或英雄")
    else:
        require("hero" not in body, "仅个人复盘支持选择英雄")
    if scope == "global":
        require(tick is None and not player, "整局复盘无需时刻和玩家")
    elif scope == "local":
        require(type(tick) is int and 0 <= tick <= 2**31, "无效时刻")
    return action, code, tick, player, preview, hero


class ReplayReviews:
    def __init__(self, provider, root=library.LIBRARY):
        self.provider = provider
        self.root = root
        self._previews = OrderedDict()
        self._lock = threading.Lock()
        self._reports = OrderedDict()
        self._inflight = {}
        self._read_slots = asyncio.Semaphore(2)

    def remember(self, result):
        """Keep at most two compressed temporary previews in memory, never on disk."""
        assets = result.get("assets") or {}
        if not result["item"].get("tactical") or not {"positions.gz", "tactical.gz"} <= assets.keys():
            return
        pair = assets["tactical.gz"], assets["positions.gz"]
        if sum(map(len, pair)) > 48 << 20:
            return
        key = secrets.token_hex(12)
        result["item"]["review_preview"] = key
        with self._lock:
            self._previews[key] = (*pair, result["item"].copy())
            while len(self._previews) > 2:
                self._previews.popitem(last=False)

    def _source(self, code, preview):
        if not preview:
            return _saved(self.root, code)
        with self._lock:
            source = self._previews.get(preview)
        if not source or source[2]["code"] != code:
            raise ReviewError("临时回放已过期，请重新导入。", HTTPStatus.NOT_FOUND)
        return base64.b64decode(source[0], validate=True), base64.b64decode(source[1], validate=True), source[2]

    def _battles(self, code, preview):
        # The playback bar needs only local numbers, no report or model setup.
        try:
            tactical, positions, _ = self._source(code, preview)
            data = json.loads(library._inflate(tactical))
            track = Track(data, library._inflate(positions))
            fields = ("round", "start", "end", "tick", "place", "score")
            return {"battles": [{k: b[k] for k in fields} for b in track.battles() if b["kind"] == "fight"],
                    "objective": {"attackers": track.goals.attackers, "changes": track.goals.changes}}
        except FileNotFoundError:
            raise ReviewError("本机未找到战术回放。", HTTPStatus.NOT_FOUND) from None
        except (ValueError, OSError, EOFError, KeyError, IndexError, TypeError, ArithmeticError):
            raise ReviewError("无法读取团战数据，请检查回放是否完整。") from None

    def _resolve(self, code, preview, tick, player, hero):
        try:
            source = self._source(code, preview)
            job = _prepare(source, tick, player, hero)
            if not job.tasks and not job.timeline:
                raise ReviewError("这个片段的可用记录太少，请移到交战时刻再试。")
            try:
                messages = web_messages(job)
            except ValueError as exc:
                # Keep the local map available even if this match is too
                # large for a single model call. Never send a truncated job.
                if not job.timeline or not str(exc).startswith("证据过多"):
                    raise
                return job, None, None
        except FileNotFoundError:
            raise ReviewError("找不到战术数据，请确认本机回放已导入。", HTTPStatus.NOT_FOUND) from None
        except (ValueError, OSError, EOFError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith(("请先将播放位置", "该玩家", "证据过多")):
                raise ReviewError(str(exc)) from None
            raise ReviewError("战术数据无法读取，请检查回放是否完整。") from None
        return job, messages, _digest(messages)

    async def _generate(self, job, messages, model, profile, code):
        if profile is not None:
            return await self.provider.review(profile, code, job, messages)
        try:
            answer = await self.provider.request_review_json(messages)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            raise ReviewError("模型响应超时，请稍后重试。", HTTPStatus.GATEWAY_TIMEOUT) from None
        except httpx.HTTPStatusError as exc:
            message = {401: "AI 接口认证失败，请检查现有锐评配置。", 403: "AI 接口未授权此模型。",
                       429: "AI 接口繁忙或配额不足，请稍后再试。"}
            raise ReviewError(message.get(exc.response.status_code, "AI 接口返回异常，请稍后重试。"),
                              HTTPStatus.BAD_GATEWAY) from None
        except (httpx.HTTPError, OSError, RuntimeError, ValueError):
            raise ReviewError("暂时无法连接 AI 接口，请检查回放 AI 配置和网络。", HTTPStatus.BAD_GATEWAY) from None
        try:
            if len(library._encode(answer)) > 100_000:
                raise ValueError
            return dict(web_report(job, answer), model=model, source="api")
        except (ValueError, TypeError, KeyError, RecursionError):
            raise ReviewError("模型结果缺少有效结论或引用未通过校验，请重试。", HTTPStatus.BAD_GATEWAY) from None

    async def dispatch(self, body):
        action, code, tick, player, preview, hero = _selection(body)
        if action == "battles":
            async with self._read_slots:
                return await asyncio.to_thread(self._battles, code, preview)
        # The running UI always uses ReplayAI. A supplied test adapter stays
        # usable for offline checks without loading real settings or credentials.
        dedicated = isinstance(self.provider, ReplayAI)
        profile = self.provider.current(body.get("revision") if action == "analyse" else None) if dedicated else None
        model = profile.model if dedicated else self.provider.review_model()
        examples = [] if preview else await asyncio.to_thread(_examples, self.root, code)
        samples = [{**{k: e[k] for k in ("tick", "player", "model", "hero") if k in e},
                    **({"saved": True} if "receipt" in e else {})} for e in examples]
        info = dict(ready=bool(model), model=model, samples=samples, report=None)
        if action == "analyse" and not model:
            raise ReviewError("请在回放页的 AI 设置中单独配置接口，已有试跑仍可查看。", HTTPStatus.SERVICE_UNAVAILABLE)
        async with self._read_slots:
            job, messages, digest = await asyncio.to_thread(self._resolve, code, preview, tick, player, hero)
        info.update(timeline=job.timeline, canAnalyse=bool(job.tasks) and messages is not None)
        if dedicated:
            info["revision"] = profile.revision
            info["estimate"] = input_estimate(messages) if info["canAnalyse"] else None
            info["totals"] = await asyncio.to_thread(self.provider.summary, code)
            if profile.error:
                info["profileError"] = profile.error
        if messages is None:
            reason = "整局证据超过单次请求上限，仍可查看时间轴，或选择个人和片段复盘。"
            if action == "analyse":
                raise ReviewError(reason)
            return dict(info, unavailable=reason)
        if not job.tasks:
            if action == "analyse":
                raise ReviewError("这个时段的有效记录太少，暂时无法生成点评。")
            return info
        key = (model, profile.revision if dedicated else "", digest, code, preview)
        # All requests run on the server's one AsyncRunner loop. Concurrent tabs
        # with identical content share a single paid request.
        if key in self._reports and not body.get("example") and (action == "status" or not body.get("refresh")):
            self._reports.move_to_end(key)
            return dict(info, report=self._reports[key], cached=True)
        if action == "status":
            for entry in examples:
                if (tick, player, hero) != (entry["tick"], entry["player"], entry.get("hero")):
                    continue
                try:
                    # A prompt revision must not invalidate an existing paid answer.
                    # Still require an exact evidence digest and check every reference.
                    if digest != entry["digest"] and _digest(historical_messages(job)) != entry["digest"]:
                        if job.scope != "global" or _digest(historical_messages(job, legacy=True)) != entry["digest"]:
                            continue
                    report = dict(web_report(job, entry["answer"]), model=entry["model"], source="evaluation")
                    receipt = entry.get("receipt")
                    if receipt is not None:
                        shape(receipt, "input output total reasoning cached source")
                        require(receipt["source"] in ("reported", "estimated", "unknown") and
                                all(value is None or type(value) is int and 0 <= value < 2**45
                                    for k, value in receipt.items() if k != "source"), "无效的回放用量")
                        report.update(source="saved", usage=receipt)
                        info["cached"] = True
                    info["report"] = report
                except (ValueError, TypeError, KeyError):
                    continue
                break
            return dict(info, pending=key in self._inflight)
        task = self._inflight.get(key)
        shared = task is not None
        if task is None:
            if len(self._inflight) >= 2:
                raise ReviewError("已有两份复盘正在生成，请稍后再试。", HTTPStatus.TOO_MANY_REQUESTS)
            async def generate_once():
                try:
                    report = await self._generate(job, messages, model, profile, code)
                    self._reports[key] = report
                    while len(self._reports) > 32:
                        self._reports.popitem(last=False)
                    return report
                finally:
                    self._inflight.pop(key, None)

            task = asyncio.create_task(generate_once())
            self._inflight[key] = task
        result = await asyncio.shield(task)
        if dedicated:
            info["totals"] = await asyncio.to_thread(self.provider.summary, code)
        return dict(info, report=result, cached=False, shared=shared)

    def handle_request(self, handler, run):
        handler.close_connection = True
        if not library.local_request(handler):
            handler._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "message": "仅支持本机网页访问。"})
            return
        try:
            require(handler.headers.get_content_type() == "application/json"
                    and 0 < int(handler.headers.get("Content-Length", 0)) <= 2048, "请求格式无效")
            result = run(self.dispatch(handler._read_json_body()))
        except AIError as exc:
            handler._send_json(exc.status, {"ok": False, "message": str(exc), "usage": exc.usage})
        except ReviewError as exc:
            handler._send_json(exc.status, {"ok": False, "message": str(exc)})
        except (ValueError, TypeError, RecursionError):
            handler._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "复盘请求无效，请刷新页面。"})
        except Exception:
            handler._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "message": "复盘服务暂时不可用。"})
        else:
            handler._send_json(HTTPStatus.OK, {"ok": True, **result})
