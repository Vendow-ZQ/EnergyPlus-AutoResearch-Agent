"""Resolve local tool paths and coordinate writes to candidate models."""

import fcntl
import os
from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .energyplus.catalog import ModelError, valid_id


AGENT_ROOT = Path(__file__).resolve().parent
TEXT_SUFFIXES = {
    ".csv", ".end", ".eio", ".epjson", ".epw", ".err", ".idf", ".json", ".log", ".md", ".mdd",
    ".osm", ".osw", ".rb", ".rdd", ".txt", ".xml",
}
MODEL_SUFFIXES = {".epjson", ".idf", ".osm", ".osw"}
MAX_TEXT_BYTES = 32 * 1024 * 1024
MAX_TOOL_OUTPUT = 12_000


def workspace_path(value: str) -> Path:
    if "\x00" in value:
        raise ModelError("A tool path cannot contain a null character.")
    relative = Path(value)
    if (
        relative.is_absolute() or not relative.parts or relative.parts[0] not in {"models", "workbench"}
        or any(part.startswith(".") for part in relative.parts)
    ):
        raise ModelError("Use a visible relative path starting with models/ or workbench/.")
    path = AGENT_ROOT / relative
    try:
        resolved = path.resolve()
    except RuntimeError as error:
        raise ModelError("Cannot resolve this workspace path.") from error
    if resolved != path:
        raise ModelError("Symbolic links are outside the tool workspace.")
    return path


def text_path(value: str) -> Path:
    path = workspace_path(value)
    if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
        raise ModelError("Choose an existing supported text file in models/ or workbench/.")
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise ModelError("The file exceeds the text tool's 32 MiB limit.")
    return path


def display_path(path: Path) -> str:
    return path.relative_to(AGENT_ROOT).as_posix()


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def tree_digest(root: Path) -> str:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ModelError(f"Model inputs must be regular files and directories: {path.relative_to(root)}")
        if path.is_file() and path.name != ".DS_Store":
            files[path.relative_to(root).as_posix()] = fingerprint(path)
    return sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def candidate_path(candidate_id: str) -> Path:
    if not valid_id(candidate_id):
        raise ModelError("Use a candidate ID with letters, numbers, dots, underscores, or hyphens.")
    return workspace_path(f"workbench/{candidate_id}")


@contextmanager
def candidate_lock(candidate: Path, *, blocking: bool = True):
    # The lock lives outside model input and output directories.
    descriptor = os.open(candidate / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield lock


def read_text(path: Path) -> str:
    with path.open("rb") as stream:
        contents = stream.read(MAX_TEXT_BYTES + 1)
    if len(contents) > MAX_TEXT_BYTES:
        raise ModelError("The file exceeds the text tool's 32 MiB limit.")
    try:
        return contents.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ModelError("This text tool requires a UTF-8 file.") from error


def atomic_text(path: Path, contents: str, *, overwrite: bool = True) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(contents.encode("utf-8"))
            stream.close()
            if overwrite:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def command_environment() -> dict[str, str]:
    keys = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
    return {key: os.environ[key] for key in keys if key in os.environ}
