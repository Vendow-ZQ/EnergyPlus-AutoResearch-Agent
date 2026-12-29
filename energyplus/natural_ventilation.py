"""Add a temperature-difference gate to B518's scheduled operable-window flow."""

from . import dorm_ventilation
from .building_scope import grouped
from .catalog import ModelError, read_json
from .envelope import approved_revision, field, surface_bindings, unchanged_bindings
from .glazing import selectable_windows
from .inspection import field_key, input_path, read_input
from .measure_options import candidate
from .openstudio_edit import edit_seed
from .taoyuan_controls import CONFIG


ACH = "Zone Ventilation Current Density Air Change Rate"
FLOW = "Zone Ventilation Current Density Volume Flow Rate"


def study_options(model, windows, zones):
    config = read_json(CONFIG)
    if not approved_revision(model, config):
        return
    window = next((win for win in (selectable_windows(model) if windows is None else windows)
                   if win["name"] == config["window"] and win["zone"] == config["zone"]), None)
    if not window or (zones is not None and config["zone"] not in zones):
        return
    seed, _ = input_path(model, "source")
    objects = read_input(seed)["objects"]
    opening = next((obj for obj in objects if obj["id"] == window["object_id"]), {})
    if field(opening, "subsurfacetype").get("value") != "OperableWindow":
        return
    vents = [obj for obj in objects if obj["type"] == "OS:ZoneVentilation:DesignFlowRate" and obj["name"] == config["ventilation"]]
    if len(vents) != 1:
        return
    vent = vents[0]
    if (field(vent, "ventilationtype").get("value") != "Natural"
            or field(vent, "schedulename").get("value") != config["window_schedule"]
            or field(vent, "deltatemperatureschedulename").get("value") is not None):
        return
    target = {"object_id": vent["id"], "name": vent["name"], "zone": window["zone"],
              "opening": window["name"], "opening_id": window["object_id"], "schedule": config["window_schedule"],
              "flow_ach": field(vent, "airchangesperhour")["value"],
              "basis": "Existing B518 scheduled 0.6 ACH equivalent airflow proxy; a temperature gate is added. Sash airflow is unmeasured."}
    baseline = field(vent, "deltatemperature")["value"]
    for value in config["minimum_temperature_differences_c"]:
        yield candidate("natural_ventilation", target, "minimum_indoor_minus_outdoor_temperature", value, baseline, "°C")


def prepare(model, item, *, legacy):
    if grouped(item):
        return dorm_ventilation.prepare(model, item)
    return {**item["target"], "value": item["parameter"]["value"], "baseline": item["parameter"]["baseline"]}


def apply(seed, prepared):
    if "members" in prepared:
        return dorm_ventilation.apply(seed, prepared)
    return edit_seed(seed, "control_window_ventilation.rb", prepared)


def verify(before, after, prepared, receipt):
    if "members" in prepared:
        return dorm_ventilation.verify(before, after, prepared, receipt)
    osm = after.suffix.casefold() == ".osm"
    prefix = "OS:" if osm else ""
    def inputs(path):
        objects = read_input(path)["objects"]
        vents = {obj["name"]: {field_key(row["field"]): row["value"] for row in obj["fields"]}
                 for obj in objects if obj["type"] == f"{prefix}ZoneVentilation:DesignFlowRate"}
        schedule = {(obj["type"], obj["name"]): [row["value"] for row in obj["fields"]] for obj in objects
                    if obj["type"].startswith(f"{prefix}Schedule:")}
        return vents, schedule
    original, old_schedule = inputs(before)
    modified, new_schedule = inputs(after)
    key, value = receipt["ventilation"], prepared["value"]
    prior = original.get(key, {})
    if (key != prepared["name"] or prior.get("deltatemperature") != prepared["baseline"]
            or prior.get("schedulename") != prepared["schedule"] or prior.get("airchangesperhour") != prepared["flow_ach"]
            or (not osm and prior.get("zoneorzonelistorspaceorspacelistname") != prepared["zone"])
            or modified != {**original, key: {**prior, "deltatemperature": value}} or old_schedule != new_schedule):
        raise ModelError("The ventilation flow, zone, schedule or temperature gate differs from the approved design.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    return {"value": value, "opening": prepared["opening"], "scheduled_flow_ach": prepared["flow_ach"],
            "window_schedule": prepared["schedule"], "zone": prepared["zone"]}


def describe(item):
    if grouped(item):
        return dorm_ventilation.describe(item)
    target, parameter = item["target"], item["parameter"]
    return (f"维持可开窗日程，只有室内比室外高至少 {parameter['value']:g}°C 时，允许模型中的自然通风。",
            [{"view": "source", "object_id": target["opening_id"], "observation": "模型中的 B518 可开启外窗。"},
             {"view": "source", "object_id": target["object_id"], "observation": target["basis"]}],
            "检验温差控制改变实际通风时段和通风量后，断电热暴露如何变化。")


def diagnostics(item):
    if item["parameter"]["name"] == "inner_door_policy":
        if "strategy" in item["parameter"]:
            from .door_controls import diagnostics as door_diagnostics
            return door_diagnostics(item["target"]["members"])
        from .inner_balcony import MIXING
        return [(r["zone"], MIXING) for r in item["target"]["members"]]
    if grouped(item):
        return [(r["zone"], v) for r in item["target"]["members"] for v in (ACH, FLOW)]
    target = item["target"]
    return [(target["zone"], ACH), (target["zone"], FLOW), (target["schedule"], "Schedule Value")]
