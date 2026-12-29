"""Build one specified registered measure and reproduce the B518 outage comparison."""

import argparse
import json

from agent.energyplus.catalog import get_model, read_json
from agent.energyplus.run_state import experiment_folder
from agent.research.baselines import baseline_conditions
from agent.energyplus.experiment_models import build_experiment_model
from agent.energyplus.inspection import input_path
from agent.energyplus.measures import implementation
from agent.energyplus.retrofit_plans import find_saved_plan, record_retrofit_plan
from agent.energyplus.scenario_runs import run_scenario
from agent.metrics.measure_verification import measure_diagnostics
from agent.tests.integration.verify_taoyuan_roof import CASE, MODEL, artifacts, call
from agent.workspace import atomic_text, candidate_path, display_path


# Keep the measurement requests identical across both sides, including for retrospective checks.
OUTPUTS = [
    ["Window_F05_B518", "Surface Window Transmitted Solar Radiation Rate"],
    ["Window_F05_B518", "Surface Outside Face Sunlit Fraction"],
    ["Surface 814", "Surface Outside Face Temperature"],
    ["Surface 814", "Surface Inside Face Conduction Heat Transfer Rate per Area"],
    ["Surface 811", "Surface Inside Face Conduction Heat Transfer Rate per Area"],
    ["TZ_F05_B518", "Zone Ventilation Current Density Volume Flow Rate"],
    ["TZ_F05_B518", "Zone Ventilation Current Density Air Change Rate"],
    ["B518 Window Open AC Off", "Schedule Value"],
    ["B518 Remote Cooling Setpoint", "Schedule Value"],
    ["*", "B518 Sensible Cooling Rate"],
]


def submit(*, outputs=OUTPUTS, **values):
    receipt = run_scenario(dict(CASE, action="submit", diagnostic_outputs=outputs, **values))
    return {"candidate_id": receipt["candidate_id"], "run_id": receipt["run_id"]}


def verify(kind: str, target: str, value: float, candidate_id: str, baseline_id: str, *, revision=None, whole=False,
           product_id=None, run_id="outage", timeout_seconds=1800):
    registration = {**MODEL, "revision": revision or MODEL["revision"]}
    model = get_model(**registration)
    measure = implementation(kind)
    options = measure.whole_building_options(model) if whole else measure.options(model, None, CASE["zones"])
    matches = [o for o in options if o["target"]["name"] == target and o["parameter"]["value"] == value
               and (product_id is None or o["parameter"].get("product", {}).get("id") == product_id or o["id"] == product_id)]
    if len(matches) != 1:
        raise ValueError("Select one matching option. For shared values specify --product-id.")
    item = matches[0]
    identity = {**registration, "plan_id": candidate_id}
    change, evidence, hypothesis = measure.describe(item)
    if find_saved_plan(**identity) is None:
        record_retrofit_plan({**identity, "action": "save", "plan": {"objective": hypothesis, "candidate": item,
            "measures": [{"title": measure.labels[0], "target": target, "change": change, "rationale": hypothesis,
                          "verification": "回读并比较同一断电工况的物理输出与 SET", "evidence": evidence}]}},
            baseline_model=model)
    request = {**identity, "candidate_id": candidate_id, "measure_numbers": [1], "measure": item}
    built = build_experiment_model(request, baseline_model=model)
    outputs = OUTPUTS
    if kind == "wall_insulation" and "board" in item["parameter"]:
        from agent.energyplus.measures import diagnostic_outputs
        outputs = diagnostic_outputs([item], CASE["zones"])
    elif revision:
        from agent.energyplus import roof_pv, timed_cooling
        outputs = [*OUTPUTS, [timed_cooling.SETPOINT, "Schedule Value"], [timed_cooling.AC, "Schedule Value"],
                   *map(list, roof_pv.diagnostics(item if kind == "roof_pv" else None))]
    elif kind == "roof_pv":
        outputs = [*OUTPUTS, *map(list, measure.diagnostics(item))]
    baseline = submit(**registration, run_id=baseline_id, outputs=outputs, timeout_seconds=timeout_seconds)
    if kind == "wall_insulation" and "board" in item["parameter"]:
        stored = read_json(experiment_folder(baseline["candidate_id"], baseline_id) / "experiment.json")
        expected = baseline_conditions(model, dict(CASE, diagnostic_outputs=outputs))
        changed = [key for key, value in expected.items() if stored.get(key) != value]
        if changed:
            raise ValueError(f"Baseline mismatch before candidate submission: {changed}. Use a new --baseline-id.")
    candidate = submit(candidate_id=candidate_id, run_id=run_id, outputs=outputs, timeout_seconds=timeout_seconds)
    print(json.dumps({"built": built["candidate_record"], "baseline": baseline, "candidate": candidate}), flush=True)
    before, _, before_idf = artifacts(baseline)
    after, _, after_idf = artifacts(candidate)
    prepared = measure.prepare(model, item, legacy=False)
    receipt = built["verification"]["measures"][kind]
    folder = candidate_path(candidate_id)
    seed = input_path(model, "source")[0].relative_to(model.folder)
    read_back = {"osm": measure.verify(folder / "baseline" / seed, folder / "model" / seed, prepared, receipt),
                 "actual_idf": measure.verify(before_idf, after_idf, prepared, receipt)}
    baseline = {**baseline, "metrics_id": "set-resilience"}
    candidate = {**candidate, "metrics_id": "set-resilience"}
    call("compute_experiment_metrics", **baseline, action="compute")
    call("compute_experiment_metrics", **candidate, action="compute")
    review = call("evaluate_retrofit", baseline=baseline, candidate=candidate)
    proof = measure_diagnostics(baseline, candidate, item)
    report = {"scope": "Taoyuan B518 2026-08-09, 24 h outage", "candidate": item, "model_record": built["candidate_record"],
              "baseline_result": before.state["result"], "candidate_result": after.state["result"],
              "audit": after.audit, "read_back": read_back, "physics": proof,
              "evaluation": review["evaluation_record"], "SET": review["metrics"][CASE["zones"][0]]["SET"]}
    artifact = after.job_folder / "measure-acceptance-set.json"
    atomic_text(artifact, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(display_path(artifact), flush=True)
    if any(row["status"] != "measured" for row in proof["outputs"]):
        raise RuntimeError(f"One or more diagnostics unavailable. See {display_path(artifact)}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind")
    parser.add_argument("target")
    parser.add_argument("value", type=float)
    parser.add_argument("candidate_id")
    parser.add_argument("--baseline-id", default="b518-retrofit-physics-01")
    parser.add_argument("--revision")
    parser.add_argument("--whole", action="store_true")
    parser.add_argument("--product-id")
    parser.add_argument("--run-id", default="outage", help="Use a new ID to retain a previous failed attempt.")
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    args = parser.parse_args()
    if not 1 <= args.timeout_seconds <= 7200:
        parser.error("Timeout must be in [1,7200].")
    verify(args.kind, args.target, args.value, args.candidate_id, args.baseline_id, revision=args.revision, whole=args.whole,
           product_id=args.product_id, run_id=args.run_id, timeout_seconds=args.timeout_seconds)


if __name__ == "__main__":
    main()
