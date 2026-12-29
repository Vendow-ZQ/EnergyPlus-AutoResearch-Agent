"""Read-only audit for whole-building Web outage pilots, independent of the planner."""

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from ..energyplus.building_scope import BUILDING
from ..energyplus.catalog import ModelError, read_json
from ..energyplus.retrofit_plans import find_saved_plan
from ..energyplus.run_results import DEFAULT_OUTAGE_HOURS, load_simulation_result, read_evidence_record
from ..metrics.energyplus_sql import open_outputs
from ..metrics.resilience import THRESHOLDS, main_metrics, thermal_series
from ..metrics.retrofit_evaluation import evaluation_input, resilience_deltas
from ..workspace import candidate_lock, fingerprint, tree_digest, workspace_path
from .outage_catalog import METRIC_NAMES
from . import experiment_design as design
from .retrofit_options import decision_pool
from .store import require_visible_study, study_path
from .study_scores import outage_rows, resilience_score


def event_summary(path: Path) -> dict:
    """Count calls once at dispatch. Separate preparation, annual and unexecuted next plans."""
    tools, calls, repeats, failures = Counter(), {}, [], []
    requests, phases, dispatched = {}, Counter(), set()
    tool_ms, simulation_starts, simulation_ms = Counter(), {}, Counter()
    retries = pauses = fallbacks = 0
    dispatches = set()
    last = None
    with path.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n"):
                break
            event = json.loads(line)
            last = event["time"]
            stage, number = event.get("stage"), event.get("round")
            name, kind = event["title"], event["kind"]
            if kind == "tool":
                key = event["call_id"]
                if event["action"] == "call":
                    tools[name] += 1
                    phases[stage] += 1
                    if name == "run_experiment_simulation":
                        args = event["payload"]
                        dispatches.add((args.get("candidate_id"), args.get("run_id")))
                    payload = json.dumps(event["payload"], sort_keys=True).encode()
                    signature = (name, sha256(payload).hexdigest())
                    if signature in dispatched:
                        repeats.append({"round": number, "tool": name})
                    dispatched.add(signature)
                    calls[key] = name
                else:
                    calls.pop(key, None)
                    tool_ms[name] += event.get("duration_ms", 0)
                    if event["action"] == "error":
                        failures.append({"round": number, "tool": name})
            elif kind == "simulation" and "status" in event:
                # First observed state to terminal notification, including queue and input/output checks.
                job = (stage, number)
                now = datetime.fromisoformat(last)
                if event["status"] in {"queued", "preparing", "running"}:
                    simulation_starts.setdefault(job, now)
                elif job in simulation_starts:
                    duration = (now - simulation_starts.pop(job)).total_seconds()
                    simulation_ms[stage] += round(duration * 1000)
            elif kind == "thinking" and "request_id" in event:
                row = requests.setdefault(event["request_id"], {"stage": stage, "round": number, "task": name})
                row.update({k: event[k] for k in ("model", "history_rounds", "evidence_chars", "duration_ms", "status", "usage")
                            if k in event})
                row.setdefault("usage", None)
            elif kind == "fallback":
                fallbacks += 1
            elif kind == "model_retry":
                retries += 1
            elif kind == "status" and event.get("status") == "paused":
                pauses += 1
    return {"last_event": last, "tool_calls": tools, "calls_by_stage": phases, "repeat_payloads": repeats,
            "tool_errors": failures, "unclosed_calls": list(calls.values()), "model_requests": list(requests.values()),
            "tool_duration_ms": tool_ms, "simulation_observed_ms": simulation_ms,
            "model_retries": retries, "pauses": pauses, "fallbacks": fallbacks,
            "unique_submit_keys": len(dispatches)}


def context_digest(contract, baseline):
    """Group comparable tasks for post-hoc inspection. Never feed other runs to the planner."""
    task = {key: contract.get(key) for key in ("baseline_sha256", "measure_scope", "score_method", "measure_schema")}
    task["candidates"] = sorted(contract["candidates"], key=lambda item: item["id"])
    task.update(conditions=baseline["conditions"], method=baseline["method"], baseline_hashes=baseline["hashes"])
    return sha256(json.dumps(task, sort_keys=True).encode()).hexdigest()


