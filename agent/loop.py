"""Agent Loop stages and a runner that uses only the Python standard library."""

from collections.abc import Callable, Iterator
from typing import Any, Literal, NotRequired, TypedDict


class ToolCall(TypedDict):
    kind: Literal["tool"]
    name: str
    arguments: dict[str, Any]


class Stop(TypedDict):
    kind: Literal["stop"]
    reason: str


class Observation(TypedDict):
    summary: str
    goal_reached: bool
    data: NotRequired[dict[str, Any]]


class LoopInput(TypedDict):
    goal: str
    max_rounds: int


class LoopState(LoopInput, total=False):
    rounds: int
    action: ToolCall
    tool_result: dict[str, Any]
    observation: Observation | None
    stop_reason: Literal["invalid_input", "goal_reached", "round_limit", "planner_stop", "failed"] | None
    detail: str | None


def enter(state: LoopState) -> LoopState:
    goal = state.get("goal")
    rounds = state.get("max_rounds")
    if not isinstance(goal, str) or not goal.strip():
        return {"rounds": 0, "stop_reason": "invalid_input", "detail": "实验目标不能为空。"}
    if type(rounds) is not int or rounds < 1:
        return {"rounds": 0, "stop_reason": "invalid_input", "detail": "循环轮数上限必须为正整数。"}
    return {"rounds": 0, "observation": None, "stop_reason": None, "detail": None}


def should_continue(state: LoopState) -> Literal["continue", "end"]:
    return "end" if state.get("stop_reason") else "continue"


def failure(stage: str, error: Exception) -> LoopState:
    return {"stop_reason": "failed", "detail": f"{stage} ({type(error).__name__}): {error}"}


def make_nodes(
    *,
    plan: Callable[[LoopState], ToolCall | Stop],
    execute: Callable[[ToolCall], dict[str, Any]],
    observe: Callable[[ToolCall, dict[str, Any]], Observation],
) -> dict[str, Callable[[LoopState], LoopState]]:
    """Adapt a planner, executor, and observer to common state updates."""

    def decide(state: LoopState) -> LoopState:
        try:
            decision = plan(state)
            if decision["kind"] == "stop":
                return {"stop_reason": "planner_stop", "detail": decision["reason"]}
            if decision["kind"] != "tool" or not decision["name"].strip() or not isinstance(decision["arguments"], dict):
                raise ValueError("规划器必须返回工具名和参数对象，或给出停止理由。")
            return {"action": decision}
        except Exception as error:
            return failure("plan", error)

    def act(state: LoopState) -> LoopState:
        rounds = state["rounds"] + 1
        try:
            return {"rounds": rounds, "tool_result": execute(state["action"])}
        except Exception as error:
            return {"rounds": rounds, **failure("act", error)}

    def collect(state: LoopState) -> LoopState:
        try:
            observation = observe(state["action"], state["tool_result"])
            if type(observation["goal_reached"]) is not bool:
                raise ValueError("观察结果的 goal_reached 必须为布尔值。")
        except Exception as error:
            return failure("observe", error)

        if observation["goal_reached"]:
            return {"observation": observation, "stop_reason": "goal_reached"}
        if state["rounds"] >= state["max_rounds"]:
            return {"observation": observation, "stop_reason": "round_limit"}
        return {"observation": observation}

    return {"enter": enter, "plan": decide, "act": act, "observe": collect}


LoopEvent = tuple[str, LoopState]


def stream_python(
    inputs: LoopInput, nodes: dict[str, Callable[[LoopState], LoopState]]
) -> Iterator[LoopEvent]:
    """Run the loop with a while statement and yield after each node."""
    state: LoopState = {**inputs}
    update = nodes["enter"](state)
    state = {**state, **update}
    yield "enter", update

    while should_continue(state) == "continue":
        for name in ("plan", "act", "observe"):
            update = nodes[name](state)
            state = {**state, **update}
            yield name, update
            if should_continue(state) == "end":
                return
