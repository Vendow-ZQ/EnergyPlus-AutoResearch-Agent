"""Run, resume and inspect a two-round EnergyPlus glazing study."""

import math
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from time import sleep
from uuid import uuid4

from ..energyplus.candidates import copy_model_tree, create_model_candidate, open_candidate
from ..energyplus.catalog import ModelError, ModelRevision, get_model, read_json, read_revision
from ..energyplus.experiment import run_energyplus_experiment
from ..energyplus.run_state import experiment_folder, experiment_status
from ..energyplus.glazing import set_window_glazing, window_glazing
from ..llm.config import load_config
from ..workspace import candidate_lock, candidate_path, display_path
from .contracts import StudyContract
from .planner import select_variant
from .store import require_visible_study, save_json, study_path, tree_digest


ACTIVE = {"preparing", "queued", "running"}
FINAL = {"completed", "failed"}


def start_study(study_id: str, case_path: Path, *, policy: str, profile: str, model: str | None) -> dict:
    folder = study_path(study_id)
    if folder.exists():
        raise ModelError(f"Study {study_id} already exists. Resume it by ID.")
    contract = StudyContract.model_validate(read_json(case_path))
    source = get_model(contract.model_id, contract.revision)
    if source.entry.suffix.lower() != ".osw":
        raise ModelError("The glazing study requires a registered OpenStudio OSW baseline.")
    planner = {"policy": policy}
    if policy == "model":
        config = load_config(profile, model=model)
        planner.update(profile=profile, model=config.model)
    elif policy != "reference":
        raise ModelError("Choose the model or reference planner policy.")

    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".study-", dir=folder.parent) as staging:
        pending = Path(staging)
        snapshot = pending / "baseline" / contract.model_id / contract.revision
        snapshot.parent.mkdir(parents=True)
        copy_model_tree(source.folder, snapshot)
        baseline = read_revision(snapshot)
        glazing = window_glazing(baseline, contract.window)
        if any(math.isclose(v.shgc, glazing["shgc"], abs_tol=1e-9) for v in contract.variants):
            raise ModelError("A study variant has the same SHGC as the baseline.")
        save_json(pending / "contract.json", {"case": contract.model_dump(), "planner": planner,
                                              "baseline": baseline.describe(), "baseline_glazing": glazing,
                                              "baseline_sha256": tree_digest(snapshot)})
        state = {"version": 1, "study_id": study_id, "run_key": uuid4().hex, "status": "ready",
                 "max_rounds": contract.max_rounds, "simulation_case_limit": 2 * contract.max_rounds, "rounds": []}
        save_json(pending / "state.json", state)
        pending.rename(folder)
    return state


def plan_round(contract: StudyContract, planner: dict, state: dict) -> dict:
    previous = state["rounds"][-1] if state["rounds"] else None
    number = len(state["rounds"]) + 1
    if previous is None:
        variant = next(item for item in contract.variants if item.id == contract.first_variant)
        reason, based_on = "使用实验契约指定的首轮候选。", None
    else:
        variant, reason = select_variant(contract, previous, planner)
        based_on = {"round": previous["round"], "candidate_id": previous["candidate_id"],
                    "experiment_id": previous["experiment_id"], "comparison": previous["comparison"]}
    return {"round": number, "phase": "planned", "variant": variant.model_dump(), "reason": reason,
            "based_on": based_on, "candidate_id": f"study-{state['run_key']}-r{number}",
            "experiment_id": "comparison"}


def prepare_round(baseline: ModelRevision, frozen: dict, contract: StudyContract, step: dict) -> None:
    if tree_digest(baseline.folder) != frozen["baseline_sha256"]:
        raise ModelError("The frozen baseline snapshot changed.")
    candidate_id = step["candidate_id"]
    if not candidate_path(candidate_id).exists():
        create_model_candidate({"candidate_id": candidate_id}, baseline=baseline)
    candidate, record = open_candidate(candidate_id)
    if record["baseline"] != frozen["baseline"] or record["candidate_id"] != candidate_id:
        raise ModelError("The candidate does not belong to the recorded study baseline.")
    before = frozen["baseline_glazing"]
    edit = set_window_glazing({"candidate_id": candidate_id, "window_name": contract.window,
                               "u_factor": before["u_factor"], "shgc": step["variant"]["shgc"]})
    if edit.get("status") not in {"edited", "unchanged"}:
        raise ModelError(edit.get("error", "The glazing edit did not complete."))
    readback = window_glazing(candidate, contract.window)
    expected = {**before, "shgc": step["variant"]["shgc"]}
    if readback != expected:
        raise ModelError("Read-back did not match the requested glazing or a fixed glazing field changed.")
    step.update(phase="prepared", edit={"window": contract.window, "before": before, "after": readback,
                                        "source": edit["path"], "object_id": edit["object_id"]},
                candidate_sha256=tree_digest(candidate.folder))


