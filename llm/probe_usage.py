"""Send one minimal streaming request through the experiment parser, without retries or study writes."""
import argparse
import json

from openai import APIError, OpenAI

from .config import load_config
from .stream import stream_chat_completion, stream_responses


def probe(profile, model):
    config = load_config(profile, model=model, meter_usage=True)
    report = {"profile": profile, "model": config.model, "format": config.api_format}
    chat = config.api_format == "chat_completions"
    read = stream_chat_completion if chat else stream_responses
    options = {"include_usage": config.stream_usage} if chat else {}
    try:
        with OpenAI(base_url=config.base_url, api_key=config.api_key, timeout=45, max_retries=0) as client:
            turn = read(client, config.model, [{"role": "user", "content": "Reply with OK only."}],
                        lambda _: None, tools=(), tools_enabled=True, on_open=lambda: None, **options)
    except (APIError, RuntimeError) as error:
        return dict(report, error=type(error).__name__, status=getattr(error, "status_code", None))
    counts = turn.usage or {}
    total = None
    if all(type(counts.get(k)) is int for k in ("input", "output")):
        total = counts["input"] + counts["output"]
    return dict(report, answered=bool(turn.text.strip()), usage=turn.usage, total=total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--model")
    args = parser.parse_args()
    print(json.dumps(probe(args.profile, args.model)))
