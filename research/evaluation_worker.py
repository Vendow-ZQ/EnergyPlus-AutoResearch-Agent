"""Entry point for a detached retrofit comparison job."""

import json
from pathlib import Path
from sys import argv

from .. import workspace
from ..energyplus.catalog import read_json
from ..energyplus.run_state import experiment_folder
from ..experiment_hooks import wake_experiment_listeners
from .evaluation_jobs import finish_queued_evaluation


def main() -> None:
    root, candidate_id, run_id, _executable, *sessions = argv[1:]
    workspace.AGENT_ROOT = Path(root).resolve()
    folder = experiment_folder(candidate_id, run_id)
    try:
        finish_queued_evaluation(folder, read_json(folder / "experiment.json"))
    except Exception:
        state = folder / "result.json"
        result = read_json(state)
        result.update(status="interrupted", error="The evaluation worker stopped unexpectedly. Check worker.log.")
        workspace.atomic_text(state, json.dumps(result, ensure_ascii=False))
        raise
    finally:
        wake_experiment_listeners(Path(sessions[0]) if sessions else workspace.AGENT_ROOT / ".sessions")


if __name__ == "__main__":
    main()
