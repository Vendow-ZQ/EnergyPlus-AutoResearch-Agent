"""Find reusable, audited baseline artifacts for an exact experiment setup."""

import json
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from time import sleep
from uuid import uuid4

from ..energyplus.catalog import ModelError, ModelRevision, read_json
from ..energyplus.run_results import ANNUAL_TIMESTEPS_PER_HOUR, DEFAULT_OUTAGE_HOURS, SimulationResult, load_simulation_result
from ..energyplus.scenario_runs import diagnostic_conditions, scenario_environment
from ..metrics.experiment_results import artifact_hashes, measurement_setup, metric_profile, record_profile
from ..metrics.retrofit_evaluation import evaluation_input
from ..workspace import candidate_lock, workspace_path


def baseline_conditions(model: ModelRevision, params: dict) -> dict:
    entry = model.entry.relative_to(model.folder).as_posix()
    hours = params.get("outage_hours", DEFAULT_OUTAGE_HOURS)
    annual = params["scenario"] == "annual"
    _, _, fingerprints = scenario_environment(model.folder, {"entry": entry, "original_workflow": read_json(model.entry)},
                                               outage_hours=hours, annual=annual)
    return {**fingerprints, **diagnostic_conditions(params), "scenario": params["scenario"], "zones": sorted({name.upper() for name in params["zones"]}),
            "outage_date": params.get("outage_date"),
            "start_hour": int(params["start_hour"]) if "start_hour" in params else None,
            **({"outage_hours": hours} if hours != DEFAULT_OUTAGE_HOURS else {}),
            **({"annual_timesteps_per_hour": ANNUAL_TIMESTEPS_PER_HOUR} if annual else {})}


def baseline_matches(run: SimulationResult, model: ModelRevision, digest: str, conditions: dict) -> bool:
    return (run.source == "scenario" and run.role == "baseline" and run.job_status == "completed"
            and run.baseline_sha256 == digest and run.baseline == model.describe()
            and run.comparison_settings == conditions and bool(run.audit))


def metrics_identity(method: dict) -> str:
    return "baseline-" + sha256(json.dumps(method, sort_keys=True).encode()).hexdigest()[:16]


@contextmanager
def baseline_slot(digest: str, conditions: dict, check_cancel):
    key = sha256(json.dumps([digest, conditions], sort_keys=True).encode()).hexdigest()
    folder = workspace_path(f"workbench/_baseline_cache/{key}")
    folder.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        while True:
            check_cancel()
            try:
                stack.enter_context(candidate_lock(folder, blocking=False))
            except BlockingIOError:
                sleep(0.5)
            else:
                break
        yield


def reuse_baseline(model: ModelRevision, digest: str, conditions: dict, options: dict) -> tuple[dict | None, dict | None]:
    """Prefer a computed metric record, then an exact raw simulation."""
    raw_run = None
    root = workspace_path("workbench")
    pattern = f"base-{digest[:16]}-*/experiments/*/experiment.json"
    for spec_path in sorted(root.glob(pattern), reverse=True):
        ref = {"candidate_id": spec_path.parents[2].name, "run_id": spec_path.parent.name, "source": "scenario"}
        try:
            spec = read_json(spec_path)
            if spec.get("case") != "baseline" or any(spec.get(key) != value for key, value in conditions.items()):
                continue
            run = load_simulation_result(ref)
            if not baseline_matches(run, model, digest, conditions):
                continue
            sql, idf = run.artifact_paths()
            profile = metric_profile(run, options)
            method, _ = measurement_setup(run, profile, options)
            identifier = metrics_identity(method)
        except (ModelError, OSError, KeyError):
            continue

        metric_folder = run.evidence_path("metrics", identifier).parent
        repair_ids = sorted((path.stem for path in metric_folder.glob(f"{identifier}-*.json")), reverse=True)
        for metrics_id in ("metrics", identifier, *repair_ids):
            reference = {**ref, "metrics_id": metrics_id}
            try:
                if not run.evidence_path("metrics", metrics_id).is_file():
                    continue
                record, path = evaluation_input(run, reference)
                if record_profile(record) == profile and record["method"] == method:
                    return reference, {"metrics": record["metrics"], "metrics_record": path}
            except (ModelError, OSError, KeyError):
                continue
        if raw_run is None:
            try:
                artifact_hashes(run, sql, idf)
            except (ModelError, OSError):
                continue
            if run.evidence_path("metrics", identifier).exists():
                identifier = f"{identifier}-{uuid4().hex[:8]}"
            raw_run = {**ref, "metrics_id": identifier}
    return raw_run, None
