"""Append batch activity and replay it using durable byte offsets."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path


def log_event(folder: Path, kind: str, title: str, text: str = "", **detail) -> None:
    event = {"time": datetime.now(UTC).isoformat(), "kind": kind, "title": title, "text": text, **detail}
    with (folder / "events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")


def activity_after(folder: Path, offset: int, *, limit: int = 128) -> Iterator[tuple[int, bytes]]:
    """Yield complete JSONL records with their next byte offsets."""
    try:
        stream = (folder / "events.jsonl").open("rb")
    except FileNotFoundError:
        return
    with stream:
        stream.seek(offset)
        for _ in range(limit):
            line = stream.readline()
            if not line.endswith(b"\n"):
                return
            yield stream.tell(), line[:-1]
