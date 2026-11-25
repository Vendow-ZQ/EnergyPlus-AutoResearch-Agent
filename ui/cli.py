"""Run the agent loop from the terminal."""

import argparse
import sys

from ..research.loop import LoopInput, LoopState
from .loop_demo import Engine, demo_events, describe_event


def main() -> int:
    parser = argparse.ArgumentParser(description="运行建筑实验 Agent 的循环骨架。")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="用本地占位实现演示循环")
    demo.add_argument("--goal", required=True, help="本次运行的目标描述")
    demo.add_argument("--engine", choices=("python", "langgraph"), default="langgraph")
    demo.add_argument("--max-rounds", type=int, default=3, help="允许发起的最多动作轮数")
    tui = commands.add_parser("tui", help="打开可续接的多轮聊天界面")
    tui.add_argument("--session", default="default", help="会话 ID，使用同一 ID 续聊")
    tui.add_argument("--profile", default="default", help="API 配置名，例如 secondary")
    tui.add_argument("--model", help="覆盖所选配置的默认模型")
    args = parser.parse_args()

    if args.command == "tui":
        from .tui import run_tui

        return run_tui(args.session, profile=args.profile, model=args.model)
    inputs: LoopInput = {"goal": args.goal, "max_rounds": args.max_rounds}
    return run_demo(inputs, args.engine)


def run_demo(inputs: LoopInput, engine: Engine) -> int:
    state: LoopState = {**inputs}
    try:
        for node, update in demo_events(engine, inputs):
            state.update(update)
            if node != "enter":
                print(describe_event(node, state))
    except KeyboardInterrupt:
        print("循环由用户中断。", file=sys.stderr)
        return 130

    print(f"退出原因 {state['stop_reason']}，已执行 {state['rounds']} 轮。")
    if state.get("detail"):
        print(state["detail"], file=sys.stderr)
    if state["stop_reason"] == "invalid_input":
        return 2
    return int(state["stop_reason"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
