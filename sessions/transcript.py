"""Read and append chat turns and experiment notifications in per-session JSONL."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..events import AgentEvent


@dataclass
class Transcript:
    session_id: str
    messages: list[dict[str, str]]
    updated_at: str
    valid_bytes: int = 0
    activity: dict[int, list[AgentEvent]] = field(default_factory=dict)
    notifications: dict[str, int] = field(default_factory=dict)


def read_transcript(path: Path) -> Transcript:
    try:
        with path.open("rb") as file:
            header_line = file.readline()
            if not header_line.endswith(b"\n"):
                raise ValueError("Incomplete session header.")
            header = json.loads(header_line)
            if header["type"] != "session" or header["version"] != 1 or not isinstance(header["session_id"], str):
                raise ValueError("Unsupported session header.")
            transcript = Transcript(header["session_id"], [], "", len(header_line))

            for line in file:
                # An interrupted append can leave half a record at EOF.
                if not line.endswith(b"\n"):
                    break
                record = json.loads(line)
                timestamp = record["timestamp"]
                if timestamp is not None and not isinstance(timestamp, str):
                    raise ValueError("Invalid chat timestamp.")
                if record["type"] == "notification":
                    notification_id, content = record["id"], record["content"]
                    if not isinstance(notification_id, str) or not isinstance(content, str):
                        raise ValueError("Invalid chat notification.")
                    if notification_id not in transcript.notifications:
                        transcript.notifications[notification_id] = len(transcript.messages)
                        transcript.messages.append({"role": "assistant", "content": content})
                    transcript.updated_at = timestamp or transcript.updated_at
                    transcript.valid_bytes += len(line)
                    continue
                messages = record["messages"]
                if (
                    record["type"] != "turn"
                    or [message["role"] for message in messages] != ["user", "assistant"]
                    or any(not isinstance(message["content"], str) for message in messages)
                ):
                    raise ValueError("Invalid chat turn.")
                activity = record.get("activity", [])
                if not isinstance(activity, list) or any(
                    event["kind"] not in ("reasoning", "summary", "plan", "execute", "observe", "model_retry")
                    or not isinstance(event["text"], str)
                    for event in activity
                ):
                    raise ValueError("Invalid agent activity.")
                if activity:
                    transcript.activity[len(transcript.messages) + 1] = activity
                transcript.messages.extend(messages)
                transcript.updated_at = timestamp or transcript.updated_at
                transcript.valid_bytes += len(line)
        return transcript
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(f"无法读取会话记录 {path.name}：{error}") from None


def json_line(record: dict) -> bytes:
    return (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")


def turn_line(
    messages: list[dict[str, str]], timestamp: str | None, activity: list[AgentEvent] | None = None,
) -> bytes:
    record = {"type": "turn", "timestamp": timestamp, "messages": messages}
    if activity:
        record["activity"] = activity
    return json_line(record)


def notification_line(notification_id: str, content: str, timestamp: str | None) -> bytes:
    return json_line({"type": "notification", "id": notification_id, "content": content, "timestamp": timestamp})


def write_transcript(path: Path, transcript: Transcript, *, new_turn: bytes = b"") -> None:
    """Publish a new transcript atomically, optionally importing older turns."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(json_line({"type": "session", "version": 1, "session_id": transcript.session_id}))
            notifications = {index: key for key, index in transcript.notifications.items()}
            index = 0
            while index < len(transcript.messages):
                if index in notifications:
                    timestamp = transcript.updated_at if index + 1 == len(transcript.messages) else None
                    file.write(notification_line(notifications[index], transcript.messages[index]["content"], timestamp))
                    index += 1
                else:
                    turn = transcript.messages[index : index + 2]
                    timestamp = transcript.updated_at if index + 2 == len(transcript.messages) else None
                    file.write(turn_line(turn, timestamp, transcript.activity.get(index + 1)))
                    index += 2
            file.write(new_turn)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def append_turn(path: Path, valid_bytes: int, turn: bytes) -> None:
    """Append under the session lock, removing any incomplete trailing record."""
    with path.open("r+b") as file:
        file.seek(valid_bytes)
        file.truncate()
        file.write(turn)
        file.flush()
        os.fsync(file.fileno())
