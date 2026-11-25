"""Use the same deterministic adapters to demonstrate both loop runners."""

from collections.abc import Generator
from typing import Any, Literal

from ..research.loop import LoopEvent, LoopInput, LoopState, Observation, ToolCall, make_nodes, stream_python


Engine = Literal["python", "langgraph"]


def demo_plan(state: LoopState) -> ToolCall:
    previous = state.get("observation")
    completed_round = previous["data"]["completed_round"] if previous else 0
    return {
        "kind": "tool",
        "name": "demo_step",
        "arguments": {"round": completed_round + 1},
    }


def demo_execute(action: ToolCall) -> dict[str, Any]:
    return action["arguments"]


def demo_observe(action: ToolCall, result: dict[str, Any]) -> Observation:
    completed_round = result["round"]
    return {
        "summary": f"{action['name']} 完成第 {completed_round} 轮",
        "goal_reached": completed_round == 2,
        "data": {"completed_round": completed_round},
    }


def demo_events(engine: Engine, inputs: LoopInput) -> Generator[LoopEvent, None, None]:
    if engine == "python":
        nodes = make_nodes(plan=demo_plan, execute=demo_execute, observe=demo_observe)
        yield from stream_python(inputs, nodes)
        return

    from ..research.graph import build_loop

    graph = build_loop(plan=demo_plan, execute=demo_execute, observe=demo_observe)
    config = {"recursion_limit": max(5, 3 * inputs["max_rounds"] + 5)}
    with_updates = graph.stream(inputs, config=config, stream_mode="updates")
    for updates in with_updates:
        yield from updates.items()


def describe_event(node: str, state: LoopState) -> str:
    if state.get("detail"):
        return str(state["detail"])
    if node == "plan":
        previous = state.get("observation")
        summary = previous["summary"] if previous else "无"
        return f"第 {state['rounds'] + 1} 轮规划，读取上一轮观察：{summary}"
    if node == "act":
        return f"执行占位动作 {state['action']['name']}"
    if node == "observe" and (observation := state.get("observation")):
        return f"观察：{observation['summary']}"
    return "目标与轮数上限有效，进入循环。"
