"""Grid-tied, electrically decoupled PV with an outage disconnect."""

from datetime import date, timedelta
from math import isclose

from .building_scope import building_options, describe_group, grouped
from .catalog import ModelError, read_json
from .envelope import field, opaque_targets, surface_bindings, surface_inventory, surface_zone, unchanged_bindings
from .inspection import field_key, input_path, read_input
from .measure_options import candidate
from .openstudio_edit import edit_seed
from .roof_insulation import building_roofs
from .schedule_readback import schedule_profiles
from .taoyuan_controls import CONFIG, EVENT


GENERATOR = "B518 Roof PV Generator"
INVERTER = "B518 Roof PV Inverter"
DC = "Generator Produced DC Electricity Rate"
AC = "Inverter AC Output Electricity Rate"


def study_options(model, windows, zones):
    config = read_json(CONFIG)
    for target, _, objects in opaque_targets(model, zones, config, "RoofCeiling", "L1 Flat Concrete Roof Proxy"):
        if (target["name"] != "Surface 814" or target["zone"] != config["zone"]
                or any(obj["type"].startswith(("OS:Generator:Photovoltaic", "OS:ElectricLoadCenter:Distribution"))
                       for obj in objects)):
            continue
        target.update(required_scenario=EVENT, generator=GENERATOR, performance="B518 Roof PV Efficiency",
                      distribution="B518 Roof PV Center", inverter=INVERTER, schedule="B518 PV Grid Availability",
                      module_efficiency=0.20, inverter_efficiency=0.96,
                      basis="Grid-tied, decoupled Simple PV proxy. Coverage is active cell area divided by roof area. "
                            "Assumed efficiencies for a sensitivity case, with no storage or island supply.")
        for fraction in (0.3, 0.5):
            yield candidate("roof_pv", target, "active_roof_fraction", fraction, 0.0, "1")


def member_baseline(row):
    return 0.0


def whole_building_options(model):
    if model.folder.name != "taoyuan_20261217_031115":
        return
    roofs = building_roofs(model)
    if not roofs:
        return
    source, _ = input_path(model, "source")
    if any(obj["type"].startswith(("OS:Generator:", "OS:ElectricLoadCenter:"))
           for obj in read_input(source)["objects"]):
        return
    members = []
    for roof in roofs:
        member = {key: roof[key] for key in ("name", "object_id", "space", "zone", "construction")}
        member.update(generator="Roof PV Generator " + roof["name"], performance="Roof PV Efficiency " + roof["name"])
        members.append(member)
    for item in building_options("roof_pv", "全楼外露屋面", members, "active_roof_fraction",
                                 (0.3, 0.5), member_baseline, "1"):
        item["target"].update(required_scenario=EVENT, distribution="Whole Roof PV Center",
                              inverter="Whole Roof PV Inverter", schedule="Whole Roof PV Grid Availability",
                              module_efficiency=0.20, inverter_efficiency=0.96,
                              basis="Whole-roof electrical sensitivity case using the B518 Simple PV assumptions. "
                                    "No thermal coupling, island supply or storage.")
        yield item


def prepare(model, item, *, legacy):
    if grouped(item):
        if not any(item["target"] == option["target"] and item["parameter"] == option["parameter"]
                   for option in whole_building_options(model)):
            raise ModelError("Whole-roof PV inventory or sensitivity parameters differ from the registered case.")
    return {**item["target"], "value": item["parameter"]["value"]}


def apply(seed, prepared):
    return edit_seed(seed, "grid_tied_roof_pv.rb", prepared)


