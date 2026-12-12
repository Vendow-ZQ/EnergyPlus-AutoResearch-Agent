"""Parse and dispatch the agent's terminal commands."""

import argparse
import json
import sys
from pathlib import Path
from subprocess import TimeoutExpired

from ..llm.client import open_model
from ..llm.config import DEFAULT_PROFILE, normalize_profile


def main() -> int:
    parser = argparse.ArgumentParser(description="运行建筑实验 Agent 的终端命令。")
    commands = parser.add_subparsers(dest="command", required=True)
    model_options = argparse.ArgumentParser(add_help=False)
    model_options.add_argument("--profile", default=DEFAULT_PROFILE, type=normalize_profile, help="API 配置名，例如 secondary")
    model_options.add_argument("--model", help="覆盖所选配置的默认模型")
    commands.add_parser("tui", parents=[model_options], help="开启新的全屏聊天会话")
    ask = commands.add_parser("ask", parents=[model_options], help="单次调用模型")
    ask.add_argument("prompt", help="发送给模型的消息")
    web = commands.add_parser("web", help="启动本地 AutoResearch 研究工作台")
    web.add_argument("--port", type=int, metavar="PORT", default=8765)
    study = commands.add_parser("study", help="启动、恢复或查看两轮 EnergyPlus 研究批次")
    study_commands = study.add_subparsers(dest="study_action", required=True)
    start = study_commands.add_parser("start", parents=[model_options], help="冻结实验配置并启动批次")
    start.add_argument("study_id", help="本地研究批次 ID")
    start.add_argument("case", type=Path, help="研究案例 JSON")
    start.add_argument("--policy", choices=("model", "reference"), default="model", help="第二轮的方案选择策略")
    resume = study_commands.add_parser("resume", help="从已记录的轮次和作业继续")
    resume.add_argument("study_id")
    status = study_commands.add_parser("status", help="查看批次和当前后台作业")
    status.add_argument("study_id")
    for driver in (start, resume):
        driver.add_argument("--no-wait", action="store_true", help="提交或发现后台作业后返回")
    args = parser.parse_args()

    if args.command == "tui":
        from .tui import run_tui

        return run_tui(profile=args.profile, model=args.model)

    if args.command == "web":
        from .web import serve

        try:
            return serve(args.port)
        except OSError as error:
            print(f"工作台启动失败：{error}", file=sys.stderr)
            return 1

    if args.command == "study":
        from ..research.application import run_study, start_study, study_status

        try:
            if args.study_action == "status":
                result = study_status(args.study_id)
            else:
                if args.study_action == "start":
                    start_study(args.study_id, args.case, policy=args.policy, profile=args.profile, model=args.model)
                result = run_study(args.study_id, wait=not args.no_wait)
        except KeyboardInterrupt:
            print("已中止等待。若批次已启动，可用 study resume 继续。", file=sys.stderr)
            return 130
        except (ValueError, RuntimeError, OSError, TimeoutExpired) as error:
            print(f"研究批次：{error}", file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(args.study_action != "status" and result["status"] == "failed")

    messages = [{"role": "user", "content": args.prompt}]
    try:
        with open_model(args.profile, model=args.model) as client:
            print(client.complete(messages))
    except (ValueError, RuntimeError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0
