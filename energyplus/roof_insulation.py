"""Discover, apply, and independently verify a single roof insulation retrofit."""

from pathlib import Path

from .building_scope import building_options, describe_group, grouped, require_coverage
from .catalog import ModelError, ModelRevision, read_json
from .inspection import input_path, read_input
from .envelope import field, layers, linked, surface_bindings, unchanged_bindings, edit_opaque, edit_opaque_group


OPTIONS = Path(__file__).resolve().parents[1] / "configs/cases/taoyuan_roof_insulation.json"


def outdoor_roof(obj: dict) -> bool:
    return (str(field(obj, "surfacetype").get("value", "")).casefold() in {"roof", "roofceiling"}
            and str(field(obj, "outsideboundarycondition").get("value", "")).casefold() == "outdoors")


def approved_roofs(model: ModelRevision, zones: list[str] | None = None) -> list[dict]:
    config = read_json(OPTIONS)
    revisions = {config["revision"], *config.get("compatible_revisions", [])}
    if (model.entry.suffix.casefold() != ".osw" or model.folder.parent.name != config["model_id"]
            or model.folder.name not in revisions):
        return []
    seed, _ = input_path(model, "source")
    data = read_input(seed)["objects"]
    index = {obj["id"]: obj for obj in data}
    scope = {zone.casefold() for zone in zones} if zones is not None else None
    choices = []
    for surface in data:
        if surface["type"] != "OS:Surface" or not outdoor_roof(surface):
            continue
        construction = linked(surface, "constructionname", index)
        if construction.get("name") != config["construction"]:
            continue
        space = linked(surface, "spacename", index)
        zone = linked(space, "thermalzonename", index)
        if not zone.get("name") or (scope is not None and zone["name"].casefold() not in scope):
            continue
        stack = layers(construction, index)
        matches = [(i, material) for i, material in enumerate(stack)
                   if material["name"] == config["material"] and material["type"] == "OS:Material"]
        if len(matches) != 1:
            continue
        position, material = matches[0]
        thickness = field(material, "thickness").get("value")
        if thickness != config["baseline_thickness_m"]:
            continue
        choices.append({"name": surface["name"], "object_id": surface["id"], "space": space["name"],
                        "zone": zone["name"], "construction": construction["name"], "material": material["name"],
                        "material_id": material["id"], "layer_index": position, "thickness_m": thickness,
                        "conductivity_w_mk": field(material, "conductivity").get("value"),
                        "allowed_thickness_m": config["allowed_thickness_m"],
                        "parameter_source": config["parameter_source"], "basis": config["basis"]})
    return sorted(choices, key=lambda obj: obj["name"])


def apply_roof_insulation(seed: Path, roof: dict, thickness: float) -> dict:
    return edit_opaque(seed, roof, "RoofCeiling", "thickness", thickness, "roof insulation", "roof construction")


def verify_zone_link(path: Path, roof: dict) -> None:
    objects = read_input(path)["objects"]
    index = {obj["id"]: obj for obj in objects}
    osm = path.suffix.casefold() == ".osm"
    kind = "OS:Surface" if osm else "BuildingSurface:Detailed"
    matches = [obj for obj in objects if obj["type"] == kind and obj["name"] == roof["name"] and outdoor_roof(obj)]
    if len(matches) != 1:
        raise ModelError("The verification view lacks the intended exterior roof.")
    surface = matches[0]
    if osm:
        zone = linked(linked(surface, "spacename", index), "thermalzonename", index)
    else:
        zone = linked(surface, "zonename", index)
        if not zone:
            zone = linked(linked(surface, "spacename", index), "zonename", index)
    if zone.get("name", "").casefold() != roof["zone"].casefold():
        raise ModelError("The edited roof no longer resolves to the approved evaluation zone.")


def verify_roof_insulation(before: Path, after: Path, roof: dict, thickness: float, receipt: dict) -> dict:
    verify_zone_link(before, roof)
    verify_zone_link(after, roof)
    original, edited = surface_bindings(before), surface_bindings(after)
    target = ("OS:Surface" if after.suffix.casefold() == ".osm" else "BuildingSurface:Detailed", roof["name"])
    if target not in original or target not in edited:
        raise ModelError("The target roof does not have a resolved construction in the verification view.")
    old, new = original.pop(target), edited.pop(target)
    unchanged_bindings(original, edited)
    return verify_layer(old, new, roof, thickness, receipt) | {
        "unchanged_other_bindings": len(original),
        "previous_construction_users_unchanged": sum(item["construction"] == old["construction"] for item in original.values()),
    }


def verify_layer(old, new, roof, thickness, receipt):
    position = roof["layer_index"]
    if position >= len(old["materials"]) or position >= len(new["materials"]):
        raise ModelError("The insulation layer is missing from a verification view.")
    expected = old["materials"][position]
    actual = new["materials"][position]
    wanted = {**expected, "name": receipt["material"], "properties": {**expected["properties"], "thickness": thickness}}
    if (old["construction"] != roof["construction"] or expected["name"] != roof["material"]
            or expected["properties"].get("thickness") != roof["thickness_m"]
            or new["construction"] != receipt["construction"] or actual != wanted
            or old["materials"][:position] != new["materials"][:position]
            or old["materials"][position + 1:] != new["materials"][position + 1:]):
        raise ModelError("Roof read-back differs from the expected isolated layer change.")
    return {"construction": new["construction"], "insulation": actual["name"], "layer_index": position,
            "thickness_m": actual["properties"]["thickness"]}


