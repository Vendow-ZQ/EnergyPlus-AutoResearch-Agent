"""Compare measured baseline and retrofit results and persist the assessment."""

import json
from hashlib import sha256
from math import isclose

from ..energyplus.catalog import ModelError
from ..energyplus.run_results import SimulationResult, load_simulation_result, read_evidence_record
from ..workspace import atomic_text, display_path
from .experiment_results import artifact_hashes, record_profile, stored_metrics


def metric_delta(before, after, *, higher=False, relative=True) -> dict:
    row = {"baseline": before, "candidate": after}
    if before is None or after is None:
        return {**row, "status": "unavailable"}
    difference = after - before
    status = ("unchanged" if isclose(after, before, rel_tol=1e-9, abs_tol=1e-9)
              else "improved" if (difference > 0) == higher else "worsened")
    return {**row, "status": status, "delta": difference,
            "percent_change": 100 * difference / before if relative and before else None}


def resilience_deltas(baseline, candidate, scenario: str) -> dict:
    differences = {}
    for zone, indices in baseline["zones"].items():
        differences[zone] = {}
        for index, before in indices.items():
            after = candidate["zones"][zone][index]
            metrics = {name: metric_delta(before.get(name), after.get(name), relative=name != "peak_index_c")
                       for name in ("degree_hours_c_h", "exceedance_duration_h", "peak_index_c")}
            if scenario == "outage":
                for metric, status_field, higher in (
                    ("time_to_first_exceedance_h", "first_exceedance_status", True),
                    ("recovery_time_h", "recovery_status", False),
                ):
                    row = metric_delta(before[metric], after[metric], higher=higher)
                    if row["status"] == "unavailable":
                        row.update(status="censored", baseline_state=before[status_field], candidate_state=after[status_field])
                        if (before[metric] is None) != (after[metric] is None):
                            row["observed_direction"] = ("improved" if (after[metric] is None) == higher else "worsened")
                    metrics[metric] = row
            differences[zone][index] = metrics
    return differences


def annual_deltas(baseline, candidate) -> dict:
    def compare_fields(left, right, fields):
        return {name: metric_delta(left.get(name), right.get(name)) for name in fields}

    groups = {
        "cooling_demand": ("sensible_kwh_th", "latent_kwh_th", "total_kwh_th"),
        "peak_cooling_load": ("thermal_kw",),
        "hvac_electricity": ("kwh_el",),
        "facility_electricity": ("kwh_el",),
    }
    differences = {key: compare_fields(baseline[key], candidate[key], fields) for key, fields in groups.items()}
    for key, fields in (("cooling_demand", ("sensible_kwh_th_per_m2", "latent_kwh_th_per_m2", "total_kwh_th_per_m2")),
                        ("facility_electricity", ("kwh_el_per_m2",))):
        differences[key].update(compare_fields(baseline[key].get("intensity", {}), candidate[key].get("intensity", {}), fields))
    b_zones, c_zones = baseline["occupied_overheat"].get("zones", {}), candidate["occupied_overheat"].get("zones", {})
    differences["occupied_overheat"] = {}
    for zone in sorted(b_zones.keys() | c_zones.keys()):
        before, after = b_zones.get(zone, {}), c_zones.get(zone, {})
        if before.get("occupied_schedule_sha256") != after.get("occupied_schedule_sha256"):
            differences["occupied_overheat"][zone] = {
                "status": "unavailable", "reason": "Occupied intervals differ across the two cases.",
                "baseline_occupied_hours": before.get("occupied_hours"), "candidate_occupied_hours": after.get("occupied_hours"),
            }
        else:
            differences["occupied_overheat"][zone] = compare_fields(
                before, after, ("overheated_occupied_hours", "nighttime_overheated_occupied_hours", "unmet_cooling_occupied_hours")
            )
    if not differences["occupied_overheat"]:
        differences["occupied_overheat"]["overheated_occupied_hours"] = metric_delta(None, None)
    return differences


def delta_statuses(differences: dict):
    for value in differences.values():
        if "status" in value:
            yield value["status"]
            if "observed_direction" in value:
                yield value["observed_direction"]
        else:
            yield from delta_statuses(value)


