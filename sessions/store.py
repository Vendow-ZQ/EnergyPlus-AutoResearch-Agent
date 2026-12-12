"""Manage local session history across API profiles."""

import fcntl
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path

from ..events import AgentEvent
from ..llm.config import DEFAULT_PROFILE, normalize_profile
from .legacy import delete_legacy_session, legacy_session_ids, read_legacy_transcript
from .transcript import Transcript, append_turn, notification_line, read_transcript, turn_line, write_transcript


SESSION_ROOT = Path(__file__).resolve().parents[1] / ".sessions"
LEGACY_DATABASE_NAME = "chat.sqlite3"


@dataclass(frozen=True)
class SessionSummary:
    session_id: str
    profile: str
    title: str
    updated_at: str


def profile_directory(root: Path, profile: str) -> Path:
    profile = normalize_profile(profile)
    if profile == DEFAULT_PROFILE:
        return root
    return root / "profiles" / profile


def profile_directories(root: Path) -> Iterator[tuple[str, Path]]:
    yield DEFAULT_PROFILE, root
    for folder in (root / "profiles").glob("*"):
        if not folder.is_dir() or folder.name == DEFAULT_PROFILE:
            continue
        try:
            profile = normalize_profile(folder.name)
        except ValueError:
            continue
        if profile == folder.name:
            yield profile, folder


def session_key(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


def transcript_path(directory: Path, session_id: str) -> Path:
    return directory / "chat" / f"{session_key(session_id)}.jsonl"


def experiment_watch_path(directory: Path, session_id: str) -> Path:
    return directory / "experiment_watches" / f"{session_key(session_id)}.json"


@contextmanager
def session_lock(directory: Path, session_id: str, *, blocking: bool = True) -> Iterator[None]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = directory / f"chat.{session_key(session_id)}.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read_session(directory: Path, session_id: str) -> Transcript:
    path = transcript_path(directory, session_id)
    if path.is_file():
        return read_transcript(path)
    return read_legacy_transcript(directory / LEGACY_DATABASE_NAME, session_id)


def load_session(
    session_id: str, root: Path = SESSION_ROOT, *, profile: str = DEFAULT_PROFILE,
) -> Transcript:
    return read_session(profile_directory(root, profile), session_id)


def load_history(
    session_id: str, root: Path = SESSION_ROOT, *, profile: str = DEFAULT_PROFILE,
) -> list[dict[str, str]]:
    """Read a session's completed messages."""
    return load_session(session_id, root, profile=profile).messages


def list_sessions(root: Path = SESSION_ROOT) -> list[SessionSummary]:
    """Find completed chats across profiles, newest first."""
    sessions = []
    for profile, directory in profile_directories(root):
        files = set((directory / "chat").glob("*.jsonl"))
        database = directory / LEGACY_DATABASE_NAME
        transcripts = chain(
            (read_transcript(file) for file in files),
            (
                read_legacy_transcript(database, session_id)
                for session_id in legacy_session_ids(database)
                if transcript_path(directory, session_id) not in files
            ),
        )
        for transcript in transcripts:
            if not transcript.messages:
                continue
            title = " ".join(transcript.messages[0]["content"].split())
            if len(title) > 64:
                title = title[:63] + "…"
            sessions.append(SessionSummary(transcript.session_id, profile, title, transcript.updated_at))
    return sorted(sessions, key=lambda session: (session.updated_at, session.profile, session.session_id), reverse=True)


def delete_session(session_id: str, root: Path = SESSION_ROOT, *, profile: str = DEFAULT_PROFILE) -> None:
    directory = profile_directory(root, profile)
    with session_lock(directory, session_id):
        delete_legacy_session(directory / LEGACY_DATABASE_NAME, session_id)
        transcript_path(directory, session_id).unlink(missing_ok=True)
        experiment_watch_path(directory, session_id).unlink(missing_ok=True)


def migrate_legacy_history(root: Path = SESSION_ROOT) -> int:
    """Copy completed SQLite chats to JSONL while keeping the SQLite backup."""
    migrated = 0
    for _, directory in profile_directories(root):
        legacy_database = directory / LEGACY_DATABASE_NAME
        for session_id in legacy_session_ids(legacy_database):
            with session_lock(directory, session_id):
                path = transcript_path(directory, session_id)
                if path.is_file():
                    continue
                transcript = read_legacy_transcript(legacy_database, session_id)
                if transcript.messages:
                    write_transcript(path, transcript)
                    migrated += 1
    return migrated


def save_turn(
    directory: Path, transcript: Transcript, messages: list[dict[str, str]], activity: list[AgentEvent],
) -> None:
    """Save one completed turn while the caller holds the session lock."""
    path = transcript_path(directory, transcript.session_id)
    turn = turn_line(messages, datetime.now(UTC).isoformat(), activity)
    if transcript.valid_bytes:
        append_turn(path, transcript.valid_bytes, turn)
    else:
        write_transcript(path, transcript, new_turn=turn)


def save_notifications(directory: Path, transcript: Transcript, messages: dict[str, str]) -> bool:
    """Append each new notification at most once under the session lock."""
    timestamp = datetime.now(UTC).isoformat()
    records = b"".join(notification_line(key, content, timestamp) for key, content in messages.items()
                       if key not in transcript.notifications)
    if not records:
        return False
    path = transcript_path(directory, transcript.session_id)
    if transcript.valid_bytes:
        append_turn(path, transcript.valid_bytes, records)
    else:
        write_transcript(path, transcript, new_turn=records)
    return True
