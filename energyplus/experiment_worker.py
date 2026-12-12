"""Internal entry point for a detached baseline/candidate worker."""

import json
from pathlib import Path
from sys import argv

from .. import workspace
from ..experiment_hooks import wake_experiment_listeners
from .catalog import read_json
from .experiment import run_experiment_worker


def main() -> None:
    root, candidate_id, experiment_id, executable, *session_roots = argv[1:]
    workspace.AGENT_ROOT = Path(root).resolve()
    session_root = Path(session_roots[0]) if session_roots else workspace.AGENT_ROOT / ".sessions"
    folder = workspace.workspace_path(f"workbench/{candidate_id}/experiments/{experiment_id}")
    try:
        run_experiment_worker(folder, Path(executable))
    except Exception:
        # Persist interrupted status before waking the TUI while we still own the worker lock.
        state = folder / "result.json"
        result = read_json(state)
        if result["status"] in {"preparing", "queued", "running"}:
            result.update(status="interrupted", error="The EnergyPlus experiment worker stopped unexpectedly.")
            workspace.atomic_text(state, json.dumps(result, ensure_ascii=False, indent=2))
        raise
    finally:
        wake_experiment_listeners(session_root)


if __name__ == "__main__":
    main()
