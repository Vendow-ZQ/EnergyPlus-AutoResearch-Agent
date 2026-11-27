"""Events shared by model streaming, Agent execution, and chat consumers."""

from collections.abc import Callable
from typing import Literal, TypedDict


class AgentEvent(TypedDict):
    kind: Literal["status", "reasoning", "summary", "answer_delta", "plan", "execute", "observe"]
    text: str


EventSink = Callable[[AgentEvent], None]
REASONING_EVENTS = ("reasoning", "summary")


def append_event(events: list[AgentEvent], event: AgentEvent) -> None:
    if events and event["kind"] in REASONING_EVENTS and events[-1]["kind"] == event["kind"]:
        events[-1]["text"] += event["text"]
    else:
        events.append(event.copy())
