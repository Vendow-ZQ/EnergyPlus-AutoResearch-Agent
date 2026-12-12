"""Persist one local study and serialize its drivers."""

import json
from pathlib import Path

from .. import workspace
from ..energyplus.catalog import ModelError, valid_id
from ..workspace import tree_digest


def study_path(study_id: str) -> Path:
    if not valid_id(study_id):
        raise ModelError("Use a study ID with letters, numbers, dots, underscores or hyphens.")
    folder = workspace.AGENT_ROOT / ".studies" / study_id
    if folder.resolve() != folder:
        raise ModelError("The study directory must not use symbolic links.")
    return folder


def require_visible_study(folder: Path) -> None:
    if not (folder / "state.json").is_file():
        raise FileNotFoundError("找不到该批次。")
    if (folder / ".deleted").is_file():
        raise FileNotFoundError("该批次已从实验列表移除。")


def save_json(path: Path, value: dict) -> None:
    workspace.atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