def date_series_digest(contract, baseline):
    """Match outage trials across dates without equating their individual solver outputs."""
    case = contract["case"]
    if case.get("resilience_index") != "SET":
        return None
    task = {k: contract.get(k) for k in ("baseline_sha256", "measure_scope", "score_method", "measure_schema")}
    task["case"] = {k: case.get(k) for k in ("model_id", "revision", "weather_id", "outage_hours", "start_hour")}
    task["zones"] = sorted(case["zones"])
    task["conditions"] = {k:v for k,v in baseline["conditions"].items() if k != "outage_date"}
    task["method"] = baseline["method"]
    return sha256(json.dumps(task, sort_keys=True).encode()).hexdigest()


def verify_round(row, option, baseline, baseline_path, contract, prior):
    """Check persisted coverage receipts and evaluation against hashed IDF/SQL and metric records."""
    if row["candidate"] != option or row["parameter"] != option["parameter"] or row["measure_type"] != option["type"]:
        raise ModelError("Round differs from the frozen option.")
    for view in ("osm", "actual_idf"):
        receipt = row["submitted_input"][view]
        if shade := option["parameter"].get("shade"):
            if receipt.get("shade") != shade or len(receipt.get("shades", [])) != shade["surfaces"]:
                raise ModelError(f"Shading assembly mismatch in {view}.")
        if strategy := option["parameter"].get("strategy"):
            if (receipt.get("policy") != strategy["id"] or receipt.get("exterior_open_fraction") != .5
                    or view == "actual_idf" and receipt.get("grid_signal") != "Baseline Grid Available"):
                raise ModelError(f"Door control mismatch in {view}.")
        if board := option["parameter"].get("board"):
            from ..energyplus.insulation import properties
            surfaces = receipt.get("surfaces", [])
            if (receipt.get("board") != board or len(surfaces) != option["target"]["count"]
                    or {s["target"] for s in surfaces} != {m["name"] for m in option["target"]["members"]}
                    or any(s.get("board_id") != option["id"] or s.get("verified_properties") != properties(board)
                           for s in surfaces)):
                raise ModelError(f"Insulation board mismatch in {view}.")
        if glass := option["parameter"].get("product"):
            expected = {k:glass[k] for k in ("u_factor", "shgc", "visible_transmittance")}
            windows = receipt.get("windows", [])
            if (len(windows) != option["target"]["count"]
                    or {w["window"] for w in windows} != {m["name"] for m in option["target"]["members"]}
                    or any(w["after"] != expected for w in windows)):
                raise ModelError(f"Glazing product mismatch in {view}.")
        if (receipt["target_count"] != option["target"]["count"]
                or receipt["value"] != option["parameter"]["value"]):
            raise ModelError(f"Incorrect coverage or value in {view}.")
    run = load_simulation_result(row["run"])
    candidate, path = evaluation_input(run, row["run"])
    evaluation = read_evidence_record(row["evaluation"], "evaluations")
    if not run.plan:
        raise ModelError("Missing candidate plan.")
    saved = find_saved_plan(**run.plan)
    if not saved:
        raise ModelError("Candidate plan not found.")
    plan = saved["plan"]
    links = {"baseline_metrics": baseline_path}
    if prior:
        links["previous_evaluation"] = prior[-1]["evaluation"]
    if (run.role != "candidate" or run.candidate_id != row["candidate_id"] or run.plan != evaluation["plan"]
            or run.plan["plan_id"] != row["candidate_id"] or plan["candidate"] != option
            or plan["hypothesis"]["statement"] != row["hypothesis"]
            or plan["measures"][0]["rationale"] != row["reason"]
            or plan["experiment_evidence"] != links or row["based_on"] != [item["round"] for item in prior]
            or not run.audit or not run.audit["grid_schedule_verified"]
            or run.audit["event_max_facility_electricity_j_per_interval"] != 0
            or candidate["conditions"] != baseline["conditions"] or candidate["method"] != baseline["method"]
            or candidate["baseline_sha256"] != contract["baseline_sha256"]
            or path != row["metrics_record"] or path != evaluation["candidate_metrics"]
            or baseline_path != evaluation["baseline_metrics"] or evaluation["candidate_hashes"] != candidate["hashes"]
            or evaluation["baseline_hashes"] != baseline["hashes"]):
        raise ModelError("Unmatched plan, history, event, baseline or evidence references.")
    differences = resilience_deltas(baseline["metrics"], candidate["metrics"], "outage")
    index = contract["case"]["resilience_index"]
    score = resilience_score(candidate["metrics"]["zones"], index, contract["score_method"])["score"]
    before = resilience_score(baseline["metrics"]["zones"], index, contract["score_method"])["score"]
    if (differences != evaluation["metrics"] or row["metrics"] != outage_rows(evaluation, index)
            or (before, score, score - before) != tuple(row["score"][k] for k in ("baseline", "candidate", "delta"))):
        raise ModelError("Inconsistent metrics or score.")
    candidate_file = read_json(workspace_path(row["build"]["candidate_record"]))
    if candidate_file["candidate_id"] != run.candidate_id or candidate_file["plan"] != run.plan:
        raise ModelError("Wrong candidate record.")
    return candidate["hashes"]


