"""Scenario-specific dorm opening policy, replacing rather than stacking B518 flow."""
from datetime import date, timedelta
import re

from . import inner_balcony, door_controls
from .catalog import retrofit_profile
from .building_scope import building_options, describe_group
from .catalog import ModelError, read_json
from .envelope import approved_revision, field, surface_bindings, unchanged_bindings
from .glazing import building_windows
from .inspection import input_path, read_input
from .openstudio_edit import edit_seed
from .schedule_readback import schedule_profiles
from .taoyuan_controls import CONFIG, EVENT

EVENT_SCHEDULE = "Dorm opening event"
OTHER = "Original window outside event"


def member_baseline(row):
    return row["baseline_gate"]


def options(model):
    if retrofit_profile(model) in {"taoyuan_20261227_r6", "taoyuan_20261227_r7"}:
        yield from door_controls.options(model)
        return
    if inner_balcony.registered(model):
        yield from inner_balcony.options(model)
        return
    config = read_json(CONFIG)
    if not approved_revision(model, config) or model.folder.name not in config["compatible_revisions"]:
        return
    source = input_path(model, "source")[0]
    objects = read_input(source)["objects"]
    index = {o["id"]: o for o in objects}
    vents = [o for o in objects if o["type"] == "OS:ZoneVentilation:DesignFlowRate"]
    if (len(vents) != 1 or vents[0]["name"] != config["ventilation"]
            or field(vents[0], "airchangesperhour")["value"] != .6
            or field(vents[0], "schedulename")["value"] != config["window_schedule"]):
        return
    members = []
    for row in building_windows(model):
        zone = row["zone"]
        if not re.fullmatch(r"TZ_F\d+_B\d+", zone):
            continue
        if field(index[row["object_id"]], "subsurfacetype")["value"] != "OperableWindow":
            return
        members.append({**row, "diagnostic_key": zone, "vent": "Opening "+zone, "ach": .6,
                        "baseline_gate": None})
    if len(members) != 130 or len({m["zone"] for m in members}) != len(members):
        return
    # Baseline has no uniform control. Store absence explicitly, never invent a numeric gate.
    for item in building_options("natural_ventilation", "全楼宿舍断电开窗（0.6 ACH 假设）", members,
                                 "minimum_indoor_minus_outdoor_temperature",
                                 config["minimum_temperature_differences_c"], member_baseline, "°C"):
        item["target"].update(required_scenario=EVENT, basis="130 dorms, 0.6 ACH proxy; replaces B518 during outage only")
        yield item


def prepare(model, item):
    # Pre-v1 R6 contracts keep their original fixed-day schedule and IDs.
    old = (item["parameter"]["name"] == "inner_door_policy" and "strategy" not in item["parameter"]
           and inner_balcony.registered(model))
    permitted = inner_balcony.options(model) if old else options(model)
    if not any(all(opt[k] == item[k] for k in ("id", "target", "parameter")) for opt in permitted):
        raise ModelError("Invalid whole-dorm opening policy.")
    if "strategy" in item["parameter"]:
        return door_controls.prepare(item)
    if item["parameter"]["name"] == "inner_door_policy":
        return inner_balcony.prepare(item)
    return dict(members=item["target"]["members"], day=EVENT["outage_date"], old=read_json(CONFIG)["window_schedule"],
                event=EVENT_SCHEDULE, other=OTHER, value=item["parameter"]["value"])


def apply(seed, prepared):
    if "strategy" in prepared:
        return edit_seed(seed, "door_controls.rb", prepared)
    if "schedule" in prepared:
        return edit_seed(seed, "inner_door.rb", prepared)
    return edit_seed(seed, "dorm_ventilation.rb", prepared)


def verify(before, after, prepared, receipt):
    if "strategy" in prepared:
        return door_controls.verify(before, after, prepared, receipt)
    if "schedule" in prepared:
        return inner_balcony.verify(before, after, prepared, receipt)
    osm = after.suffix.lower() == ".osm"
    kind = ("OS:" if osm else "") + "ZoneVentilation:DesignFlowRate"
    vents = {o["name"]: o for o in read_input(after)["objects"] if o["type"] == kind}
    previous = read_json(CONFIG)["ventilation"]
    members = prepared["members"]
    if (set(vents) != {previous, *(r["vent"] for r in members)}
            or field(vents[previous], "schedulename")["value"] != OTHER):
        raise ModelError("Original ventilation was not isolated.")
    for r in members:
        obj = vents[r["vent"]]
        zone = receipt["bindings"][r["vent"]] if osm else field(obj, "zoneorzonelistorspaceorspacelistname").get("value")
        expected = dict(ventilationtype="Natural", schedulename=EVENT_SCHEDULE, airchangesperhour=r["ach"],
                        designflowratecalculationmethod="AirChanges/Hour", deltatemperature=prepared["value"])
        if zone != r["zone"] or any(field(obj, k).get("value") != v for k, v in expected.items()):
            raise ModelError(f"Wrong ventilation binding or flow for {r['zone']}.")
    for offset in (-1, 0, 1):
        day = date.fromisoformat(prepared["day"]) + timedelta(days=offset)
        prior = schedule_profiles(before, [prepared["old"]], day)[prepared["old"]]
        profiles = schedule_profiles(after, [OTHER, EVENT_SCHEDULE], day)
        if profiles[OTHER] != (prior if offset else [0]*1440) or set(profiles[EVENT_SCHEDULE]) != {int(offset == 0)}:
            raise ModelError("Dorm event schedule mismatch.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    return dict(target_count=len(members), value=prepared["value"], ach=.6, date=prepared["day"])


def describe(item):
    if item["parameter"]["name"] == "inner_door_policy":
        return inner_balcony.describe(item)
    return describe_group(item, f"断电日全楼宿舍按室内外温差 ≥ {item['parameter']['value']}°C 开窗，0.6 ACH 代理。",
                          "可开启窗和宿舍一一对应，走廊独立通风不变。", "检查实际流量、时段和 SET，不推断实测开窗行为。")
