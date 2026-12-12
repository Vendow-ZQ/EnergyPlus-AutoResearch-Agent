"""Snapshot and run one controlled baseline/candidate EnergyPlus comparison."""

import json
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from ..events import EXPERIMENT_SUBMITTED
from ..experiment_hooks import wake_experiment_listeners
from ..metrics.zone_temperature import compare_zone_temperature
from ..workspace import atomic_text, candidate_lock, candidate_path, display_path, fingerprint, workspace_path
from .candidates import copy_model_tree, open_candidate
from .catalog import ModelError, ModelRevision, get_model, local_path, read_json
from .openstudio import resolve_openstudio
from .inspection import external_dependencies, read_input
from .provenance import control_signatures
from .run_state import experiment_folder, experiment_status, read_run_status
from .simulation import finish_run, launch_worker, resolve_workflow_inputs, wait_for_worker


CASES = ("baseline", "candidate")


def inspect_case(inputs: Path, record: dict, zone: str | None) -> dict:
    entry, _, seed, weather, dependencies = resolve_workflow_inputs(inputs, record)
    objects = read_input(seed)["objects"]
    if zone and not any(o["type"] == "OS:ThermalZone" and o["name"].casefold() == zone.casefold() for o in objects):
        raise ModelError(f"The requested thermal zone is missing from an input model: {zone}.")
    external = external_dependencies(ModelRevision(inputs, entry, {}), seed, objects)
    if any(item["status"] != "present" for item in external):
        raise ModelError("Resolve the registered external model files in both cases before running.")
    measures = [local_path(inputs, item["path"]) for item in dependencies if item["kind"] == "measure"]
    return {
        "source_osw_sha256": fingerprint(entry), "seed_sha256": fingerprint(seed), "weather_sha256": fingerprint(weather),
        "control_and_output_settings": control_signatures(objects),
        "measure_files": {path.relative_to(inputs).as_posix(): fingerprint(path)
                          for measure in measures for path in sorted(measure.rglob("*")) if path.is_file()},
        "external_files": {item["path"]: fingerprint(local_path(inputs, item["path"])) for item in external},
    }


def check_conditions(baseline: dict, candidate: dict, stage: str) -> None:
    different = [name for name in sorted(baseline.keys() | candidate.keys()) if baseline.get(name) != candidate.get(name)]
    if different:
        raise ModelError(f"{stage} differs between baseline and candidate: {', '.join(different)}.")


def run_experiment_worker(folder: Path, executable: Path) -> None:
    state = folder / "result.json"
    spec = read_json(folder / "experiment.json")
    result = read_json(state)
    record = spec["model"]
    case_settings = ("weather_sha256", "control_and_output_settings", "measure_files", "external_files")

    def save() -> None:
        atomic_text(state, json.dumps(result, ensure_ascii=False, indent=2))

    result.update(status="running", phase="checking_inputs")
    save()
    try:
        result["inputs"] = {case: inspect_case(folder / case / "inputs", record, spec["zone"]) for case in CASES}
        source_settings = [{key: result["inputs"][case][key] for key in case_settings} for case in CASES]
        check_conditions(*source_settings, stage="Source conditions")
        for case in CASES:
            result["phase"] = case
            result["cases"][case]["status"] = "running"
            save()
            run = {"status": "preparing", "action": "run", "case": case, "result": result["cases"][case]["result"]}
            outcome = finish_run(folder / case, record, run, spec["timeout_seconds"], executable)
            result["cases"][case] = outcome
            if outcome["status"] != "completed":
                result.update(status=outcome["status"], error=f"{case}: {outcome['error']}")
                save()
                return
            save()

        result["phase"] = "checking_solver_inputs"
        save()
        solver_files = {case: workspace_path(result["cases"][case]["files"]["in.idf"]) for case in CASES}
        result["solver_inputs"] = {case: {"sha256": fingerprint(path),
                                         "control_and_output_settings": control_signatures(read_input(path)["objects"])}
                                   for case, path in solver_files.items()}
        check_conditions(*(result["solver_inputs"][case]["control_and_output_settings"] for case in CASES),
                         stage="Solver conditions")
    except TimeoutExpired:
        result.update(status="timed_out", error="OpenStudio input checking or EnergyPlus solver readback timed out.")
        save()
        return
    except (ModelError, OSError) as error:
        result.update(status="failed", error=str(error))
        save()
        return

    result["phase"] = "evaluating"
    save()
    if spec["zone"]:
        try:
            sql = [workspace_path(result["cases"][case]["files"]["eplusout.sql"]) for case in CASES]
            result["evaluation"] = compare_zone_temperature(*sql, spec["zone"], spec["threshold_c"])
        except (KeyError, ModelError, OSError) as error:
            reason = "At least one completed case has no SQL output." if isinstance(error, KeyError) else str(error)
            result["evaluation"] = {"status": "unavailable", "reason": reason}
    result.update(status="completed", phase="finished")
    save()


