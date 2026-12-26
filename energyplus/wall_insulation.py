"""Evaluate an added insulation layer on a registered exterior wall."""

from .building_scope import building_options, describe_group, grouped, require_coverage
from .inspection import input_path, read_input
from .envelope import edit_opaque_group, surface_bindings, surface_inventory, surface_zone, unchanged_bindings
from .catalog import ModelError, read_json
from .envelope import TAOYUAN_ENVELOPE_CONFIG, edit_opaque, field, opaque_change, opaque_targets
from .measure_options import candidate


VARIABLE = "Surface Inside Face Conduction Heat Transfer Rate per Area"


def wall_targets(model, zones, *, single):
    approval = read_json(TAOYUAN_ENVELOPE_CONFIG)
    wall = approval["wall_insulation"]
    for target, stack, objects in opaque_targets(model, zones, approval, "Wall", wall["construction"]):
        if (single and target["name"] != wall["surface"]) or [item["name"] for item in stack] != wall["layers"]:
            continue
        sources = [obj for obj in objects if obj["name"] == wall["material"] and obj["type"] == "OS:Material"]
        properties = {"conductivity": wall["conductivity_w_mk"], "density": wall["density_kg_m3"],
                      "specificheat": wall["specific_heat_j_kgk"]}
        if len(sources) != 1 or any(field(sources[0], key).get("value") != value for key, value in properties.items()):
            continue
        target.update(material=sources[0]["name"], material_id=sources[0]["id"], layer_index=1,
                      properties=properties, parameter_source=approval["source"], basis=wall["basis"])
        yield target, wall["allowed_thickness_m"]


def study_options(model, windows, zones):
    for target, allowed in wall_targets(model, zones, single=True):
        for value in allowed:
            yield candidate("wall_insulation", target, "thickness", value, 0.0, "m")


def outdoor_walls(path):
    kind = "OS:Surface" if path.suffix.lower() == ".osm" else "BuildingSurface:Detailed"
    return [obj for obj in read_input(path)["objects"] if obj["type"] == kind
            and field(obj, "surfacetype").get("value") == "Wall"
            and field(obj, "outsideboundarycondition").get("value") == "Outdoors"]


def whole_building_options(model):
    config = read_json(TAOYUAN_ENVELOPE_CONFIG)
    if model.folder.name not in config["compatible_revisions"]:
        return
    members = [row for row, _ in wall_targets(model, None, single=False)]
    if not members or {r["object_id"] for r in members} != {o["id"] for o in outdoor_walls(input_path(model, "source")[0])}:
        return
    yield from building_options("wall_insulation", "全楼外墙", members, "thickness",
                                config["wall_insulation"]["allowed_thickness_m"], member_baseline, "m")


def member_baseline(row):
    return 0.0  # thickness of the added layer


def prepare(model, item, *, legacy):
    if grouped(item):
        approved = next((o for o in whole_building_options(model) if o["id"] == item["id"]), None)
        if not approved or any(item[k] != approved[k] for k in ("target", "parameter")):
            raise ModelError("Wall inventory or thickness differs from registered options.")
        return item["target"]["members"], item["parameter"]["value"]
    return item["target"], item["parameter"]["value"]


def apply(seed, prepared):
    target, thickness = prepared
    edit = edit_opaque_group if isinstance(target, list) else edit_opaque
    return edit(seed, target, "Wall", "insert", thickness, "wall insulation", "wall construction")


def verify(before, after, prepared, receipt):
    target, thickness = prepared
    if isinstance(target, list):
        for path in (before, after):
            require_coverage(outdoor_walls(path), target, key="name")
        require_coverage(receipt["surfaces"], [{"target": t["name"]} for t in target], key="target")
        receipts = {r["target"]: r for r in receipt["surfaces"]}
        original, modified = surface_bindings(before), surface_bindings(after)
        left, right = surface_inventory(before), surface_inventory(after)
        selected = set()
        for row in target:
            key = surface_zone(after, row, {"wall"}, inventory=right)
            surface_zone(before, row, {"wall"}, inventory=left)
            selected.add(key)
            change = receipts[row["name"]]
            if (original[key]["construction"] != row["construction"] or
                    modified[key]["construction"] != change["construction"]):
                raise ModelError("Wall construction binding mismatch.")
            check_layer(original[key]["materials"], modified[key]["materials"], row, thickness, change)
        unchanged_bindings(original, modified, selected)
        return {"target_count": len(selected), "value": thickness, "unchanged_other_bindings": len(original)-len(selected)}
    old, new, evidence = opaque_change(before, after, target, {"wall"}, receipt)
    return evidence | check_layer(old, new, target, thickness, receipt)


def check_layer(old, new, target, thickness, receipt):
    position = target["layer_index"]
    if len(new) != len(old) + 1 or new[:position] + new[position + 1:] != old:
        raise ModelError("Wall build changed the existing assembly layers.")
    insulation = new[position]
    if insulation["name"] != receipt["material"] or any(
        insulation["properties"].get(key) != value for key, value in {**target["properties"], "thickness": thickness}.items()
    ):
        raise ModelError("Wall insulation material differs from the approved properties.")
    return {"insulation": insulation["name"], "value": thickness, "layer_index": position}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        return describe_group(item, f"全楼外墙外抹灰下增设 {parameter['value']*1000:g} mm 代理保温层。",
                              "登记外墙、空间及保温代理物性已核对。", "检验传导热流和断电 SET 的变化。")
    return (f"在外抹灰下加设 {parameter['value'] * 1000:g} mm 保温，沿用登记模型的保温材料代理。",
            [{"view": "source", "object_id": target["object_id"], "observation": f"外墙服务热区 {target['zone']}。"},
             {"view": "source", "object_id": target["material_id"], "observation": target["basis"]}],
            "检验增设外墙保温能否改变内表面传导热流并降低断电热暴露。")


def diagnostics(item):
    return [(r["name"], VARIABLE) for r in item["target"].get("members", [item["target"]])]
