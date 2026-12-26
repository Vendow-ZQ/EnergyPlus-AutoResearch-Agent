"""Read native tool calls, exposed reasoning, and streamed answer text."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from openai import APIError, OpenAI
from httpx import HTTPError

from ..events import EventSink


@dataclass
class ToolRequest:
    id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass
class ModelTurn:
    text: str
    calls: list[ToolRequest]
    continuation: list[dict[str, Any]]
    usage: dict | None = None


def token_usage(raw):
    if raw is None:
        return None

    def count(obj, *keys):
        for key in keys:
            value = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
            if type(value) is int and value >= 0:
                return value

    prompt = count(raw, "input_tokens", "prompt_tokens")
    completion = count(raw, "output_tokens", "completion_tokens")
    total = count(raw, "total_tokens")
    if total is not None:
        if prompt is None and completion is not None and completion <= total:
            prompt = total - completion
        if completion is None and prompt is not None and prompt <= total:
            completion = total - prompt
    cached = count(raw, "prompt_cache_hit_tokens")
    for key in ("input_tokens_details", "prompt_tokens_details"):
        details = raw.get(key) if isinstance(raw, dict) else getattr(raw, key, None)
        if cached is None:
            cached = count(details, "cached_tokens")
    return {"input": prompt, "output": completion, "cached_input": cached}


def merge_usage(previous, chunk):
    values = token_usage(getattr(chunk, "usage", None))
    if not values:
        return previous
    return {key: value if value is not None else (previous or {}).get(key)
            for key, value in values.items()}


class StreamInterrupted(RuntimeError):
    """The provider closed a response without a terminal event."""


def stream_chat_completion(
    client: OpenAI, model: str, messages: list[dict[str, Any]], emit: EventSink, *, tools: Sequence[dict[str, Any]],
    tools_enabled: bool = True, on_open: Callable[[], None], include_usage: bool = False,
) -> ModelTurn:
    options: dict[str, Any] = {"tools": [{"type": "function", "function": schema} for schema in tools]} if tools else {}
    if include_usage:
        options["stream_options"] = {"include_usage": True}
    if not tools_enabled:
        options["tool_choice"] = "none"
    text: list[str] = []
    reasoning_content: list[str] = []
    calls: dict[int, ToolRequest] = {}
    usage = finish_reason = None
    with client.chat.completions.create(model=model, messages=messages, stream=True, **options) as stream:
        on_open()
        chunks = iter(stream)
        for chunk in chunks:
            usage = merge_usage(usage, chunk)
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            finish_reason = choice.finish_reason
            delta = choice.delta
            if delta is None:
                if finish_reason:
                    break
                continue
            extra = delta.model_extra or {}
            primary = extra.get("reasoning_content")
            reasoning = primary or extra.get("reasoning") or extra.get("thinking")
            if isinstance(reasoning, str) and reasoning:
                emit({"kind": "reasoning", "text": reasoning})
            if isinstance(primary, str):
                reasoning_content.append(primary)
            summary = extra.get("reasoning_summary")
            if isinstance(summary, str) and summary:
                emit({"kind": "summary", "text": summary})
            details = extra.get("reasoning_details")
            if isinstance(details, list):
                for detail in details:
                    if not isinstance(detail, dict):
                        continue
                    summary = detail.get("summary")
                    if isinstance(summary, str) and summary and summary != extra.get("reasoning_summary"):
                        emit({"kind": "summary", "text": summary})
                    detail_text = detail.get("text")
                    if isinstance(detail_text, str) and detail_text and detail_text != reasoning:
                        emit({"kind": "reasoning", "text": detail_text})
            if isinstance(delta.content, str) and delta.content:
                text.append(delta.content)
                emit({"kind": "answer_delta", "text": delta.content})
            for part in delta.tool_calls or []:
                call = calls.setdefault(part.index, ToolRequest())
                if part.id:
                    call.id = part.id
                if part.function is not None:
                    call.name += part.function.name or ""
                    call.arguments += part.function.arguments or ""
            if finish_reason:
                break

        if include_usage and finish_reason and (not usage or None in (usage["input"], usage["output"])):
            # Some compatible providers deliver counts in a final choices=[] event.
            # A lost trailer must never cause a successful decision to be retried.
            try:
                for trailer in chunks:
                    usage = merge_usage(usage, trailer)
                    if usage and None not in (usage["input"], usage["output"]):
                        break
            except (HTTPError, APIError, ValueError):
                pass
    if not finish_reason:
        raise StreamInterrupted("模型流在完成前断开。")
    if finish_reason in ("length", "content_filter"):
        raise RuntimeError(f"模型响应未完成（{finish_reason}）。")
    ordered = [calls[index] for index in sorted(calls)]
    if finish_reason == "tool_calls" and not ordered:
        raise RuntimeError("API 报告工具调用，但未返回调用内容。")
    answer = "".join(text)
    continuation: dict[str, Any] = {"role": "assistant", "content": answer or None}
    if ordered:
        continuation["tool_calls"] = [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
            for call in ordered
        ]
        if reasoning_content:
            continuation["reasoning_content"] = "".join(reasoning_content)
    return ModelTurn(answer, ordered, [continuation], usage)


def stream_responses(
    client: OpenAI, model: str, messages: list[dict[str, Any]], emit: EventSink, *, tools: Sequence[dict[str, Any]],
    tools_enabled: bool = True, on_open: Callable[[], None],
) -> ModelTurn:
    options: dict[str, Any] = {"tools": [{"type": "function", **schema} for schema in tools]} if tools else {}
    if not tools_enabled:
        options["tool_choice"] = "none"
    visible_reasoning = {
        "response.reasoning_text.delta": "reasoning",
        "response.reasoning_summary_text.delta": "summary",
    }
    streamed: set[str] = set()
    response = None
    with client.responses.create(
        model=model, input=messages, stream=True, store=False,
        reasoning={"summary": "auto"}, include=["reasoning.encrypted_content"], **options,
    ) as stream:
        on_open()
        for event in stream:
            if event.type in visible_reasoning and event.delta:
                kind = visible_reasoning[event.type]
                streamed.add(kind)
                emit({"kind": kind, "text": event.delta})
            elif event.type == "response.output_text.delta" and event.delta:
                emit({"kind": "answer_delta", "text": event.delta})
            elif event.type == "response.completed":
                response = event.response
                break
            elif event.type in ("response.failed", "response.incomplete", "error"):
                raise RuntimeError(f"模型响应未完成（{event.type}）。")
    if response is None:
        raise StreamInterrupted("模型流在完成前断开。")
    calls = []
    continuation = []
    for item in response.output:
        if item.type == "function_call":
            calls.append(ToolRequest(item.call_id, item.name, item.arguments))
        elif item.type == "reasoning":
            for kind, parts in (("summary", item.summary), ("reasoning", getattr(item, "content", None))):
                if kind not in streamed:
                    for part in parts or []:
                        emit({"kind": kind, "text": part.text})
        continuation.append(item.model_dump(mode="json", exclude_none=True))
    return ModelTurn(response.output_text, calls, continuation, token_usage(getattr(response, "usage", None)))