def comparison_runs(references: dict) -> tuple[SimulationResult, SimulationResult]:
    baseline = load_simulation_result(references["baseline"])
    candidate = load_simulation_result(references["candidate"])
    if baseline.role != "baseline" or candidate.role != "candidate":
        raise ModelError("Select a recorded baseline and a recorded candidate. Use case for paired runs.")
    if baseline.paired_id or candidate.paired_id:
        if not baseline.paired_id or baseline.paired_id != candidate.paired_id:
            raise ModelError("Paired cases must come from the same A/B experiment.")
    elif not candidate.plan or not baseline.baseline_sha256 or (
        baseline.baseline != candidate.baseline or baseline.baseline_sha256 != candidate.baseline_sha256
    ):
        raise ModelError("The comparison requires the verified candidate and its exact saved baseline snapshot.")
    return baseline, candidate


def evaluation_input(run: SimulationResult, reference: dict) -> tuple[dict, str]:
    sql, idf = run.artifact_paths()
    record, location = stored_metrics(run, reference.get("metrics_id", "metrics"))
    if ("run" in record and record["run"] != run.reference) or record["hashes"] != artifact_hashes(run, sql, idf):
        raise ModelError("The saved metrics refer to different simulation artifacts. Recompute them.")
    return record, location


def stored_evaluation(run: SimulationResult, evaluation_id: str) -> tuple[dict, str]:
    path = run.evidence_path("evaluations", evaluation_id)
    if not path.is_file():
        raise ModelError("No saved evaluation with that ID in this run.")
    location = display_path(path)
    return read_evidence_record(location, "evaluations"), location


def evaluate_retrofit(values: dict) -> dict:
    baseline_run, candidate_run = comparison_runs(values)
    if candidate_run.paired_id and not all(run.expected_idf_sha256 for run in (baseline_run, candidate_run)):
        raise ModelError("The A/B result has no verified solver input evidence for both cases.")
    baseline, baseline_path = evaluation_input(baseline_run, values["baseline"])
    candidate, candidate_path = evaluation_input(candidate_run, values["candidate"])
    profile = record_profile(baseline)
    if (profile != record_profile(candidate) or baseline["conditions"] != candidate["conditions"]
            or baseline["method"] != candidate["method"]):
        raise ModelError("The scenario, weather, controls, measures or calculation conventions differ between the runs.")
    scenario = baseline["scenario"]
    if profile == "annual":
        differences = annual_deltas(baseline["metrics"], candidate["metrics"])
    elif profile == "temperature":
        differences = {key: metric_delta(before, candidate["metrics"][key], relative=not key.endswith("_c"))
                       for key, before in baseline["metrics"].items()}
    else:
        differences = resilience_deltas(baseline["metrics"], candidate["metrics"], scenario)
    statuses = set(delta_statuses(differences))
    if {"improved", "worsened"} <= statuses:
        conclusion = "tradeoffs"
    elif "improved" in statuses:
        conclusion = "observed_improvement"
    elif "worsened" in statuses:
        conclusion = "observed_worsening"
    else:
        conclusion = "no_observed_change" if "unchanged" in statuses else "insufficient_evidence"
    identity = {"baseline_metrics": baseline_path, "candidate_metrics": candidate_path,
                "baseline_hashes": baseline["hashes"], "candidate_hashes": candidate["hashes"]}
    key = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
    path = candidate_run.evidence_path("evaluations", f"evaluation-{key}")
    record = {"version": 1, "evaluation_id": f"evaluation-{key}", "scenario": scenario, "plan": candidate["plan"],
              "metric_profile": profile, "measure_numbers": candidate["measure_numbers"], **identity, "conclusion": conclusion,
              "has_incomplete_comparisons": bool(statuses & {"unavailable", "censored"}), "metrics": differences}
    if (scenario == "outage" and baseline_run.candidate_id == candidate_run.candidate_id
            and candidate_run.settings.get("model", {}).get("operations", {}).get("measure")):
        from .measure_verification import paired_measure_evidence
        record.update(paired_measure_evidence(baseline_run, candidate_run))
    path.parent.mkdir(parents=True, exist_ok=True)
    status = "evaluated"
    location = display_path(path)
    try:
        atomic_text(path, json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n", overwrite=False)
    except FileExistsError:
        status = "already_evaluated"
        record = read_evidence_record(location, "evaluations")
    return {**record, "status": status, "evaluation_record": location}
