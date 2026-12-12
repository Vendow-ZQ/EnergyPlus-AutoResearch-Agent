"""Run a model turn, execute requested local tools, and report progress."""

import json
import os
from importlib.resources import files
from time import monotonic
from typing import Any

from ..events import EventSink
from ..llm.client import open_model, require_text
from ..tools.registry import TOOL_SCHEMAS, execute_tool, repeated_observation, reusable_call_key


DEFAULT_TOOL_TIME_LIMIT_SECONDS = 180
TOOL_INSTRUCTIONS = files("agent").joinpath("prompts", "chat.md").read_text(encoding="utf-8").strip()
FINAL_ANSWER_INSTRUCTIONS = (
    "Tool execution has stopped for this turn. Answer now from the tool results already returned. "
    "State which requested details could not be verified. Do not request any more tools."
)


def tool_time_limit() -> int:
    name = "AGENT_TOOL_TIME_LIMIT_SECONDS"
    try:
        limit = int(os.environ.get(name, str(DEFAULT_TOOL_TIME_LIMIT_SECONDS)))
    except ValueError:
        limit = 0
    if limit < 1:
        raise ValueError(f"{name} 必须是正整数。")
    return limit


def incomplete_answer(reason: str, *, has_tool_results: bool) -> str:
    message = f"The analysis is incomplete. {reason}"
    if has_tool_results:
        message += "\n\nThe activity log contains the available tool results."
    return message


def run_agent(
    messages: list[dict[str, str]], *, profile: str, model: str | None, emit: EventSink,
) -> str:
    time_limit = tool_time_limit()
    started_at = monotonic()
    deadline = started_at + time_limit
    context: list[dict[str, Any]] = [{"role": "system", "content": TOOL_INSTRUCTIONS}, *messages]
    seen_ids: set[str] = set()
    completed_reads: dict[tuple[str, str], str] = {}
    seen_observations: set[tuple[str, str]] = set()
    has_tool_results = stalled_last_step = False
    stop_reason = f"Tool use reached the {time_limit}-second time limit."
    with open_model(profile, model=model) as client:
        while (now := monotonic()) < deadline:
            emit({"kind": "status", "text": f"正在请求模型（工具阶段已用 {int(now - started_at)} 秒）…"})
            try:
                step = client.stream(context, emit, tools=TOOL_SCHEMAS)
                if not step.calls:
                    return require_text(step.text)
                ids = {call.id for call in step.calls}
                if "" in ids or len(ids) != len(step.calls) or ids & seen_ids:
                    raise RuntimeError("API 返回了缺失或重复的工具调用 ID。")
            except RuntimeError as error:
                if not has_tool_results:
                    raise
                return incomplete_answer(str(error), has_tool_results=True)

            seen_ids.update(ids)
            context.extend(step.continuation)
            has_new_information = False
            for call in step.calls:
                emit({"kind": "plan", "text": f"{call.name} {call.arguments}"})
                key = reusable_call_key(call.name, call.arguments)
                if key is not None and key in completed_reads:
                    result = {
                        "status": "already_returned",
                        "original_call_id": completed_reads[key],
                        "message": "Use the earlier result or change the filters or page offset.",
                    }
                elif monotonic() >= deadline:
                    result = {"status": "not_executed", "reason": "Tool time budget reached."}
                else:
                    emit({"kind": "execute", "text": f"运行 {call.name}"})
                    result = execute_tool(call.name, call.arguments)
                    has_tool_results = True
                    failed = "error" in result
                    if repeated_observation(call.name, call.arguments, result):
                        observation = (call.name, json.dumps(result, sort_keys=True))
                        has_new_information |= observation not in seen_observations
                        seen_observations.add(observation)
                    else:
                        has_new_information = True
                    if key is not None and not failed:
                        completed_reads[key] = call.id

                output = json.dumps(result, ensure_ascii=False)
                emit({"kind": "observe", "text": output})
                context.append(client.tool_output(call.id, output))

            if monotonic() >= deadline:
                break
            if stalled_last_step and not has_new_information:
                stop_reason = "Tool use stopped after returning no new information."
                break
            stalled_last_step = not has_new_information

        emit({"kind": "status", "text": "正在根据已有工具结果生成回复…"})
        context[0]["content"] = f"{TOOL_INSTRUCTIONS}\n\n{FINAL_ANSWER_INSTRUCTIONS}"
        try:
            final = client.stream(context, emit, tools=TOOL_SCHEMAS, tools_enabled=False)
        except RuntimeError as error:
            reason = str(error)
        else:
            if not final.calls and final.text.strip():
                return f"{final.text}\n\n{stop_reason}"
            reason = "The model requested additional tool calls." if final.calls else "The model returned no analysis."

        return incomplete_answer(f"{stop_reason} {reason}", has_tool_results=has_tool_results)
