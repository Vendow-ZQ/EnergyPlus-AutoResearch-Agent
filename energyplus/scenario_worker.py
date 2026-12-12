"""Run a durable scenario job in its own process."""

import json
from pathlib import Path
from sys import argv

from .. import workspace
from ..experiment_hooks import wake_experiment_listeners
from .catalog import read_json
from .run_state import experiment_folder
from .scenario_runs import ACTIVE, run_worker


def main() -> None:
    root, candidate_id, run_id, executable, *sessions = argv[1:]
    workspace.AGENT_ROOT = Path(root).resolve()
    folder = experiment_folder(candidate_id, run_id)
    try:
        spec = read_json(folder / "experiment.json")
        if spec["kind"] == "retrofit_evaluation":
            # Existing worker invocations used this entry point for evaluation jobs.
            from ..research.evaluation_jobs import finish_queued_evaluation

            finish_queued_evaluation(folder, spec)
        else:
            run_worker(folder, Path(executable))
    except Exception:
        state = folder / "result.json"
        result = read_json(state)
        if result["status"] in ACTIVE:
            result.update(status="interrupted", error="The scenario worker stopped unexpectedly. Check worker.log.")
            workspace.atomic_text(state, json.dumps(result, ensure_ascii=False))
        raise
    finally:
        wake_experiment_listeners(Path(sessions[0]) if sessions else workspace.AGENT_ROOT / ".sessions")


if __name__ == "__main__":
    main()
