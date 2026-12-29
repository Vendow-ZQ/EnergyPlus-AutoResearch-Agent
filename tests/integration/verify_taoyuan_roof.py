"""Run the 30 → 75 mm B518 roof acceptance case or verify existing artifacts."""

import argparse
import json

from agent.energyplus.catalog import get_model
from agent.energyplus.experiment_models import build_experiment_model
from agent.energyplus.inspection import input_path
from agent.energyplus.retrofit_plans import find_saved_plan
from agent.energyplus.roof_insulation import approved_roofs, verify_roof_insulation
from agent.energyplus.run_results import load_simulation_result
from agent.energyplus.run_state import wait_for_job
from agent.research.baselines import baseline_conditions, reuse_baseline
from agent.tools.registry import execute_tool
from agent.workspace import candidate_path, tree_digest


MODEL = {"model_id": "taoyuan_11a_b_l0", "revision": "taoyuan_20261124_105137"}
CASE = {"scenario": "outage", "outage_date": "2026-08-09", "start_hour": "00",
        "zones": ["TZ_F05_B518"], "timeout_seconds": 1800}
FIELDS = ("degree_hours_c_h", "time_to_first_exceedance_h", "exceedance_duration_h", "recovery_time_h", "peak_index_c")


def call(tool: str, **values) -> dict:
    result = execute_tool(tool, json.dumps(values))
    if "error" in result:
        raise RuntimeError(f"{tool}: {result['error']}")
    return result


def submit(**values) -> dict:
    receipt = call("run_experiment_simulation", **CASE, **values, action="submit")
    return {"candidate_id": receipt["candidate_id"], "run_id": receipt["run_id"]}


def artifacts(reference: dict) -> tuple:
    run = load_simulation_result(reference)
    wait_for_job(run.job_folder)
    run = load_simulation_result(reference)
    return run, *run.artifact_paths()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-id", default="roof-b518-acceptance")
    args = parser.parse_args()
    model = get_model(**MODEL)
    roof = next(item for item in approved_roofs(model, CASE["zones"]) if item["name"] == "Surface 814")
    thickness = 0.075
    identity = {**MODEL, "plan_id": args.candidate_id}
    # Reuse the named plan when inspecting a previous acceptance run.
    if find_saved_plan(**identity) is None:
        call("record_retrofit_plan", **identity, action="save", plan={"objective": "B518 断电屋面试验",
             "measures": [{"title": "屋面保温", "target": roof["name"], "change": "厚度从 30 mm 增至 75 mm",
                           "rationale": "减少屋面导热", "verification": "同一断电工况比较 SET",
                           "evidence": [{"view": "source", "object_id": roof["object_id"],
                                         "observation": "目标屋面与 B518 热区直接相连"}]}]})
    # Historical single-surface fixture, intentionally unavailable to chat planners.
    built = build_experiment_model({**identity, "candidate_id": args.candidate_id, "measure_numbers": [1],
                                    "roof_insulation": {"surface_id": roof["object_id"], "thickness_m": thickness}})
    baseline, _ = reuse_baseline(model, tree_digest(model.folder), baseline_conditions(model, CASE), {})
    if baseline is None:
        baseline = submit(**MODEL, run_id=f"{args.candidate_id}-baseline")
    candidate = submit(candidate_id=args.candidate_id, run_id="outage")
    print(json.dumps({"candidate_record": built["candidate_record"], "baseline": baseline,
                      "candidate": candidate}, ensure_ascii=False), flush=True)
    before, _, before_idf = artifacts(baseline)
    after, _, after_idf = artifacts(candidate)
    receipt = built["verification"]["roof_insulation"]
    seed = input_path(model, "source")[0].relative_to(model.folder)
    folder = candidate_path(args.candidate_id)
    isolation = {
        "osm": verify_roof_insulation(folder / "baseline" / seed, folder / "model" / seed, roof, thickness, receipt),
        "idf": verify_roof_insulation(before_idf, after_idf, roof, thickness, receipt),
    }
    baseline = {**baseline, "metrics_id": "set-resilience"}
    candidate = {**candidate, "metrics_id": "set-resilience"}
    call("compute_experiment_metrics", **baseline, action="compute")
    call("compute_experiment_metrics", **candidate, action="compute")
    review = call("evaluate_retrofit", baseline=baseline, candidate=candidate)
    metrics = review["metrics"][CASE["zones"][0]]
    report = {key: metrics["SET"][key] for key in FIELDS}
    print(json.dumps({"audit": after.audit, "isolation": isolation, "baseline_result": before.state["result"],
                      "candidate_result": after.state["result"], "evaluation": review["evaluation_record"],
                      "SET": report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
