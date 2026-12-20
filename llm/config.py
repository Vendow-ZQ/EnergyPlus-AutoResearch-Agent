"""Read local API profiles and their model choices."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypedDict

from dotenv import dotenv_values


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
DEFAULT_PROFILE = "default"
CONFIG_KEYS = ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
ApiFormat = Literal["chat_completions", "responses"]


class ModelOptions(TypedDict):
    profile: str
    model: str | None


@dataclass(frozen=True)
class ChatModelChoice:
    profile: str
    model: str


@dataclass(frozen=True)
class ModelConfig:
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    model: str
    api_format: ApiFormat
    profile: str = DEFAULT_PROFILE
    stream_idle_timeout_seconds: int = 300
    request_max_retries: int = 2
    stream_max_retries: int = 3
    stream_usage: bool = False


def normalize_profile(profile: str) -> str:
    name = profile.lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError("API 配置名须以英文字母开头，只能包含英文字母、数字和下划线。")
    return name


def profile_prefix(profile: str) -> str:
    name = normalize_profile(profile)
    return "LLM_" if name == DEFAULT_PROFILE else f"LLM_{name.upper()}_"


def list_chat_models() -> list[ChatModelChoice]:
    """List choices from local API configuration without contacting providers."""
    values = {**dotenv_values(ENV_FILE, interpolate=False), **os.environ}
    other_profiles = {
        match.group(1).lower()
        for name in values
        if (match := re.fullmatch(r"LLM_([A-Z][A-Z0-9_]*)_MODELS?", name))
    }
    choices = []
    for profile in (DEFAULT_PROFILE, *sorted(other_profiles - {DEFAULT_PROFILE})):
        prefix = profile_prefix(profile)
        if not all((values.get(prefix + key) or "").strip() for key in ("BASE_URL", "API_KEY")):
            continue
        default_model = values.get(prefix + "MODEL") or ""
        extra_models = (values.get(prefix + "MODELS") or "").split(",")
        for model in dict.fromkeys(name.strip() for name in (default_model, *extra_models)):
            if model:
                choices.append(ChatModelChoice(profile, model))
    return choices


def load_config(profile: str = DEFAULT_PROFILE, *, model: str | None = None, meter_usage: bool = False) -> ModelConfig:
    """Read the selected credentials, giving explicit options and environment variables priority."""
    profile = normalize_profile(profile)
    prefix = profile_prefix(profile)
    env_names = {name: prefix + name.removeprefix("LLM_") for name in CONFIG_KEYS}
    values = dotenv_values(ENV_FILE, interpolate=False)
    config = {name: os.environ.get(env_name, values.get(env_name) or "") for name, env_name in env_names.items()}
    if model is not None:
        config["LLM_MODEL"] = model.strip()
    missing = [env_names[name] for name, value in config.items() if not value.strip()]
    if missing:
        raise ValueError(f"请在 {ENV_FILE} 填写 {', '.join(missing)}。")
    format_key = prefix + "API_FORMAT"
    api_format = os.environ.get(format_key, values.get(format_key) or "chat_completions").strip()
    if api_format not in ("chat_completions", "responses"):
        raise ValueError(f"{format_key} 需要为 chat_completions 或 responses。")
    base_url = config["LLM_BASE_URL"].strip().rstrip("/")
    if not base_url.startswith(("https://", "http://")):
        raise ValueError(f"配置 {profile!r} 的 API 地址需要以 https:// 或 http:// 开头。")

    def integer_setting(suffix: str, default: int, minimum: int, maximum: int) -> int:
        key = prefix + suffix
        try:
            value = int(os.environ.get(key, values.get(key) or str(default)))
            if minimum <= value <= maximum:
                return value
        except ValueError:
            pass
        raise ValueError(f"{key} 须为 {minimum} 至 {maximum} 的整数。")

    return ModelConfig(
        base_url, config["LLM_API_KEY"], config["LLM_MODEL"], api_format, profile=profile,
        stream_idle_timeout_seconds=integer_setting("STREAM_IDLE_TIMEOUT_SECONDS", 300, 1, 1800),
        request_max_retries=integer_setting("REQUEST_MAX_RETRIES", 2, 0, 10),
        stream_usage=bool(integer_setting("STREAM_USAGE", int(meter_usage), 0, 1)),
        stream_max_retries=integer_setting("STREAM_MAX_RETRIES", 3, 0, 10),
    )