def collect_round(contract: StudyContract, step: dict, result: dict) -> None:
    evidence = result.get("evaluation", {})
    step["result"] = {key: result[key] for key in ("status", "result", "cases", "solver_inputs", "evaluation", "error")
                      if key in result}
    if result["status"] != "completed" or evidence.get("status") != "available":
        reason = result.get("error") or evidence.get("reason") or "No valid temperature comparison was returned."
        step.update(phase="failed", error=reason)
        return
    baseline, candidate = (evidence[key][contract.metric] for key in ("baseline", "candidate"))
    if (evidence.get("zone"), evidence.get("threshold_c")) != (contract.zone, contract.threshold_c):
        step.update(phase="failed", error="The output zone or threshold does not match the study contract.")
        return
    step.update(phase="completed", comparison={"metric": contract.metric, "baseline": baseline,
                                               "candidate": candidate, "delta": candidate - baseline})


def run_study(study_id: str, *, wait: bool = True) -> dict:
    folder = study_path(study_id)
    try:
        with candidate_lock(folder, blocking=False):
            return advance_study(folder, wait=wait)
    except BlockingIOError as error:
        raise ModelError(f"Study {study_id} already has an active driver. Use study status.") from error


def advance_study(folder: Path, *, wait: bool) -> dict:
    require_visible_study(folder)
    path = folder / "state.json"
    state = read_json(path)
    if state["status"] in FINAL:
        return state
    frozen = read_json(folder / "contract.json")
    contract = StudyContract.model_validate(frozen["case"])
    baseline = read_revision(folder / "baseline" / contract.model_id / contract.revision)
    rounds = state["rounds"]
    state["status"] = "running"
    state.pop("error", None)
    try:
        while True:
            if not rounds or rounds[-1]["phase"] == "completed":
                if len(rounds) == contract.max_rounds:
                    ranked = min(rounds, key=lambda item: item["comparison"]["candidate"])
                    state.update(status="completed", stop_reason="round_budget_reached",
                                 best_round=ranked["round"] if ranked["comparison"]["delta"] < 0 else None)
                    save_json(path, state)
                    return state
                rounds.append(plan_round(contract, frozen["planner"], state))
                save_json(path, state)

            step = rounds[-1]
            candidate_id, experiment_id = step["candidate_id"], step["experiment_id"]
            run_folder = experiment_folder(candidate_id, experiment_id)
            if step["phase"] == "planned":
                prepare_round(baseline, frozen, contract, step)
                save_json(path, state)
            if run_folder.exists():
                result = experiment_status(candidate_id, experiment_id)
            else:
                if step["phase"] != "prepared":
                    raise ModelError("A submitted experiment is missing. Restore its records before resuming.")
                candidate, _ = open_candidate(candidate_id)
                if (tree_digest(candidate.folder) != step["candidate_sha256"] or
                        tree_digest(baseline.folder) != frozen["baseline_sha256"]):
                    raise ModelError("Study inputs changed before submission.")
                result = run_energyplus_experiment({"action": "submit", "candidate_id": candidate_id,
                                                    "experiment_id": experiment_id, "zone": contract.zone,
                                                    "threshold_c": contract.threshold_c,
                                                    "timeout_seconds": contract.timeout_seconds},
                                                   baseline_model=baseline)
            if result["status"] in ACTIVE:
                if step["phase"] != "waiting":
                    step.update(phase="waiting", result_path=display_path(run_folder / "result.json"))
                    save_json(path, state)
                if not wait:
                    return state
                sleep(1)
                continue
            collect_round(contract, step, result)
            if len(rounds) == 2 and step["phase"] == "completed" and not math.isclose(
                rounds[0]["comparison"]["baseline"], step["comparison"]["baseline"], rel_tol=1e-8, abs_tol=1e-7,
            ):
                step.update(phase="failed", error="The frozen baseline did not reproduce its first-round metric.")
            if step["phase"] == "failed":
                state.update(status="failed", stop_reason=step["error"])
                save_json(path, state)
                return state
            save_json(path, state)
    except (OSError, ValueError, RuntimeError, TimeoutExpired) as error:
        state.update(status="paused", error=str(error))
        save_json(path, state)
        raise


def active_glazing_job(step: dict) -> dict | None:
    candidate_id, experiment_id = step["candidate_id"], step["experiment_id"]
    if step["phase"] in {"prepared", "waiting"} and experiment_folder(candidate_id, experiment_id).exists():
        job = experiment_status(candidate_id, experiment_id)
        return {key: job[key] for key in ("status", "phase", "result") if key in job}
    return None


def study_status(study_id: str) -> dict:
    folder = study_path(study_id)
    require_visible_study(folder)
    state = read_json(folder / "state.json")
    if state["rounds"] and (job := active_glazing_job(state["rounds"][-1])):
        state["active_experiment"] = job
    return state
