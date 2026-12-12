"""Internal entry point for a detached OpenStudio run worker."""

from pathlib import Path
from sys import argv

from .. import workspace
from .catalog import read_json
from .simulation import finish_run


def main() -> None:
    root, candidate_id, run_id, executable, timeout = argv[1:]
    workspace.AGENT_ROOT = Path(root).resolve()
    candidate = workspace.candidate_path(candidate_id)
    run_dir = workspace.workspace_path(f"workbench/{candidate_id}/runs/{run_id}")
    finish_run(run_dir, read_json(candidate / "candidate.json"), read_json(run_dir / "result.json"),
               int(timeout), Path(executable))


if __name__ == "__main__":
    main()
