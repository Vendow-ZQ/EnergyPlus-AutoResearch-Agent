"""Read legacy LangGraph chat checkpoints without changing the SQLite file."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from .transcript import Transcript


@contextmanager
def legacy_connection(database: Path) -> Iterator[sqlite3.Connection]:
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            yield connection
    except sqlite3.Error as error:
        raise OSError(f"无法读取旧会话数据库：{error}") from error


def legacy_session_ids(database: Path) -> list[str]:
    if not database.is_file():
        return []
    with legacy_connection(database) as connection:
        rows = connection.execute("SELECT DISTINCT thread_id FROM checkpoints WHERE checkpoint_ns = ''")
        return [row[0] for row in rows]


def read_legacy_transcript(database: Path, session_id: str) -> Transcript:
    if database.is_file():
        with legacy_connection(database) as connection:
            checkpoint = SqliteSaver(connection).get_tuple({"configurable": {"thread_id": session_id}})
        if checkpoint is not None:
            messages = checkpoint.checkpoint["channel_values"].get("messages", [])
            for _, channel, value in checkpoint.pending_writes:
                if channel == "messages":
                    messages = value
            return Transcript(session_id, messages, checkpoint.checkpoint["ts"])
    return Transcript(session_id, [], "")
