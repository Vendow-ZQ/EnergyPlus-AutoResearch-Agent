"""Create independent copies of registered model revisions for the TUI."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from ..workspace import atomic_text, candidate_path, display_path, workspace_path
from .catalog import ModelError, ModelRevision, get_model, local_path, read_json


def open_candidate(candidate_id: str) -> tuple[ModelRevision, dict]:
    folder = candidate_path(candidate_id)
    record = read_json(workspace_path(display_path(folder / "candidate.json")))
    root = workspace_path(display_path(folder / "model"))
    entry = local_path(root, record.get("entry"))
    if not entry.is_file():
        raise ModelError("The candidate model entry is missing.")
    return ModelRevision(root, entry, {}), record


def copy_model_tree(source: Path, destination: Path) -> None:
    for path in source.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ModelError(f"Model copies require regular files and directories: {path.relative_to(source)}")
    shutil.copytree(source, destination, symlinks=True, ignore=shutil.ignore_patterns(".DS_Store"))


def create_model_candidate(values: dict, *, baseline: ModelRevision | None = None) -> dict:
    model = baseline if baseline is not None else get_model(values["model_id"], values.get("revision"))
    candidate_id = values["candidate_id"]
    candidate = candidate_path(candidate_id)
    destination = candidate / "model"
    entry = model.entry.relative_to(model.folder)
    candidate.parent.mkdir(parents=True, exist_ok=True)
    if candidate.exists():
        raise FileExistsError(f"Candidate {candidate_id} already exists.")
    with TemporaryDirectory(prefix=".candidate-", dir=candidate.parent) as staging:
        pending = Path(staging)
        copy_model_tree(model.folder, pending / "model")
        record = {"candidate_id": candidate_id, "baseline": model.describe(), "entry": entry.as_posix()}
        if entry.suffix.lower() == ".osw":
            record["original_workflow"] = read_json(pending / "model" / entry)
        atomic_text(pending / "candidate.json", json.dumps(record, ensure_ascii=False, indent=2))
        pending.rename(candidate)
    return {"status": "created", "candidate_id": candidate_id, "baseline": record["baseline"],
            "model_directory": display_path(destination), "entry": display_path(destination / entry)}
