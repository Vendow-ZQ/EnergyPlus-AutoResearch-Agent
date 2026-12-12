"""Wake local TUI processes after an experiment result has been saved."""

import errno
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


@contextmanager
def experiment_listener(root: Path) -> Iterator[int]:
    directory = root / "experiment_hooks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{uuid4().hex}.fifo"
    staging = path.with_name(f".{path.name}")
    os.mkfifo(staging, 0o600)
    try:
        # Keep a write end open so the reader does not see EOF between notifications.
        descriptor = os.open(staging, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            staging.rename(path)
            yield descriptor
        finally:
            os.close(descriptor)
            path.unlink(missing_ok=True)
    finally:
        staging.unlink(missing_ok=True)


def wake_experiment_listeners(root: Path) -> None:
    """Send a wakeup to each live TUI. Experiment results remain on disk."""
    try:
        for path in (root / "experiment_hooks").glob("*.fifo"):
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                try:
                    if stat.S_ISFIFO(os.fstat(descriptor).st_mode):
                        os.write(descriptor, b"\0")
                finally:
                    os.close(descriptor)
            except OSError as error:
                if error.errno in {errno.ENXIO, errno.EPIPE}:
                    path.unlink(missing_ok=True)
                # A full pipe already contains a wakeup. A disappeared TUI can recover on startup.
    except OSError:
        pass
