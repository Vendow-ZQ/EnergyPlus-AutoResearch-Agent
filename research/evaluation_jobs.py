"""Schedule and settle background comparisons independently of the tool interface."""

import json
from hashlib import sha256
from pathlib import Path

from ..energyplus.catalog import ModelError, read_json
from ..energyplus.openstudio import resolve_openstudio
from ..energyplus.run_results import load_simulation_result
from ..energyplus.run_state import experiment_folder, experiment_status, wait_for_job
from ..energyplus.simulation import launch_worker, wait_for_worker
from ..events import EXPERIMENT_SUBMITTED
from ..experiment_hooks import wake_experiment_listeners
from ..metrics.experiment_results import compute_experiment_metrics, measurement_setup, metric_profile
from ..metrics.retrofit_evaluation import comparison_runs, evaluate_retrofit
from ..workspace import atomic_text, candidate_lock, candidate_path, display_path


def queue_evaluation(values: dict, options: dict) -> dict:
    pair = {key: {**values[key], "metrics_id": values[key].get("metrics_id", "metrics")}
            for key in ("baseline", "candidate")}
    baseline, candidate = comparison_runs(pair)
    if baseline.comparison_settings != candidate.comparison_settings:
        raise ModelError("The submitted runs have different scenario or simulation settings.")
    for run in (baseline, candidate):
        measurement_setup(run, metric_profile(run, options), options)
    scenario = candidate.scenario
    spec = {"kind": "retrofit_evaluation", **pair, **options}
    job = "review-" + sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]
    candidate_id = pair["candidate"]["candidate_id"]
    folder = experiment_folder(candidate_id, job)
    on_submitted = EXPERIMENT_SUBMITTED.get()
    with candidate_lock(candidate_path(candidate_id)):
        if (folder / "result.json").is_file():
            if on_submitted:
                on_submitted(candidate_id, job)
            return experiment_status(candidate_id, job)
        executable = resolve_openstudio()
        folder.mkdir(parents=True, exist_ok=False)
        path = folder / "result.json"
        result = {"status": "preparing", "scenario": scenario, "case": "candidate", "candidate_id": candidate_id,
                  "experiment_id": job, "run_id": job, "result": display_path(path)}
        atomic_text(folder / "experiment.json", json.dumps(spec))
        atomic_text(path, json.dumps(result))
        session_root = None
        try:
            session_root = on_submitted(candidate_id, job) if on_submitted else None
            args = [candidate_id, job, str(executable)]
            if session_root is not None:
                args.append(str(session_root))
            worker = launch_worker(folder, result, "agent.research.evaluation_worker", args, executable)
        except (ModelError, OSError) as error:
            result.update(status="failed", error=str(error))
            atomic_text(path, json.dumps(result))
            if session_root is not None:
                wake_experiment_listeners(session_root)
            return result
    return wait_for_worker(worker, 0, folder)


def finish_queued_evaluation(folder: Path, spec: dict) -> None:
    path = folder / "result.json"
    result = read_json(path)
    result["status"] = "running"
    atomic_text(path, json.dumps(result))
    pair = {key: spec[key] for key in ("baseline", "candidate")}
    try:
        for reference in pair.values():
            wait_for_job(load_simulation_result(reference).job_folder)
            method = {key: spec[key] for key in ("metric_profile", "temperature", "annual", "resilience_index") if key in spec}
            compute_experiment_metrics({**reference, **method, "action": "compute"})
        comparison = evaluate_retrofit(pair)
        result.update(status="completed", comparison={key: comparison[key] for key in (
            "conclusion", "evaluation_record", "has_incomplete_comparisons", "baseline_metrics", "candidate_metrics",
        )})
    except (ModelError, OSError) as error:
        result.update(status="failed", error=str(error))
    atomic_text(path, json.dumps(result, ensure_ascii=False, indent=2))
