"""Change only the solar absorptance of a registered roof's outer material."""

from .building_scope import building_options, describe_group, grouped, require_coverage
from .catalog import retrofit_profile, ModelError, read_json
from .envelope import TAOYUAN_ENVELOPE_CONFIG, edit_opaque, edit_opaque_group, field, opaque_change, opaque_targets
from .measure_options import candidate
from .roof_insulation import building_roofs, verify_group


VARIABLE = "Surface Outside Face Temperature"


def reflective_targets(model, zones, *, single):
    approval = read_json(TAOYUAN_ENVELOPE_CONFIG)
    roof = approval["reflective_roof"]
    baseline_absorptance = roof.get("baseline_absorptance_by_revision", {}).get(
        retrofit_profile(model), roof["baseline_absorptance"])
    for target, stack, _ in opaque_targets(model, zones, approval, "RoofCeiling", roof["construction"]):
        if (single and target["name"] != roof["surface"]) or not stack:
            continue
        outer = stack[0]
        before = field(outer, "solarabsorptance").get("value")
        if outer["name"] != roof["material"] or outer["type"] != "OS:Material" or before != baseline_absorptance:
            continue
        target.update(material=outer["name"], material_id=outer["id"], layer_index=0,
                      parameter_source=approval["source"], basis=roof["basis"])
        yield target, roof["allowed_absorptance"], before


def study_options(model, windows, zones):
    for target, choices, before in reflective_targets(model, zones, single=True):
        for value in choices:
            yield candidate("reflective_roof", target, "solar_absorptance", value, before, "1")


def eligible_building(model):
    approved = [{**target, "allowed": choices, "absorptance": value}
                for target, choices, value in reflective_targets(model, None, single=False)]
    if {row["object_id"] for row in approved} != {row["object_id"] for row in building_roofs(model)}:
        return []
    return sorted(approved, key=lambda member: member["object_id"])


def member_baseline(row):
    return row["absorptance"]


def whole_building_options(model):
    members = eligible_building(model)
    if not members:
        return
    values = set.intersection(*(set(member["allowed"]) for member in members))
    yield from building_options("reflective_roof", "全楼外露屋面", members, "solar_absorptance",
                                sorted(values), member_baseline, "1")


def prepare(model, item, *, legacy):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        members = target["members"]
        expected = eligible_building(model)
        require_coverage(members, expected)
        if members != expected or any(parameter["value"] not in member["allowed"] for member in expected):
            raise ModelError("Whole-building reflective roof is outside the approved model options.")
        return members, parameter
    return target, parameter


def apply(seed, prepared):
    target, parameter = prepared
    if isinstance(target, list):
        return edit_opaque_group(seed, target, "RoofCeiling", "solar_absorptance", parameter["value"],
                                 "reflective roof finish", "reflective roof construction")
    return edit_opaque(seed, target, "RoofCeiling", "solar_absorptance", parameter["value"],
                       "reflective roof finish", "reflective roof construction")


def verify(before, after, prepared, receipt):
    target, parameter = prepared
    if isinstance(target, list):
        return verify_group(before, after, target, parameter["value"], receipt, check_layer=check_layer)
    old, new, evidence = opaque_change(before, after, target, {"roof", "roofceiling"}, receipt)
    return evidence | check_layer(old, new, {**target, "absorptance": parameter["baseline"]}, parameter["value"], receipt)


def check_layer(old, new, target, value, receipt):
    outer = old["materials"][0]
    expected = {**outer, "name": receipt["material"],
                "properties": {**outer["properties"], "solarabsorptance": value}}
    if (old["construction"] != target["construction"] or new["construction"] != receipt["construction"]
            or outer["name"] != target["material"] or outer["properties"].get("solarabsorptance") != target["absorptance"]
            or new["materials"] != [expected, *old["materials"][1:]]):
        raise ModelError("Roof finish read-back differs from the approved exterior absorptance change.")
    return {"material": expected["name"], "value": value}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        return describe_group(item, f"将全楼 {target['count']} 个外露屋面的外表面太阳吸收率统一设为 {parameter['value']:g}。",
                              "该外露屋面属于冻结的整栋改造范围。",
                              "检验整栋屋面反射改造对屋面温度和断电热暴露的影响。")
    return (f"将屋面最外层太阳吸收率从 {parameter['baseline']:g} 调为 {parameter['value']:g}。",
            [{"view": "source", "object_id": target["object_id"], "observation": f"外露屋面服务 {target['zone']}。"},
             {"view": "source", "object_id": target["material_id"], "observation": target["basis"]}],
            "检验降低太阳吸收率能否降低屋面外表面温度及断电热暴露。")


def diagnostics(item):
    target = item["target"]
    return [(row["name"], VARIABLE) for row in target.get("members", [target])]
