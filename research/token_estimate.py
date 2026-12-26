"""Local estimates for missing provider counters. Never use these for billing."""
import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from ..llm.client import with_language_instruction


@lru_cache(maxsize=1)
def encoder():
    # Only use a pre-cached vocabulary. Opening a usage report must work offline.
    cache = os.getenv("TIKTOKEN_CACHE_DIR", os.getenv("DATA_GYM_CACHE_DIR",
                                                       str(Path(tempfile.gettempdir()) / "data-gym-cache")))
    if cache and (Path(cache) / "fb374d419588a4632f3f557e76b4b70aebbca790").is_file():
        try:
            import tiktoken
            return tiktoken.get_encoding("o200k_base")
        except (ImportError, OSError, ValueError):
            pass
    return None


def estimate(instructions, content, output):
    codec = encoder()

    def count(text):
        return len(codec.encode_ordinary(text)) if codec else (len(text.encode()) + 2) // 3

    messages = with_language_instruction([dict(role="system", content=instructions),
                                          dict(role="user", content=content)])
    return dict(input=sum(count(m["content"]) for m in messages), output=count(output),
                method="o200k_base" if codec else "bytes/3")


@lru_cache(maxsize=512)
def historical_estimate(path, modified, output):
    request = json.loads(path.read_text(encoding="utf-8"))
    content = json.dumps(request["evidence"], ensure_ascii=False, separators=(",", ":"))
    return estimate(request["instructions"], content, output)
