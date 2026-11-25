"""Run the shared research loop stages as a LangGraph state graph."""

from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph

from .loop import LoopInput, LoopState, Observation, Stop, ToolCall, make_nodes, should_continue


__all__ = ["LoopInput", "LoopState", "Observation", "Stop", "ToolCall", "build_loop"]


def build_loop(
    *,
    plan: Callable[[LoopState], ToolCall | Stop],
    execute: Callable[[ToolCall], dict[str, Any]],
    observe: Callable[[ToolCall, dict[str, Any]], Observation],
):
    """Compile the shared stages with LangGraph conditional edges."""
    graph = StateGraph(LoopState, input_schema=LoopInput)
    for name, node in make_nodes(plan=plan, execute=execute, observe=observe).items():
        graph.add_node(name, node)
    graph.add_edge(START, "enter")
    graph.add_conditional_edges("enter", should_continue, {"continue": "plan", "end": END})
    graph.add_conditional_edges("plan", should_continue, {"continue": "act", "end": END})
    graph.add_conditional_edges("act", should_continue, {"continue": "observe", "end": END})
    graph.add_conditional_edges("observe", should_continue, {"continue": "plan", "end": END})
    return graph.compile()
