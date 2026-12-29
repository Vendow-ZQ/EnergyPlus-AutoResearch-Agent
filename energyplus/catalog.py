"""Discover local model revisions and resolve paths inside each revision."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MODEL_ROOT = Path(__file__).resolve().parents[1] / "models"
INPUT_SUFFIXES = {".osw", ".osm", ".idf", ".epjson"}
NATIVE_SUFFIXES = {".idf", ".epjson"}


class ModelError(ValueError):
    """A model or query could not be resolved or read."""


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"Cannot read JSON from {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ModelError(f"{path.name} must contain a JSON object.")
    return value


def local_path(root: Path, value: Any, *, base: Path | None = None) -> Path:
    if not isinstance(value, str) or not value.strip() or Path(value).is_absolute():
        raise ModelError("Model file references must be relative paths within the revision.")
    try:
        path = ((base or root) / value).resolve()
    except (RuntimeError, ValueError) as exc:
        raise ModelError(f"Cannot resolve model file reference: {value}") from exc
    if not path.is_relative_to(root):
        raise ModelError(f"Model file reference leaves the revision: {value}")
    return path


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value))


@dataclass(frozen=True)
class ModelRevision:
    folder: Path
    entry: Path
    manifest: dict[str, Any]

    def describe(self) -> dict[str, Any]:
        return {
            "model_id": self.folder.parent.name,
            "revision": self.folder.name,
            "title": self.manifest.get("title") or self.folder.parent.name,
            "format": self.entry.suffix.lower()[1:],
            "entry": self.entry.relative_to(self.folder).as_posix(),
            "solver_input_registered": "solver_input" in self.manifest or self.entry.suffix.lower() in NATIVE_SUFFIXES,
        }


def read_revision(folder: Path) -> ModelRevision:
    manifest_path = local_path(folder, "manifest.json")
    if manifest_path.is_file():
        manifest = read_json(manifest_path)
        entry = local_path(folder, manifest.get("entry"))
    else:
        manifest = {}
        entries = [path for path in folder.iterdir() if path.is_file() and path.suffix.lower() in INPUT_SUFFIXES]
        if len(entries) != 1:
            raise ModelError("Add one model entry file or specify entry in manifest.json.")
        entry = local_path(folder, entries[0].name)
    if entry.suffix.lower() not in INPUT_SUFFIXES or not entry.is_file():
        raise ModelError("The model entry must be an existing OSW, OSM, IDF or epJSON file.")
    return ModelRevision(folder, entry, manifest)


def revision_folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        folder
        for model in root.iterdir() if valid_id(model.name) and model.is_dir() and not model.is_symlink()
        for folder in model.iterdir() if valid_id(folder.name) and folder.is_dir() and not folder.is_symlink()
    )


def list_models() -> dict[str, Any]:
    models, issues = [], []
    superseded = set()
    for folder in revision_folders(MODEL_ROOT.resolve()):
        try:
            revision = read_revision(folder)
            row = revision.describe()
            if revision.manifest.get("preferred_experiment_baseline") is True:
                row["preferred_experiment_baseline"] = True
                previous = revision.manifest.get("supersedes")
                if valid_id(previous) and previous != folder.name:
                    superseded.add((folder.parent.name, previous))
            models.append(row)
        except (ModelError, OSError) as exc:
            issues.append({"model_id": folder.parent.name, "revision": folder.name, "error": str(exc)})
    # Preserve frozen manifests and candidate identities when a successor is installed.
    for row in models:
        if (row["model_id"], row["revision"]) in superseded:
            row.pop("preferred_experiment_baseline", None)
    return {"model_root": str(MODEL_ROOT), "models": models, "issues": issues}


def get_model(model_id: Any, revision: Any = None) -> ModelRevision:
    if not valid_id(model_id) or (revision is not None and not valid_id(revision)):
        raise ModelError("Provide a model_id and optional revision from list_models.")
    folders = [folder for folder in revision_folders(MODEL_ROOT.resolve()) if folder.parent.name == model_id]
    if revision is None and len(folders) > 1:
        raise ModelError(f"Select a revision for {model_id}: {', '.join(folder.name for folder in folders)}.")
    for folder in folders:
        if revision is None or folder.name == revision:
            return read_revision(folder)
    raise ModelError("Model revision not found. Use list_models to see available models.")


def retrofit_profile(model: ModelRevision) -> str:
    """Calibrated packages share a geometry family. Keep their actual revision for provenance."""
    manifest = model.manifest
    if (model.folder.parent.name == "taoyuan_11a_b_l0"
            and manifest.get("previous_geometry") == "taoyuan_20261227_014000"
            and manifest.get("uniform_envelope") is True and manifest.get("calibration")
            and manifest.get("solver_input") and manifest.get("source_idf_sha256")):
        from ..workspace import fingerprint
        if fingerprint(local_path(model.folder, manifest["solver_input"])) != manifest["source_idf_sha256"]:
            raise ModelError("Calibrated balcony model does not match the registered solver input.")
        if model.folder.name in {"taoyuan_20261227_r6", "taoyuan_20261227_r7"}:
            return model.folder.name
        return "taoyuan_20261227_r5"
    return model.folder.name
