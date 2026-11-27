"""Parse and dispatch the agent's terminal commands."""

import argparse
import sys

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
    args = parser.parse_args()

    if args.command == "tui":
        from .tui import run_tui

        return run_tui(profile=args.profile, model=args.model)

    messages = [{"role": "user", "content": args.prompt}]
    try:
        with open_model(args.profile, model=args.model) as client:
            print(client.complete(messages))
    except (ValueError, RuntimeError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0