def audit_batch(study_id):
    folder = study_path(study_id)
    require_visible_study(folder)
    with candidate_lock(folder, blocking=False):
        state = read_json(folder / "state.json")
        contract = read_json(folder / "contract.json")
        if "contract_digest" in state:
            actual = sha256(json.dumps(contract, sort_keys=True, allow_nan=False).encode()).hexdigest()
            if actual != state["contract_digest"]:
                raise ModelError("Study contract changed after freezing.")
        case = contract["case"]
        if (contract.get("measure_scope") != BUILDING or not case.get("zones") or case.get("annual")):
            raise ModelError("Audit requires a whole-building, zone-scored outage-only batch.")
        trace = event_summary(folder / "events.jsonl")
        base = state["baseline"]
        run = load_simulation_result(base["run"])
        baseline, location = evaluation_input(run, base["run"])
        if (run.role != "baseline" or location != base["metrics_record"] or not run.audit
                or not run.audit["grid_schedule_verified"] or run.audit["event_max_facility_electricity_j_per_interval"] != 0
                or run.settings["outage_date"] != case["outage_date"] or run.settings["start_hour"] != int(case["start_hour"])
                or run.settings.get("outage_hours", DEFAULT_OUTAGE_HOURS) != case.get("outage_hours", DEFAULT_OUTAGE_HOURS)
                or sorted(run.zones) != sorted(zone.upper() for zone in case["zones"])
                or baseline["baseline_sha256"] != contract["baseline_sha256"]
                or base["metrics"] != baseline["metrics"]["zones"]
                or tree_digest(folder / "baseline" / case["model_id"] / case["revision"]) != contract["baseline_sha256"]):
            raise ModelError("Baseline does not match the batch.")
        options = {option["id"]: option for option in contract["candidates"]}
        prior, seen, rows, issues = [], set(), [], []
        if len(options) != len(contract["candidates"]):
            issues.append("Duplicate frozen option IDs.")
        for row in state["rounds"]:
            key, number = row["option_id"], row["round"]
            if key not in options:
                issues.append(f"Round {number}: unknown option {key}")
            if key in seen and not row.get("replay_of"):
                issues.append(f"Round {number}: duplicate option {key}")
            if "run" in row or row["phase"] == "completed":
                seen.add(key)
            brief = {k: row[k] for k in ("round", "phase", "option_id", "measure_type", "parameter", "replay_of",
                                         "assessment_source", "planner_source", "submit_calls", "submission_key", "based_on", "evaluation", "metrics_record") if k in row}
            rows.append(brief)
            if row["phase"] != "completed":
                continue
            try:
                if contract.get("planner_evidence_version", 1) >= 4:
                    receipt = read_json(folder / "tests" / f"round-{number}.json")
                    if (receipt != design.registration(row, state["contract_digest"]) or
                            row["verification_result"] != design.verify(receipt, step=row)):
                        raise ModelError("Test or score verdict differs from registration.")
                brief["hashes"] = verify_round(row, options[key], baseline, location, contract, prior)
            except (KeyError, TypeError, OSError, ValueError) as error:
                issues.append(f"Round {number}: {error}")
            prior.append(row)
            brief["coverage"] = {k: v.get("target_count") for k, v in row.get("submitted_input", {}).items()}
            brief["diagnostics"] = [{k: item.get(k) for k in ("key", "variable", "status", "changed_hours")}
                                    for item in row.get("physical_evidence", {}).get("outputs", [])]
            brief["score_delta"] = row.get("score", {}).get("delta")
            brief["checks"] = row.get("verification_result") if contract.get("planner_evidence_version",1)>=4 else design.summarize_metrics(row)
            brief["degree_hours"] = {v["zone"]: v["candidate"] for v in row.get("metrics", [])
                                     if v["id"].endswith(".degree_hours_c_h")}
        if state["status"] == "completed" and len(prior) != state["max_rounds"]:
            remaining, deferred = decision_pool(contract, state["rounds"])
            if (len(prior) > state["max_rounds"] or state.get("stop_reason") != "declining_directions"
                    or remaining or not deferred):
                issues.append("Completed count differs from budget without a verified early stop.")
        return {"study_id": study_id, "status": state["status"], "budget": state["max_rounds"],
                "contract_sha256": fingerprint(folder / "contract.json"), "context_sha256": context_digest(contract, baseline),
                "date_series": date_series_digest(contract, baseline),
                "baseline_metrics": location, "completed": len(prior), "unique_completed": len({r["option_id"] for r in prior}),
                "measures": Counter(r["measure_type"] for r in prior), "remaining": sorted(options.keys() - seen),
                "next_option": state.get("next_hypothesis", {}).get("option_id"),
                "elapsed_s": (datetime.fromisoformat(trace["last_event"]) - datetime.fromisoformat(state["created_at"])).total_seconds(),
                "issues": issues, "rounds": rows,
                **({"stop_reason": state["stop_reason"]} if "stop_reason" in state else {}), **trace}