def study_options(model, windows, zones):
    from .measure_options import candidate

    for roof in approved_roofs(model, zones):
        target = {key: value for key, value in roof.items() if key != "allowed_thickness_m"}
        for value in roof["allowed_thickness_m"]:
            yield candidate("roof_insulation", target, "thickness", value, roof["thickness_m"], "m")


def building_roofs(model):
    approved = approved_roofs(model)
    if not approved:
        return []
    source, _ = input_path(model, "source")
    outdoor = [obj for obj in read_input(source)["objects"] if obj["type"] == "OS:Surface" and outdoor_roof(obj)]
    if {obj["id"] for obj in outdoor} != {row["object_id"] for row in approved}:
        return []
    return approved


def member_baseline(row):
    return row["thickness_m"]


def whole_building_options(model):
    roofs = building_roofs(model)
    if not roofs:
        return
    allowed = set.intersection(*(set(roof["allowed_thickness_m"]) for roof in roofs))
    yield from building_options("roof_insulation", "全楼外露屋面", roofs, "thickness",
                                sorted(allowed), member_baseline, "m")


def prepare(model, operation, *, legacy):
    if legacy:
        roof = next((item for item in approved_roofs(model) if item["object_id"] == operation["surface_id"]), None)
        thickness = operation["thickness_m"]
        if not roof or thickness not in roof["allowed_thickness_m"]:
            raise ModelError("The roof or insulation thickness is outside the registered model options.")
        return roof, thickness
    if grouped(operation):
        value = operation["parameter"]["value"]
        members = operation["target"]["members"]
        expected = building_roofs(model)
        require_coverage(members, expected)
        if members != sorted(expected, key=lambda member: member["object_id"]) or any(
            value not in member["allowed_thickness_m"] for member in expected
        ):
            raise ModelError("Whole-building roof parameters or evidence do not match the frozen model.")
        return members, value
    return operation["target"], operation["parameter"]["value"]


def apply(seed, prepared):
    roof, thickness = prepared
    if isinstance(roof, list):
        return edit_opaque_group(seed, roof, "RoofCeiling", "thickness", thickness, "roof insulation", "roof construction")
    return {"target": roof["name"], "object_id": roof["object_id"], "zone": roof["zone"],
            "before_thickness_m": roof["thickness_m"], "thickness_m": thickness,
            **apply_roof_insulation(seed, roof, thickness)}


def verify(before, after, prepared, receipt):
    roof, thickness = prepared
    if isinstance(roof, list):
        return verify_group(before, after, roof, thickness, receipt)
    return {**verify_roof_insulation(before, after, roof, thickness, receipt), "value": thickness}


def verify_group(before, after, roofs, value, receipt, *, check_layer=verify_layer):
    kind = "OS:Surface" if after.suffix.casefold() == ".osm" else "BuildingSurface:Detailed"
    intended = {roof["name"] for roof in roofs}
    for path in (before, after):
        observed = {obj["name"] for obj in read_input(path)["objects"] if obj["type"] == kind and outdoor_roof(obj)}
        if observed != intended:
            raise ModelError("Roof read-back does not cover the entire outdoor roof inventory.")
    old, new = surface_bindings(before), surface_bindings(after)
    require_coverage(receipt["surfaces"], [{"target": roof["name"]} for roof in roofs], key="target")
    receipts = {entry["target"]: entry for entry in receipt["surfaces"]}
    selected = {(kind, row["name"]) for row in roofs}
    unchanged_bindings(old, new, selected)
    verified = []
    for roof in roofs:
        verify_zone_link(before, roof)
        verify_zone_link(after, roof)
        key = kind, roof["name"]
        if key not in old or key not in new:
            raise ModelError("A frozen whole-building roof is missing from the verification view.")
        result = check_layer(old[key], new[key], roof, value, receipts[roof["name"]])
        verified.append({"target": roof["name"], "zone": roof["zone"], **result})
    return {"value": value, "target_count": len(verified), "surfaces": verified,
            "unchanged_other_bindings": len(old) - len(selected)}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        return describe_group(item, f"全楼 {target['count']} 个外露屋面统一加厚至 {parameter['value'] * 1000:g} mm。",
                              "该外露屋面及其保温层属于冻结的整栋改造范围。",
                              "检验整栋屋面加厚后所选热区的断电热暴露变化。")
    return (f"将目标屋面保温由 {parameter['baseline'] * 1000:g} mm 调到 {parameter['value'] * 1000:g} mm。",
            [{"view": "source", "object_id": target["object_id"],
              "observation": f"外露屋面关联到 {target['zone']}，原保温层为 {target['material']}。"},
             {"view": "source", "object_id": target["material_id"],
              "observation": f"保温层厚度为 {parameter['baseline']:g} m，试验依据 {target['parameter_source']}。"}],
            "检验屋面保温加厚能否降低屋面传热和断电热暴露。")


def legacy_request(item):
    return {"surface_id": item["target"]["object_id"], "thickness_m": item["parameter"]["value"]}


def diagnostics(item):
    target = item["target"]
    return [(row["name"], "Surface Inside Face Conduction Heat Transfer Rate per Area")
            for row in target.get("members", [target])]