def verify(before, after, target, receipt):
    members = target.get("members", [target])
    inventory = surface_inventory(after)
    for member in members:
        surface_zone(after, member, {"roof", "roofceiling"}, inventory=inventory)
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    prefix = "OS:" if after.suffix.casefold() == ".osm" else ""
    records = read_input(after)["objects"]
    index = {(obj["type"], obj["name"]): obj for obj in records}
    kind = prefix + "Generator:Photovoltaic"
    expected = {m["generator"] for m in members}
    actual = [obj["name"] for obj in records if obj["type"] == kind]
    if (set(actual) != expected or len(actual) != len(members)
            or any(obj["type"] == kind for obj in read_input(before)["objects"])):
        raise ModelError("PV generation inventory differs from the approved rooftops.")
    arrays = receipt.get("arrays", [{"generator": members[0]["generator"], **receipt}])
    ratings = {a["generator"]: a["rated_dc_w"] for a in arrays}
    if (len(arrays) != len(members) or set(ratings) != expected
            or not isclose(sum(ratings.values()), receipt["rated_dc_w"])
            or not isclose(receipt["roof_area_m2"] * target["value"] * target["module_efficiency"] * 1000,
                           receipt["rated_dc_w"])):
        raise ModelError("PV rated capacity or array inventory mismatch.")
    inv = index.get((prefix + "ElectricLoadCenter:Inverter:Simple", target["inverter"]), {})
    center = index.get((prefix + "ElectricLoadCenter:Distribution", target["distribution"]), {})
    if (field(inv, "inverterefficiency").get("value") != target["inverter_efficiency"]
            or field(inv, "availabilityschedulename").get("value") != target["schedule"]
            or field(center, "electricalbusstype").get("value") != "DirectCurrentWithInverter"
            or field(center, "generatoroperationschemetype").get("value") != "Baseload"
            or field(center, "invertername").get("value") != target["inverter"]):
        raise ModelError("Grid-tied PV inverter, schedule or bus mismatch.")
    for row in members:
        gen = index[kind, row["generator"]]
        perf = index.get((prefix + "PhotovoltaicPerformance:Simple", row["performance"]), {})
        if (field(gen, "surfacename").get("value") != row["name"]
                or field(gen, "moduleperformancename").get("value") != row["performance"]
                or field(gen, "heattransferintegrationmode").get("value") != "Decoupled"
                or field(perf, "fractionofsurfaceareawithactivesolarcells").get("value") != target["value"]
                or field(perf, "valueforcellefficiencyiffixed").get("value") != target["module_efficiency"]):
            raise ModelError("Grid-tied PV roof, efficiency, coverage or equipment binding mismatch.")
        if prefix and (field(gen, "availabilityschedulename").get("value") != target["schedule"]
                       or not isclose(field(gen, "ratedelectricpoweroutput").get("value") or 0,
                                      ratings[row["generator"]], rel_tol=1e-7)):
            raise ModelError("OSM generator has an incorrect schedule or capacity.")
    list_name = field(center, "generatorlistname").get("value")
    list_type = "OS:ModelObjectList" if prefix else "ElectricLoadCenter:Generators"
    fields = index.get((list_type, list_name), {}).get("fields", [])

    def column(key):
        return [f["value"] for f in fields if field_key(f["field"]) == key]

    names = column("modelobject" if prefix else "generatoroutputsgeneratorname")
    if len(names) != len(expected) or set(names) != expected:
        raise ModelError("PV load center is missing approved generators.")
    if not prefix:
        capacities = column("generatoroutputsgeneratorratedelectricpoweroutput")
        if (column("generatoroutputsgeneratoravailabilityschedulename") != [target["schedule"]] * len(names)
                or column("generatoroutputsgeneratorobjecttype") != [kind] * len(names)
                or len(capacities) != len(names)
                or any(not isclose(value or 0, ratings[name], rel_tol=1e-7) for name, value in zip(names, capacities))):
            raise ModelError("Solver generator list has an incorrect schedule or capacity.")
    grid_day = date.fromisoformat(target["required_scenario"]["outage_date"])
    for offset in (-1, 0, 1):
        day = grid_day + timedelta(days=offset)
        profile = schedule_profiles(after, {target["schedule"]}, day)[target["schedule"]]
        if set(profile) != {int(offset != 0)}:
            raise ModelError("Solar PV availability does not follow the approved outage disconnect.")
    result = {**receipt, "value": target["value"], "surface": target["name"], "grid_disconnect": grid_day.isoformat()}
    if "members" in target:
        result["target_count"] = len(members)
    return result


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        return describe_group(item, f"全楼 {target['count']} 个外露屋面布置并网光伏，活性面积占比 {parameter['value']:.0%}。",
                              target["basis"], "核验并网发电、断电切断与复电恢复，不向建筑提供孤岛供电。")
    return (f"在 {target['name']} 布置并网光伏，电池活性面积占屋面 {parameter['value']:.0%}。",
            [{"view": "source", "object_id": target["object_id"], "observation": target["basis"]}],
            "核验正常供电时发电、停电时脱网，以及 24 小时热韧性指标的变化。")


def diagnostics(item):
    if item and grouped(item):
        target = item["target"]
        return [(row["generator"], DC) for row in target["members"]] + [(target["inverter"], AC)]
    return [(GENERATOR, DC), (INVERTER, AC)]


def diagnostic_windows(t0, t1, t2):
    return {"outage": (t0, t1), "recovery": (t1, t2)}


def audit_diagnostics(proof, item):
    values = {(row["key"], row["variable"], row["window"]): row["candidate"]
              for row in proof["outputs"] if row["status"] == "measured"}
    outputs = diagnostics(item)
    expected = {(key, variable, window) for key, variable in outputs for window in ("outage", "recovery")}
    if set(values) != expected or len(proof["outputs"]) != len(expected):
        raise ModelError("Missing inverter or PV generation output.")
    inverter = item["target"]["inverter"]
    outage = values[inverter, AC, "outage"]
    restored = values[inverter, AC, "recovery"]
    available_dc = sum(values[key, DC, "outage"]["time_integral_value_hours"] for key, var in outputs if var == DC)
    restored_dc = sum(values[key, DC, "recovery"]["time_integral_value_hours"] for key, var in outputs if var == DC)
    expected_ac = restored_dc * item["target"]["inverter_efficiency"]
    if not isclose(restored["time_integral_value_hours"], expected_ac, rel_tol=1e-7):
        raise ModelError("Grid restoration AC energy does not match the fixed-efficiency PV array output.")
    if max(abs(outage["peak"]), abs(outage["minimum"])) > 1e-8 or restored["peak"] <= 0:
        raise ModelError("Expected no PV inverter AC delivery during the outage and positive delivery after grid restoration.")
    return {"outage_ac_kwh": outage["time_integral_value_hours"] / 1000,
            "recovery_ac_kwh": restored["time_integral_value_hours"] / 1000,
            "outage_array_dc_kwh": available_dc / 1000,
            "inverter_island_supply": False}