def thermal_rows(study_id, report):
    """Post-hoc event metrics from the same SQL. Never write these back to the planner."""
    folder = study_path(study_id)
    state = read_json(folder / "state.json")
    if (state["status"] != "completed" or report["issues"] or len(state["rounds"]) != len(report["rounds"])
            or report["contract_sha256"] != fingerprint(folder / "contract.json")):
        raise ModelError("Finish and verify the study before exporting thermal results.")
    steps = [state["baseline"], *(step for step in state["rounds"] if step["phase"] == "completed")]
    for step in steps:
        run = load_simulation_result(step["run"])
        record, path = evaluation_input(run, step["run"])
        t0, t1, t2 = run.outage_window()
        window = (t0 - timedelta(hours=24), t2)
        with open_outputs(run.artifact_paths()[0]) as db:
            air = {zone: values["air"] for zone, _, values in thermal_series(db, run.zones, window, index="air")}
            for zone, times, series in thermal_series(db, run.zones, window):
                row = {"study": study_id, "round": step.get("round", 0), "zone": zone,
                       "option": step.get("option_id", "baseline"), "measure": step.get("measure_type", "baseline"),
                       "value": step.get("parameter", {}).get("value"), "unit": step.get("parameter", {}).get("unit")}
                event_air = air[zone][(times >= t0) & (times < t1)]
                row.update(air_mean_c=float(event_air.mean()), air_peak_c=float(event_air.max()))
                for index, points in series.items():
                    metrics = main_metrics(times, points, THRESHOLDS[index], t0, t1, t2, 60, time_suffix="")
                    saved = record["metrics"]["zones"][zone].get(index)
                    if saved and any(metrics[key] != saved[key] for key in METRIC_NAMES):
                        raise ModelError(f"Recalculation disagrees with {path} for {zone} {index}.")
                    for key in (*METRIC_NAMES, "first_exceedance_status", "recovery_status", "re_exceeded_after_recovery"):
                        row[f"{index}_{key}"] = metrics[key]
                yield {**row, "metrics_record": path, "evaluation": step.get("evaluation")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("--thermal-csv", action="store_true",
                        help="Recompute SET and air temperatures from SQL for the completed study.")
    args = parser.parse_args()
    try:
        report = audit_batch(args.study_id)
        if args.thermal_csv:
            rows = list(thermal_rows(args.study_id, report))
            writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            return
    except BlockingIOError:
        parser.error("The batch driver is active. Retry after it releases the study.")
    except (KeyError, TypeError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    if report["issues"] or report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
