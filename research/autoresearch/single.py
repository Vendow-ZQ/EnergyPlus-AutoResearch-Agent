"""One registered whole-building OpenStudio operation, without a selection loop."""
from time import monotonic
from uuid import uuid4

from ...energyplus.catalog import ModelError
from ...energyplus.experiment_models import build_experiment_model
from ...energyplus.measure_evidence import verify_submitted
from ...energyplus.measures import implementation
from ...energyplus.retrofit_plans import record_retrofit_plan
from ...energyplus.run_results import load_simulation_result
from ...energyplus.run_state import wait_for_job
from ...energyplus.scenario_runs import run_scenario
from ...metrics.measure_verification import measure_diagnostics
from ...workspace import display_path, fingerprint
from .. import physics_matrix
from ..outage_study import OutageDriver


def single(source, control, option, cancel_file):
    physics_matrix.check_stop(cancel_file)
    driver = OutageDriver(source)
    baseline = driver.state["baseline"]
    key = "worker-" + uuid4().hex
    identity = dict(model_id=driver.settings.model_id, revision=driver.settings.revision, plan_id=key)
    change, references, _ = implementation(option["type"]).describe(option)
    plan = dict(objective="SET", candidate=option,
                experiment_evidence=dict(baseline_metrics=baseline["metrics_record"]),
                measures=[dict(title=option["id"], target=option["target"]["name"], change=change,
                               rationale="Locked design", verification="Submitted IDF and SQL", evidence=references)])
    record_retrofit_plan(dict(identity, action="save", plan=plan), baseline_model=driver.baseline)
    build = build_experiment_model(dict(identity, measure=option, measure_numbers=[1], candidate_id=key),
                                   baseline_model=driver.baseline, cancel_file=cancel_file, frozen_option=option,
                                   expected_baseline=driver.frozen["baseline_sha256"])
    ref = dict(candidate_id=key, run_id=key)
    started = monotonic()
    result = run_scenario(driver.simulation_params(ref), cancel_file=cancel_file)
    if any(result[k] != v for k, v in ref.items()):
        raise ModelError("单项作业与契约不匹配。")
    wait_for_job(load_simulation_result(ref).job_folder)
    physics_matrix.check_stop(cancel_file)
    run = load_simulation_result(ref)
    sql, idf = run.artifact_paths()
    if run.comparison_settings != control.comparison_settings or run.baseline_sha256 != control.baseline_sha256:
        raise ModelError("单项工况或基准不匹配。")
    submitted = verify_submitted(driver.baseline, option, key, build["verification"], baseline["run"], ref)
    evidence = measure_diagnostics(baseline["run"], ref, option)
    results = physics_matrix.measure(sql.parent, run, driver.frozen)
    inputs = {"in.idf": fingerprint(idf), "epw": run.settings["weather_sha256"], "solver": run.settings["solver_sha256"]}
    outputs = {f: fingerprint(sql.parent/f) for f in ("in.idf", "eplusout.sql", "eplusout.err", "eplusout.end")}
    return dict(options=[option["id"]], inputs=inputs, outputs=outputs, cache_hit=False,
                coverage={option["type"]: option["target"]["count"]}, folder=display_path(sql.parent),
                elapsed_s=monotonic()-started, submitted=submitted, physical_evidence=evidence, **results)
