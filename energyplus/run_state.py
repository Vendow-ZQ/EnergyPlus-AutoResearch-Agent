"""Locate simulation jobs and read their durable lifecycle status."""

import fcntl
from collections.abc import Callable
from pathlib import Path
from time import sleep

from ..workspace import candidate_lock, candidate_path, workspace_path
from .catalog import ModelError, read_json, valid_id


def openstudio_run_folder(candidate_id: str, run_id: str) -> Path:
    if not valid_id(candidate_id) or not valid_id(run_id):
        raise ModelError("Use valid candidate and OpenStudio run IDs.")
    return workspace_path(f"workbench/{candidate_id}/runs/{run_id}")


def wait_for_job(folder: Path, *, on_status: Callable[[dict], None] | None = None) -> None:
    """Wait for the producer's lock to be released, including on exit or cancellation."""
    try:
        lock = (folder / ".worker.lock").open("rb")
    except FileNotFoundError:
        if on_status is not None:
            on_status(read_run_status(folder))
        return
    with lock:
        if on_status is None:
            fcntl.flock(lock, fcntl.LOCK_SH)
            return
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                on_status(read_run_status(folder))
                sleep(0.4)
            else:
                on_status(read_run_status(folder))
                return


def experiment_folder(candidate_id: str, experiment_id: str) -> Path:
    if not valid_id(candidate_id) or not valid_id(experiment_id):
        raise ModelError("Use candidate and experiment IDs with letters, numbers, dots, underscores, or hyphens.")
    return workspace_path(f"workbench/{candidate_id}/experiments/{experiment_id}")


def experiment_status(candidate_id: str, experiment_id: str) -> dict:
    folder = experiment_folder(candidate_id, experiment_id)
    result = read_run_status(folder)
    if result["status"] != "preparing":
        return result
    try:
        with candidate_lock(candidate_path(candidate_id), blocking=False):
            result = read_run_status(folder)
            if result["status"] == "preparing":
                return {**result, "status": "interrupted", "error": "Experiment preparation ended before the worker started."}
    except BlockingIOError:
        pass
    return result


def read_run_status(run_dir: Path) -> dict:
    state = run_dir / "result.json"
    result = read_json(state)
    if not result.get("background") or result["status"] not in {"queued", "running"}:
        return result
    with (run_dir / ".worker.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return result
        result = read_json(state)
        if result["status"] in {"queued", "running"}:
            return {**result, "status": "interrupted", "error": "The OpenStudio worker exited without a final status."}
    return result