def run_energyplus_experiment(values: dict, *, baseline_model: ModelRevision | None = None) -> dict:
    candidate_id, experiment_id = values["candidate_id"], values["experiment_id"]
    if values["action"] == "status":
        return experiment_status(candidate_id, experiment_id)
    candidate = candidate_path(candidate_id)
    folder = experiment_folder(candidate_id, experiment_id)

    zone = values.get("zone")
    if zone is not None and not zone.strip():
        raise ModelError("Provide a thermal zone name or omit zone.")
    if zone is None and "threshold_c" in values:
        raise ModelError("Specify a zone when requesting a temperature threshold.")
    try:
        threshold = float(values.get("threshold_c", 28)) if zone else None
    except OverflowError as error:
        raise ModelError("Provide a finite air temperature threshold in °C.") from error
    spec = {"zone": zone, "threshold_c": threshold,
            "timeout_seconds": values.get("timeout_seconds", 600)}
    state = folder / "result.json"
    config = folder / "experiment.json"
    on_submitted = EXPERIMENT_SUBMITTED.get()
    with candidate_lock(candidate):
        if state.is_file():
            previous = read_json(config)
            if previous.get("kind") or any(previous.get(name) != value for name, value in spec.items()):
                raise ModelError("This experiment ID already has different settings. Use a new experiment ID.")
            if on_submitted is not None:
                on_submitted(candidate_id, experiment_id)
            return read_run_status(folder)

        model, record = open_candidate(candidate_id)
        if model.entry.suffix.lower() != ".osw":
            raise ModelError("An EnergyPlus comparison requires an OpenStudio OSW candidate.")
        baseline = baseline_model if baseline_model is not None else get_model(
            record["baseline"]["model_id"], record["baseline"]["revision"],
        )
        if baseline.entry.relative_to(baseline.folder).as_posix() != record["entry"] or (
            read_json(baseline.entry) != record["original_workflow"]
        ):
            raise ModelError("The registered baseline workflow changed since the candidate was created.")
        if baseline_model is not None and baseline.describe() != record["baseline"]:
            raise ModelError("The study baseline does not match the candidate's recorded baseline.")
        executable = resolve_openstudio()
        folder.parent.mkdir(parents=True, exist_ok=True)
        result = {"status": "preparing", "phase": "snapshotting", "candidate_id": candidate_id, "experiment_id": experiment_id,
                  "baseline": record["baseline"], "experiment": display_path(config), "result": display_path(state),
                  "cases": {case: {"status": "not_started", "result": display_path(folder / case / "result.json")}
                            for case in CASES}}
        with TemporaryDirectory(prefix=".experiment-", dir=folder.parent) as staging:
            pending = Path(staging)
            atomic_text(pending / config.name, json.dumps({**spec, "model": record}, ensure_ascii=False, indent=2))
            atomic_text(pending / state.name, json.dumps(result, ensure_ascii=False, indent=2))
            pending.rename(folder)
        session_root = None
        try:
            if on_submitted is not None:
                session_root = on_submitted(candidate_id, experiment_id)
            for case, source in zip(CASES, (baseline.folder, model.folder), strict=True):
                copy_model_tree(source, folder / case / "inputs")
            args = [candidate_id, experiment_id, str(executable)]
            if session_root is not None:
                args.append(str(session_root))
            worker = launch_worker(folder, result, "agent.energyplus.experiment_worker",
                                   args, executable)
        except (ModelError, OSError) as error:
            result.update(status="failed", error=str(error))
            atomic_text(state, json.dumps(result, ensure_ascii=False, indent=2))
            if session_root is not None:
                wake_experiment_listeners(session_root)
            return result
    return wait_for_worker(worker, values.get("wait_seconds", 0), folder)
