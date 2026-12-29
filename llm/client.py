"""Select the configured API and expose replies through one model client."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import isfinite
from random import uniform
from time import monotonic, sleep
from typing import Any, TypeVar

from httpx import Timeout
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI

from ..events import EventSink
from .config import DEFAULT_PROFILE, ModelConfig, load_config, profile_prefix
from .stream import ModelTurn, StreamInterrupted, stream_chat_completion, stream_responses


T = TypeVar("T")
TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504, 529}
TERMINAL_QUOTA_CODES = ("insufficient_quota", "billing_hard_limit_reached", "usage_limit_reached")
MAX_RETRY_AFTER_SECONDS = 60
ENGLISH_INSTRUCTION = (
    "Reason in English, and use English for any reasoning summary you provide. "
    "Write all generated prose in English regardless of the language of the user input or prior messages. "
    "This includes the final answer and natural-language JSON values such as hypotheses, rationales, and assessments. "
    "Follow the requested format and preserve exact identifiers, file paths, and required quotations."
)


def with_language_instruction(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
        system = {**messages[0], "content": f"{ENGLISH_INSTRUCTION}\n\n{messages[0]['content']}"}
        return [system, *messages[1:]]
    return [{"role": "system", "content": ENGLISH_INSTRUCTION}, *messages]


def retry_delay(error: APIError | StreamInterrupted, retries: int) -> float | None:
    if isinstance(error, APIStatusError):
        headers = error.response.headers
        if (error.status_code not in TRANSIENT_STATUS_CODES or error.code in TERMINAL_QUOTA_CODES
                or error.type in TERMINAL_QUOTA_CODES or headers.get("x-should-retry") == "false"):
            return None
        try:
            if (milliseconds := headers.get("retry-after-ms")) is not None:
                delay = float(milliseconds) / 1000
            elif (retry_after := headers.get("retry-after")) is not None:
                try:
                    delay = float(retry_after)
                except ValueError:
                    deadline = parsedate_to_datetime(retry_after)
                    delay = (deadline.astimezone(UTC) - datetime.now(UTC)).total_seconds()
            else:
                delay = None
        except (ValueError, TypeError, OverflowError):
            delay = None
        if delay is not None and isfinite(delay) and delay > 0:
            # Leave the batch resumable if the provider asks for a long cooldown.
            return delay if delay <= MAX_RETRY_AFTER_SECONDS else None
    elif not isinstance(error, (APIConnectionError, StreamInterrupted)):
        return None
    return min(2 ** retries, 30) + uniform(0, 0.5)


@contextmanager
def api_errors(config: ModelConfig) -> Iterator[None]:
    try:
        yield
    except APITimeoutError:
        raise RuntimeError("模型请求超时。") from None
    except APIStatusError as error:
        if error.status_code == 403 and error.type == "team_model_access_denied":
            raise RuntimeError(f"HTTP 403（{config.api_format}）。当前 API 密钥无权调用 {config.model}，请更换选案模型或更新密钥权限。") from None
        if error.status_code == 401:
            prefix = profile_prefix(config.profile)
            raise RuntimeError(
                f"HTTP 401（{config.api_format}，配置 {config.profile}，模型 {config.model}）。"
                f"服务拒绝鉴权。请确认 {prefix}API_KEY 有效，且属于 {prefix}BASE_URL 对应的服务资源。"
            ) from None
        raise RuntimeError(f"模型接口返回 HTTP {error.status_code}（{config.api_format}，{config.model}）。") from None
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

    def _request(
        self, request: Callable[[Callable[[], None]], T], *, emit: EventSink | None = None,
        check_cancel: Callable[[], None] | None = None,
    ) -> T:
        request_retries = stream_retries = 0
        with api_errors(self.config):
            while True:
                opened = False

                def mark_open():
                    nonlocal opened
                    opened = True
                    if check_cancel is not None:
                        check_cancel()

                if check_cancel is not None:
                    check_cancel()
                try:
                    result = request(mark_open)
                except (APIError, StreamInterrupted) as error:
                    if check_cancel is not None:
                        check_cancel()
                    retries, limit = ((stream_retries, self.config.stream_max_retries) if opened
                                      else (request_retries, self.config.request_max_retries))
                    delay = retry_delay(error, retries) if retries < limit else None
                    if delay is None:
                        if opened and isinstance(error, APITimeoutError):
                            seconds = self.config.stream_idle_timeout_seconds
                            raise RuntimeError(f"模型读取超时（连续 {seconds} 秒未收到数据）。") from None
                        raise
                    if opened:
                        stream_retries += 1
                    else:
                        request_retries += 1
                    if emit is not None:
                        if isinstance(error, APIStatusError):
                            reason = f"HTTP {error.status_code}"
                        elif isinstance(error, APITimeoutError):
                            reason = "模型响应超时"
                        else:
                            reason = "模型连接中断"
                        emit({"kind": "model_retry", "text": f"{reason}，{delay:.1f} 秒后重试（{retries + 1}/{limit}）。"})
                    if check_cancel is None:
                        sleep(delay)
                    else:
                        deadline = monotonic() + delay
                        while (remaining := deadline - monotonic()) > 0:
                            check_cancel()
                            sleep(min(remaining, 0.25))
                else:
                    if check_cancel is not None:
                        check_cancel()
                    return result

    def complete(self, messages: list[dict[str, str]]) -> str:
        messages = with_language_instruction(messages)

        def request(_):
            if self.config.api_format == "responses":
                response = self.client.responses.create(model=self.config.model, input=messages, store=False)
                if response.status in ("failed", "incomplete"):
                    raise RuntimeError(f"模型响应未完成（{response.status}）。")
                return require_text(response.output_text)
            completion = self.client.chat.completions.create(model=self.config.model, messages=messages)
            return require_text(completion.choices[0].message.content if completion.choices else None)

        return self._request(request)

    def stream(
        self, messages: list[dict[str, Any]], emit: EventSink, *, tools: Sequence[dict[str, Any]],
        tools_enabled: bool = True, check_cancel: Callable[[], None] | None = None, english_only: bool = True,
    ) -> ModelTurn:
        if english_only:
            messages = with_language_instruction(messages)
        read_stream = stream_responses if self.config.api_format == "responses" else stream_chat_completion

        def request(mark_open):
            metering = {"include_usage": True} if read_stream is stream_chat_completion and self.config.stream_usage else {}
            return read_stream(self.client, self.config.model, messages, emit, tools=tools,
                               tools_enabled=tools_enabled, on_open=mark_open, **metering)

        return self._request(request, emit=emit, check_cancel=check_cancel)

    def tool_output(self, call_id: str, result: str) -> dict[str, str]:
        if self.config.api_format == "responses":
            return {"type": "function_call_output", "call_id": call_id, "output": result}
        return {"role": "tool", "tool_call_id": call_id, "content": result}


@contextmanager
def open_model(profile: str = DEFAULT_PROFILE, *, model: str | None = None, meter_usage: bool = False) -> Iterator[ModelClient]:
    config = load_config(profile, model=model, meter_usage=meter_usage)
    timeout = Timeout(config.stream_idle_timeout_seconds, connect=15, write=60, pool=15)
    # Keep retry budgets here so each attempt can be observed and the SDK will not retry on top of them.
    with OpenAI(base_url=config.base_url, api_key=config.api_key, timeout=timeout, max_retries=0) as client:
        yield ModelClient(client, config)
