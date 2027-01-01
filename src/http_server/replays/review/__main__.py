"""Local CLI. Extract, plan, request and check never contact a model."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import check_answer, prepare, read_packet, validate_packet


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _job(args, packet):
    local = {}
    for path in args.local_answer:
        answer = _read(path)
        if not isinstance(answer, dict) or not isinstance(answer.get("scope_id"), str):
            raise ValueError("局部回答缺少 scope_id")
        key = answer["scope_id"]
        if key in local:
            raise ValueError(f"重复的局部回答 {key}")
        local[key] = answer
    return prepare(packet, args.scope, local_answers=local)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Overstats 离线 AI 复盘框架")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name, help_text in [
        ("extract", "读取已解析的本地回放目录，导出匿名证据"),
        ("plan", "列出当前能回答的问题与缺项"),
        ("request", "生成消息 JSON，不发请求"),
        ("check", "校验模型原始回答，补充定位信息和缺项"),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("-o", "--out", type=Path, help="写入文件，省略时写入标准输出")
        command.add_argument("path", type=Path, help="回放目录" if name == "extract" else "复盘输入 JSON")
        if name == "extract":
            command.add_argument("--match-id", required=True, help="本局唯一代号，如 KR01")
            command.add_argument("--clip", type=int, nargs=2, metavar=("START", "END"))
            command.add_argument("--at", type=int, help="关注的原始帧")
            command.add_argument("--focus", nargs="+", default=[], help="关注玩家，如 A04 B09")
            command.add_argument("--snapshots", nargs="+", type=int, default=[], help="加取全员位置的原始帧")
        else:
            command.add_argument("--scope", default="global", help="global 或局部窗口编号")
            command.add_argument("--local-answer", default=[], action="append", type=Path,
                                 help="整局分析引用的局部模型原始回答，可重复指定")
            if name == "check":
                command.add_argument("answer", type=Path, help="模型原始回答 JSON")
    args = parser.parse_args(argv)
    try:
        inputs = [args.path, *getattr(args, "local_answer", [])]
        if args.cmd == "check":
            inputs.append(args.answer)
        if args.out and args.out.resolve() in {p.resolve() for p in inputs}:
            raise ValueError("不能覆盖输入文件")
        if args.cmd == "extract":
            if args.out and args.out.resolve().is_relative_to(args.path.resolve()):
                raise ValueError("导出文件请放在原回放目录以外")
            result = read_packet(args.path, match_id=args.match_id, clip=args.clip,
                                 focus=args.focus, focus_tick=args.at, snapshots=args.snapshots)
        else:
            packet = validate_packet(_read(args.path))
            job = _job(args, packet)
            if args.cmd == "plan":
                result = {"match_id": job.match["id"], "scope_id": job.scope_id,
                          "evidence_rows": len(job.evidence),
                          "active": {k: v["title"] for k, v in job.tasks.items()},
                          "blocked": job.blocked}
            elif args.cmd == "request":
                if not job.tasks:
                    raise ValueError("当前证据未满足任何问题，请先运行 plan")
                result = {"messages": job.messages()}
            else:
                result = check_answer(job, _read(args.answer))
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf8")
        else:
            sys.stdout.write(text)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
