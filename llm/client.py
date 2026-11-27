"""Select the configured API and expose replies through one model client."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI

from ..events import EventSink
from .config import DEFAULT_PROFILE, ApiFormat, ModelConfig, load_config
from .stream import ModelTurn, stream_chat_completion, stream_responses


@contextmanager
def api_errors(api_format: ApiFormat) -> Iterator[None]:
    try:
        yield
    except APITimeoutError:
        raise RuntimeError("模型请求超时。") from None
    except APIStatusError as error:
        raise RuntimeError(f"模型接口返回 HTTP {error.status_code}（{api_format}）。") from None
    except APIConnectionError:
        raise RuntimeError("模型接口连接失败，请检查 API 地址和网络。") from None
    except (APIError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise RuntimeError("模型接口未返回有效响应。") from None


def require_text(text: str | None) -> str:
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("模型没有返回回答正文。")
    return text


class ModelClient:
    def __init__(self, client: OpenAI, config: ModelConfig):
        self.client = client
        self.config = config

    def complete(self, messages: list[dict[str, str]]) -> str:
        with api_errors(self.config.api_format):
            if self.config.api_format == "responses":
                response = self.client.responses.create(model=self.config.model, input=messages, store=False)
                if response.status in ("failed", "incomplete"):
                    raise RuntimeError(f"模型响应未完成（{response.status}）。")
                return require_text(response.output_text)
            completion = self.client.chat.completions.create(model=self.config.model, messages=messages)
            return require_text(completion.choices[0].message.content if completion.choices else None)

    def stream(
        self, messages: list[dict[str, Any]], emit: EventSink, *, tools: Sequence[dict[str, Any]],
    ) -> ModelTurn:
        read_stream = stream_responses if self.config.api_format == "responses" else stream_chat_completion
        with api_errors(self.config.api_format):
            return read_stream(self.client, self.config.model, messages, emit, tools=tools)

    def tool_output(self, call_id: str, result: str) -> dict[str, str]:
        if self.config.api_format == "responses":
            return {"type": "function_call_output", "call_id": call_id, "output": result}
        return {"role": "tool", "tool_call_id": call_id, "content": result}


@contextmanager
def open_model(profile: str = DEFAULT_PROFILE, *, model: str | None = None) -> Iterator[ModelClient]:
    config = load_config(profile, model=model)
    with OpenAI(base_url=config.base_url, api_key=config.api_key, timeout=60.0, max_retries=0) as client:
        yield ModelClient(client, config)
