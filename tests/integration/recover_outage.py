"""Fault-inject after successful background submit, then reattach in a new driver."""
import argparse
import subprocess
import sys
from unittest.mock import patch

from ...research import outage_study as study
from ...research.batch_audit import audit_batch


def crash(study_id):
    submit = study.run_scenario

    def lose_reply(*args, **kwargs):
        result = submit(*args, **kwargs)
        print("Submitted", result["candidate_id"], result["run_id"], flush=True)
        raise SystemExit(73)

    with patch.object(study, "run_scenario", lose_reply):
        study.drive_batch(study_id)


def recover(study_id):
    folder = study.study_path(study_id)
    before = study.OutageDriver(folder)
    if before.state["status"] != "ready" or before.state["rounds"] or before.settings.max_rounds != 1 or before.planner["policy"] != "reference":
        raise ValueError("Use a fresh, prepared one-round reference batch.")
    child = subprocess.run([sys.executable, "-m", "agent.tests.integration.recover_outage", study_id, "--inject"])
    if child.returncode != 73:
        raise RuntimeError("Did not reach the injection point.")
    step = study.OutageDriver(folder).state["rounds"][0]
    expected = dict(candidate_id=step["candidate_id"], run_id=step["run_id"])
    if "run" in step or step["submit_calls"] != 1:
        raise RuntimeError("Unexpected checkpoint state.")
    job = study.load_simulation_result(expected).job_folder
    identity = (job / "experiment.json").stat()
    study.drive_batch(study_id)
    report = audit_batch(study_id)
    after = study.OutageDriver(folder).state["rounds"][0]
    final = (job / "experiment.json").stat()
    if (after["run"] != expected or after["submit_calls"] != 2 or report["completed"] != 1 or report["issues"]
            or (identity.st_ino, identity.st_mtime_ns) != (final.st_ino, final.st_mtime_ns)):
        raise RuntimeError("Unexpected resubmission or evidence mismatch.")
    print("Recovered", expected, "one experiment, verified results")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("--inject", action="store_true")
    args = parser.parse_args()
    (crash if args.inject else recover)(args.study_id)
