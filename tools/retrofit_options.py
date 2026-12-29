"""Compact discovery and verified construction without sending long object lists to the LLM."""
from datetime import date, timedelta
from . import nonempty
from ..energyplus.catalog import ModelError, get_model, local_path, read_json
from ..energyplus.roof_boards import LIBRARY
from ..energyplus.wall_boards import LIBRARY as WALL_LIBRARY
from ..energyplus.experiment_models import build_experiment_model
from ..energyplus.measures import implementation
from ..energyplus.inspection import workflow_info
from ..energyplus.run_results import OUTAGE_LENGTHS, outage_window
from ..energyplus.scenario_runs import LEAD_IN_DAYS
from ..research.outage_catalog import epw_dates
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
              "an outage. Roof and wall choices bundle material, thickness, R and estimated assembly U. This does not change a frozen study. Use build_registered_retrofit with one ID.", BASE)
CREATE = schema("build_registered_retrofit", "Save a hypothesis and build one whole-building option from discovery. "
                "Rechecks scope, model hash and scenario. Does not launch a simulation.", BUILD)


def resolve(values, *, only=None):
    if values["start_hour"] not in (0,12) or values["outage_hours"] not in OUTAGE_LENGTHS:
        raise ModelError("Use start 0/12 and duration 24/48/72/168 hours.")
    model = get_model(values["model_id"], values["revision"])
    try:
        day = date.fromisoformat(values["outage_date"]).isoformat()
    except ValueError as exc:
        raise ModelError("Invalid outage date.") from exc
    scenario = dict(scenario="outage", outage_date=day, start_hour=values["start_hour"], outage_hours=values["outage_hours"])
    weather_inputs = workflow_info(model)[1] if model.entry.suffix.lower()==".osw" else []
    epw = next((w["path"] for w in weather_inputs if w["kind"]=="weather" and w["status"]=="present"),None)
    if epw:
        weather = local_path(model.folder,epw)
        first, last = epw_dates(weather)
        start, _, end = outage_window(scenario)
        if first[:4] == last[:4] and ((start - timedelta(days=LEAD_IN_DAYS)).date().isoformat() < first
                or (end - timedelta(microseconds=1)).date().isoformat() > last):
            raise ModelError(f"Model weather {first} to {last} must cover 14 lead-in days, outage and 72 recovery hours.")
    digest = tree_digest(model.folder)
    options, status = discover(model, scenario, only=only) if only else discover(model, scenario)
    if tree_digest(model.folder) != digest:
        raise ModelError("Model changed during discovery.")
    return model, digest, options, status


def list_options(values):
    _, digest, options, status = resolve(values)
    result = dict(baseline_sha256=digest, capabilities=status, choices=planner_options(options))
    for part, library in (("roof", LIBRARY), ("wall", WALL_LIBRARY)):
        if any(o["type"] == part+"_insulation" and "board" in o["parameter"] for o in options):
            result[part+"_sources"] = read_json(library)["sources"]
    return result


SHADES = schema("list_exterior_shading",
                "Discover registered whole-building exterior shades and compare forms at fixed depth. "
                "Use an option_id with build_registered_retrofit. Check solar response and SET.", BASE)


def list_exterior_shading(values):
    _, digest, items, status = resolve(values, only="window_shading")
    result = dict(baseline_sha256=digest, availability=status[0], choices=[])
    if not items:
        return result
    group, = planner_options(items)
    comparisons = dict(fixed_form={}, fixed_depth_m={})
    for choice in group["choices"]:
        key = choice["candidate_id"]
        form = choice.get("shade", {}).get("id", "top")
        comparisons["fixed_form"].setdefault(form, []).append(key)
        comparisons["fixed_depth_m"].setdefault(str(choice["value"]), []).append(key)
        result["choices"].append(dict(option_id=key, **choice))
    return dict(result, target=group["target"], parameter=group["parameter"], comparisons=comparisons,
                controls="Use matched sunlit fraction, solar transmission and SET. All exterior shade trials "
                         "require paired PixelCounting 512 with graphics support. Depth is total projection. Resize corresponding plates and retain unselected shading.")


VENTILATION = schema("list_ventilation_strategies",
                     "List whole-building outage ventilation policies. On R6 only inner glass doors vary. "
                     "Use one option_id with build_registered_retrofit.", BASE)


def list_ventilation_strategies(values):
    _, digest, items, status = resolve(values, only="natural_ventilation")
    result = dict(baseline_sha256=digest, availability=status[0], choices=[])
    if items:
        group, = planner_options(items)
        result.update(target=group["target"], parameter=group["parameter"],
                      choices=[dict(option_id=c["candidate_id"], **c) for c in group["choices"]])
        if "strategy" in items[0]["parameter"]:
            rows = group["target"]
            rates = {(r["base_m3_s"], r["extra_m3_s"]) for r in items[0]["target"]["members"]}
            result.update(flow_pairs_m3_s=[dict(closed=a, open=a+b) for a,b in sorted(rates)],
                          controls=rows["basis"], evidence="Check bidirectional mixing, sensible and latent energy, SET.")
    return result


ROOFS = schema("list_roof_assemblies",
               "Return permitted whole-roof replacement packages, matched comparison IDs and sources. "
               "Select one option_id for build_registered_retrofit. No simulation or free numeric inputs.", BASE)


WALLS = schema("list_wall_assemblies",
               "List research-only exterior wall insulation additions, without construction approval. Compare board IDs at fixed "
               "thickness or material. Use build_registered_retrofit to build a selected ID.", BASE)


def list_wall_assemblies(values):
    return _assemblies(values, "wall_insulation", WALL_LIBRARY)


def list_roof_assemblies(values):
    return _assemblies(values, "roof_insulation", LIBRARY)


def _assemblies(values, kind, library):
    _, digest, options, status = resolve(values, only=kind)
    items = [o for o in options if o["type"] == kind and "board" in o["parameter"]]
    availability = next(r for r in status if r["type"] == kind)
    result = dict(baseline_sha256=digest, availability=availability, choices=[])
    if not items:
        return result
    group, = planner_options(items)
    comparisons = {"fixed_material": {}, "fixed_thickness_mm": {}}
    for choice in group["choices"]:
        key = choice["candidate_id"]
        board = choice["board"]
        comparisons["fixed_material"].setdefault(board["material_id"], []).append(key)
        comparisons["fixed_thickness_mm"].setdefault(str(board["thickness_mm"]), []).append(key)
        result["choices"].append(dict(option_id=key, **choice))
    layer = items[0]["target"]["members"][0]
    if kind == "wall_insulation":
        result.update(original_layers=layer["original_layers"], added_at_index=layer["layer_index"])
    else:
        result["original_layer"] = dict(name=layer["material"], thickness_mm=layer["thickness_m"]*1000,
                                        conductivity_w_mk=layer["conductivity_w_mk"],
                                        r_m2k_w=layer["thickness_m"]/layer["conductivity_w_mk"])
    return dict(result, target=group["target"],
                parameter=group["parameter"], comparisons=comparisons,
                sources=read_json(library)["sources"],
                controls="Use one unchanged baseline. Compare signed inner-face conduction and SET. "
                         "Material contrasts change density and heat capacity as well as conductivity.")


def build_registered(values):
    part = values["option_id"].partition("-")[0]
    kinds = {"shade": "window_shading", "door": "natural_ventilation", "roof": "roof_insulation", "wall": "wall_insulation"}
    model, digest, options, _ = resolve(values, only=kinds[part]) if part in kinds else resolve(values)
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
