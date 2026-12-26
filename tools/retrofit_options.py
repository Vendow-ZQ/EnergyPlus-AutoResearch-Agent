"""Compact discovery and verified construction without sending long object lists to the LLM."""
from datetime import date
from . import nonempty
from ..energyplus.catalog import ModelError, get_model
from ..energyplus.experiment_models import build_experiment_model
from ..energyplus.measures import implementation
from ..energyplus.run_results import OUTAGE_LENGTHS
from ..energyplus.retrofit_plans import record_retrofit_plan
from ..research.design_space import discover
from ..research.retrofit_options import planner_options
from ..workspace import tree_digest

BASE = {"model_id": nonempty("Registered model ID"), "revision": nonempty("Exact revision"),
        "outage_date": nonempty("YYYY-MM-DD"), "start_hour": {"type":"integer","minimum":0,"maximum":23},
        "outage_hours":{"type":"integer","minimum":1,"maximum":8760}}
BUILD = {**BASE, "option_id":nonempty("Approved whole-building ID from list_retrofit_options"),
         "baseline_sha256":nonempty("Digest from the same discovery result"),
         "plan_id":nonempty("Unique plan ID"), "hypothesis":nonempty("Falsifiable SET prediction"),
         "reason":nonempty("Evidence supporting this test")}


def schema(name, description, fields):
    return {"name": name, "description": description, "parameters":{
        "type":"object", "properties":fields, "required":list(fields), "additionalProperties":False}}


LIST = schema("list_retrofit_options", "Discover whole-building single measures, approved values, IDs and gaps for "
              "an outage. This does not change a frozen study. Use build_registered_retrofit with one ID.", BASE)
CREATE = schema("build_registered_retrofit", "Save a hypothesis and build one whole-building option from discovery. "
                "Rechecks scope, model hash and scenario. Does not launch a simulation.", BUILD)


def resolve(values):
    if values["start_hour"] not in (0,12) or values["outage_hours"] not in OUTAGE_LENGTHS:
        raise ModelError("Use start 0/12 and duration 24/48/72/168 hours.")
    model = get_model(values["model_id"], values["revision"])
    try:
        day = date.fromisoformat(values["outage_date"]).isoformat()
    except ValueError as exc:
        raise ModelError("Invalid outage date.") from exc
    scenario = dict(scenario="outage", outage_date=day, start_hour=values["start_hour"], outage_hours=values["outage_hours"])
    digest = tree_digest(model.folder)
    options, status = discover(model, scenario)
    if tree_digest(model.folder) != digest:
        raise ModelError("Model changed during discovery.")
    return model, digest, options, status


def list_options(values):
    _, digest, options, status = resolve(values)
    return dict(baseline_sha256=digest, capabilities=status, choices=planner_options(options))


def build_registered(values):
    model, digest, options, _ = resolve(values)
    item = next((o for o in options if o["id"] == values["option_id"]), None)
    if digest != values["baseline_sha256"] or not item:
        raise ModelError("Stale baseline or unauthorized option. Run list_retrofit_options again.")
    identity = {k:values[k] for k in ("model_id", "revision", "plan_id")}
    impl = implementation(item["type"])
    change, evidence, check = impl.describe(item)
    plan = dict(objective=values["hypothesis"], candidate=item,
                scenario={k:values[k] for k in ("outage_date","start_hour","outage_hours")},
                measures=[dict(title=impl.labels[0], target=item["target"]["name"], change=change,
                               rationale=values["reason"], verification=check, evidence=evidence)])
    saved = record_retrofit_plan(dict(**identity, action="save", plan=plan), baseline_model=model)
    result = build_experiment_model(dict(**identity, measure_numbers=[1], measure=item), baseline_model=model,
                                    expected_baseline=digest)
    return {k:result[k] for k in ("status","candidate_id","candidate_record","entry")} | {
        "plan":saved["record_path"], "coverage":item["target"]["count"], "parameter":item["parameter"],
        "verification":result["verification"]["level"]}


DESIGN = schema("plan_retrofit_experiments",
                "Propose a separate DOE using frozen whole-building levels. No simulation or change to a batch. "
                "Use factorial for small grids, lhs for projected strata or random for comparison. "
                "Includes unchanged levels. Review_required combinations are not executable.", {
                    "study_id": nonempty("SET outage study ID"),
                    "factors": {"type":"array", "items":nonempty("Frozen measure type"), "minItems":1, "maxItems":12},
                    "method":{"type":"string", "enum":["factorial","lhs","random"]},
                    "budget":{"type":"integer","minimum":1,"maximum":128},
                    "seed":{"type":"integer","minimum":0,"maximum":2147483647}})
