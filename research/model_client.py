"""Connect the experiment agent to its OpenAI-compatible chat endpoint."""

import argparse
import os
import re
import sys
from pathlib import Path

from dotenv import dotenv_values
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError
from pydantic import SecretStr


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
DEFAULT_PROFILE = "default"
CONFIG_KEYS = ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")


def normalize_profile(profile: str) -> str:
    name = profile.lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError("API 配置名须以英文字母开头，只能包含英文字母、数字和下划线。")
    return name


def add_model_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", default=DEFAULT_PROFILE, type=normalize_profile, help="API 配置名，例如 secondary")
    parser.add_argument("--model", help="覆盖所选配置的默认模型")


def load_config(profile: str = DEFAULT_PROFILE, *, model: str | None = None) -> dict[str, str]:
    """Read the selected credentials, giving explicit options and environment variables priority."""
    profile = normalize_profile(profile)
    prefix = "LLM_" if profile == DEFAULT_PROFILE else f"LLM_{profile.upper()}_"
    env_names = {name: prefix + name.removeprefix("LLM_") for name in CONFIG_KEYS}
    values = dotenv_values(ENV_FILE, interpolate=False)
    config = {name: os.environ.get(env_name, values.get(env_name) or "") for name, env_name in env_names.items()}
    if model is not None:
        config["LLM_MODEL"] = model.strip()
    missing = [env_names[name] for name, value in config.items() if not value.strip()]
    if missing:
        raise ValueError(f"请在 {ENV_FILE} 填写 {', '.join(missing)}。")
    return config


def create_chat_model(profile: str = DEFAULT_PROFILE, *, model: str | None = None) -> ChatOpenAI:
    """Create the LangChain model for use in a LangGraph node or the CLI."""
    config = load_config(profile, model=model)
    base_url = config["LLM_BASE_URL"].strip().rstrip("/")
    if not base_url.startswith(("https://", "http://")):
        raise ValueError(f"配置 {profile!r} 的 API 地址需要以 https:// 或 http:// 开头。")
    return ChatOpenAI(
        model=config["LLM_MODEL"],
        base_url=base_url,
        api_key=SecretStr(config["LLM_API_KEY"]),
        timeout=60.0,
        max_retries=0,
        use_responses_api=False,
    )


def chat(
    messages: list[dict[str, str]], *, profile: str = DEFAULT_PROFILE, model: str | None = None
) -> str:
    """Send a conversation and return the model's text reply."""
    client = create_chat_model(profile, model=model)
    try:
        reply = client.invoke(messages).text
    except APITimeoutError:
        raise RuntimeError("模型请求超时。") from None
    except APIStatusError as error:
        raise RuntimeError(f"模型接口返回 HTTP {error.status_code}。") from None
    except APIConnectionError:
        raise RuntimeError("模型接口连接失败，请检查 API 地址和网络。") from None
    except (APIError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise RuntimeError("模型接口没有返回有效的 Chat Completions 响应。") from None
    if not reply.strip():
        raise RuntimeError("模型没有返回文本。")
    return str(reply)


def main() -> int:
    parser = argparse.ArgumentParser(description="向模型发送一条消息并打印回复。")
    add_model_options(parser)
    parser.add_argument("prompt", help="发送给模型的消息")
    args = parser.parse_args()
    try:
        print(chat([{"role": "user", "content": args.prompt}], profile=args.profile, model=args.model))
    except (ValueError, RuntimeError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
