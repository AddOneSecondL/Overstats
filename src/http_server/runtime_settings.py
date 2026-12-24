"""Local settings editor. Only literal assignments in the schema are editable."""
import ast
import hashlib
import os
import tempfile
import threading
from pathlib import Path

from .local_profile import config

PATH = Path(config.__file__).resolve()
LOCK = threading.RLock()
_last = None
# group, label, type, min, max
SCHEMA = {
    "SHOW_DASHEN_PROMO": ("大神渲染", "显示战绩查询宣传横幅", bool, 0, 1),
    "DASHEN_CURRENT_SEASON": ("大神渲染", "当前赛季下限", int, 1, 999),
    "DASHEN_HISTORY_START_SEASON": ("历史段位", "起始赛季", int, 1, 999),
    "HERO_MODULE_MODE": ("英雄矩形树图", "数据来源", int, 0, 1),
    "OW_HERO_LEADERBOARD_CN_SEASON": ("英雄排行榜", "国服赛季", int, 1, 999),
    "PATCH_NOTES_USE_INTERNATIONAL_PROXY": ("补丁说明", "英文补丁使用已有国际代理", bool, 0, 1),
    "ANALYSIS_OPENAI_MODEL": ("AI 分析", "OpenAI 模型", str, 0, 200),
    "ANALYSIS_PERSONA_PROMPT": ("AI 分析", "对局点评提示词", str, 0, 16384),
    "USE_STREAM_RESPONSE": ("服务", "默认流式响应", bool, 0, 1),
    "API_PORT": ("启动设置 · 重启生效", "服务端口", int, 1, 65535),
    "DASHEN_MAX_CONCURRENT_REQUESTS": ("启动设置 · 重启生效", "大神并发数", int, 1, 128),
    "DASHEN_ACCOUNT_MAX_REQUESTS_PER_SECOND": ("启动设置 · 重启生效", "单账号请求上限", int, 1, 1000),
    "DASHEN_ACCOUNT_RATE_LIMIT_WINDOW_SECONDS": ("启动设置 · 重启生效", "限流窗口（秒）", float, 0.2, 3600),
    "DASHEN_ACCOUNT_FAILURE_COOLDOWN_SECONDS": ("启动设置 · 重启生效", "账号失败冷却（秒）", int, 1, 86400),
    "ENABLE_DATABASE_WRITE": ("启动设置 · 重启生效", "数据库写入（网页模式始终关闭）", bool, 0, 1),
}
RESTART = {key for key, spec in SCHEMA.items() if spec[0].startswith("启动设置")}


def validate(key, value):
    _, label, kind, low, high = SCHEMA[key]
    if kind is float and type(value) is int:
        value = float(value)
    if type(value) is not kind or not low <= (len(value) if kind is str else value) <= high:
        raise ValueError(f"请检查{label}")
    return value


def parse(raw):
    tree = ast.parse(raw)
    values, locations = {}, {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        key = getattr(node.targets[0], "id", None)
        if key not in SCHEMA:
            continue
        literal = node.value
        stripped = (key == "ANALYSIS_PERSONA_PROMPT" and isinstance(literal, ast.Call)
                    and isinstance(literal.func, ast.Attribute) and literal.func.attr == "strip"
                    and not literal.args and not literal.keywords)
        if stripped:
            literal = literal.func.value
        if not isinstance(literal, ast.Constant) or key in values:
            raise ValueError("配置项必须是唯一的常量赋值")
        value = validate(key, literal.value)
        values[key] = value.strip() if stripped else value
        locations[key] = literal
    return values, locations


def stamp():
    stat = PATH.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def apply(values, version):
    global _last
    vars(config).update({k: v for k, v in values.items() if k not in RESTART})
    _last = version


def refresh():
    try:
        with LOCK:
            version = stamp()
            if version != _last:
                values, _ = parse(PATH.read_bytes())
                apply(values, version)
    except (OSError, ValueError, SyntaxError):
        pass  # An incomplete external edit must not break running queries.


def settings(body):
    with LOCK:
        try:
            version = stamp()
            raw = PATH.read_bytes()
            values, spans = parse(raw)
            revision = hashlib.sha256(raw).hexdigest()
            if body["action"] == "settings_save":
                if body.get("revision") != revision:
                    return {"ok": False, "message": "配置已在其他位置修改，请重新打开设置"}
                changes = body.get("changes")
                if not isinstance(changes, dict) or not changes.keys() <= values.keys():
                    raise ValueError("不支持的配置项")
                offsets = [3 if raw.startswith(bytes.fromhex("efbbbf")) else 0]
                offsets.extend(i + 1 for i, byte in enumerate(raw) if byte == 10)
                for key in sorted(changes, key=lambda k: spans[k].lineno, reverse=True):
                    node = spans[key]
                    value = validate(key, changes[key])
                    left = offsets[node.lineno-1] + node.col_offset
                    right = offsets[node.end_lineno-1] + node.end_col_offset
                    raw = raw[:left] + repr(value).encode("utf8") + raw[right:]
                values, _ = parse(raw)
                if version != stamp():
                    raise ValueError("配置已更新，请重新打开设置")
                if changes:
                    with tempfile.NamedTemporaryFile(dir=PATH.parent, delete=False) as out:
                        temp = Path(out.name)
                        out.write(raw)
                    try:
                        os.replace(temp, PATH)
                    finally:
                        temp.unlink(missing_ok=True)
                    revision = hashlib.sha256(raw).hexdigest()
                    version = stamp()
            apply(values, version)
            return {"revision": revision, "fields": [
                dict(key=k, group=group, label=label, value=values[k], min=low, max=high,
                     restart=k in RESTART)
                for k, (group, label, _, low, high) in SCHEMA.items() if k in values
            ]}
        except (OSError, SyntaxError, UnicodeError, OverflowError):
            return {"ok": False, "message": "无法读写 config.py，请检查文件权限和语法"}
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}
