"""Run a model turn, execute requested local tools, and report progress."""

import json
from importlib.resources import files
from typing import Any

from ..events import EventSink
from ..llm.client import open_model, require_text
from ..tools.registry import TOOL_SCHEMAS, execute_tool


MAX_TOOL_ROUNDS = 4
TOOL_INSTRUCTIONS = files("agent").joinpath("prompts", "chat.md").read_text(encoding="utf-8").strip()


def run_agent(
    messages: list[dict[str, str]], *, profile: str, model: str | None, emit: EventSink,
) -> str:
    context: list[dict[str, Any]] = [{"role": "system", "content": TOOL_INSTRUCTIONS}, *messages]
    seen_ids: set[str] = set()
    with open_model(profile, model=model) as client:
        for round_index in range(MAX_TOOL_ROUNDS + 1):
            emit({"kind": "status", "text": "正在请求模型…" if not round_index else "已将工具结果交给模型…"})
            tools = TOOL_SCHEMAS if round_index < MAX_TOOL_ROUNDS else ()
            step = client.stream(context, emit, tools=tools)
            if not step.calls:
                return require_text(step.text)
            if round_index == MAX_TOOL_ROUNDS:
                raise RuntimeError("模型请求的工具调用轮数已达上限。")
            ids = {call.id for call in step.calls}
            if "" in ids or len(ids) != len(step.calls) or ids & seen_ids:
                raise RuntimeError("API 返回了缺失或重复的工具调用 ID。")
            seen_ids.update(ids)
            context.extend(step.continuation)
            for call in step.calls:
                emit({"kind": "plan", "text": f"{call.name} {call.arguments}"})
                emit({"kind": "execute", "text": f"运行 {call.name}"})
                result = json.dumps(execute_tool(call.name, call.arguments), ensure_ascii=False)
                emit({"kind": "observe", "text": result})
                context.append(client.tool_output(call.id, result))
