"""Grid-tied, electrically decoupled PV with an outage disconnect."""

from datetime import date, timedelta
from math import isclose

from .catalog import ModelError, read_json
from .envelope import field, opaque_targets, surface_bindings, surface_zone, unchanged_bindings
from .inspection import field_key, read_input
from .measure_options import candidate
from .openstudio_edit import edit_seed
from .taoyuan_controls import CONFIG, EVENT
from .schedule_readback import schedule_profiles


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


def prepare(model, item, *, legacy):
    return {**item["target"], "value": item["parameter"]["value"]}


def apply(seed, prepared):
    return edit_seed(seed, "grid_tied_roof_pv.rb", prepared)


def verify(before, after, target, receipt):
    surface_zone(after, target, {"roof", "roofceiling"})
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    original = read_input(before)["objects"]
    records = read_input(after)["objects"]
    prefix = "OS:" if after.suffix.casefold() == ".osm" else ""
    index = {(obj["type"], obj["name"]): obj for obj in records}
    gen = index.get((f"{prefix}Generator:Photovoltaic", target["generator"]), {})
    perf = index.get((f"{prefix}PhotovoltaicPerformance:Simple", target["performance"]), {})
    inv = index.get((f"{prefix}ElectricLoadCenter:Inverter:Simple", target["inverter"]), {})
    center = index.get((f"{prefix}ElectricLoadCenter:Distribution", target["distribution"]), {})
    if any(obj["type"] == f"{prefix}Generator:Photovoltaic" for obj in original) or not all((gen, perf, inv, center)):
        raise ModelError("The grid-only PV system differs from the isolate rooftop design.")
    if (field(gen, "surfacename").get("value") != target["name"]
            or field(gen, "heattransferintegrationmode").get("value") != "Decoupled"
            or field(perf, "fractionofsurfaceareawithactivesolarcells").get("value") != target["value"]
            or field(perf, "valueforcellefficiencyiffixed").get("value") != target["module_efficiency"]
            or field(inv, "inverterefficiency").get("value") != target["inverter_efficiency"]
            or field(inv, "availabilityschedulename").get("value") != target["schedule"]
            or field(center, "electricalbusstype").get("value") != "DirectCurrentWithInverter"
            or field(center, "invertername").get("value") != target["inverter"]):
        raise ModelError("Grid-tied PV roof, efficiency, coverage or equipment read-back mismatch.")
    if prefix:
        references = {f["value"] for f in gen["fields"]}
        if target["schedule"] not in references or target["performance"] not in references:
            raise ModelError("OSM photovoltaic generator is missing its schedule or performance binding.")
    else:
        list_name = field(center, "generatorlistname").get("value")
        listing = index.get(("ElectricLoadCenter:Generators", list_name), {})
        entries = {field_key(f["field"]): f["value"] for f in listing.get("fields", ())}
        if (entries.get("generatoroutputsgeneratorname") != target["generator"]
                or entries.get("generatoroutputsgeneratoravailabilityschedulename") != target["schedule"]
                or not isclose(entries.get("generatoroutputsgeneratorratedelectricpoweroutput", 0), receipt["rated_dc_w"], rel_tol=1e-7)):
            raise ModelError("Solver generator list does not bind the approved generator and grid schedule.")
    grid_day = date.fromisoformat(target["required_scenario"]["outage_date"])
    for offset in (-1, 0, 1):
        day = grid_day + timedelta(days=offset)
        profile = schedule_profiles(after, {target["schedule"]}, day)[target["schedule"]]
        if set(profile) != {int(offset != 0)}:
            raise ModelError("Solar PV availability does not follow the approved outage disconnect.")
    return {**receipt, "value": target["value"], "surface": target["name"], "grid_disconnect": grid_day.isoformat()}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    return (f"在 {target['name']} 布置并网光伏，电池活性面积占屋面 {parameter['value']:.0%}。",
            [{"view": "source", "object_id": target["object_id"], "observation": target["basis"]}],
            "核验正常供电时发电、停电时脱网，以及 24 小时热韧性指标的变化。")


def diagnostics(item):
    return [(GENERATOR, DC), (INVERTER, AC)]



def diagnostic_windows(t0, t1, t2):
    return {"outage": (t0, t1), "recovery": (t1, t2)}



def audit_diagnostics(proof, item):
    values = {(row["variable"], row["window"]): row["candidate"]
              for row in proof["outputs"] if row["status"] == "measured"}
    try:
        outage, restored = values[AC, "outage"], values[AC, "recovery"]
        available_dc = values[DC, "outage"]
    except KeyError as error:
        raise ModelError("Missing inverter or PV generation output.") from error
    if max(abs(outage["peak"]), abs(outage["minimum"])) > 1e-8 or restored["peak"] <= 0:
        raise ModelError("Expected no PV inverter AC delivery during the outage and positive delivery after grid restoration.")
    return {"outage_ac_kwh": outage["time_integral_value_hours"] / 1000,
            "recovery_ac_kwh": restored["time_integral_value_hours"] / 1000,
            "outage_array_dc_kwh": available_dc["time_integral_value_hours"] / 1000,
            "inverter_island_supply": False}
