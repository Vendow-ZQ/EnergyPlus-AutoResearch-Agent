"""Evaluate an added insulation layer on a registered exterior wall."""

from .building_scope import building_options, describe_group, grouped, require_coverage
from .inspection import input_path, read_input
from .envelope import edit_opaque_group, surface_bindings, surface_inventory, surface_zone, unchanged_bindings
from .catalog import retrofit_profile, ModelError, read_json
from .envelope import TAOYUAN_ENVELOPE_CONFIG, edit_opaque, field, opaque_change, opaque_targets
from .measure_options import candidate
from . import wall_boards
from .insulation import properties, FLUX


VARIABLE = FLUX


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


def historical_options(model):
    config = read_json(TAOYUAN_ENVELOPE_CONFIG)
    if retrofit_profile(model) not in config["compatible_revisions"]:
        return
    members = [row for row, _ in wall_targets(model, None, single=False)]
    if not members or {r["object_id"] for r in members} != {o["id"] for o in outdoor_walls(input_path(model, "source")[0])}:
        return
    yield from building_options("wall_insulation", "全楼外墙", members, "thickness",
                                config["wall_insulation"]["allowed_thickness_m"], member_baseline, "m")


def whole_building_options(model):
    approval = read_json(TAOYUAN_ENVELOPE_CONFIG)
    if retrofit_profile(model) not in approval["compatible_revisions"]:
        return
    wall = approval["wall_insulation"]
    members = []
    layers = None
    for target, stack, _ in opaque_targets(model, None, approval, "Wall", wall["construction"]):
        if ([m["name"] for m in stack] != wall["layers"]
                or any(m["type"] != "OS:Material" for m in stack)):
            return
        current = [{k: field(m, k).get("value") for k in ("thickness", "conductivity")} for m in stack]
        if layers is not None and layers != current:
            return
        layers = current
        # Duplicate the masonry material as a template only. Insert the new
        # board outside it and retain the original masonry and both finishes.
        members.append(dict(target, layer_index=1, material=stack[1]["name"],
                            material_id=stack[1]["id"], original_layers=wall["layers"]))
    if not members:
        return
    walls = outdoor_walls(input_path(model, "source")[0])
    if (len(members) != len(walls) or len({m["name"] for m in members}) != len(walls)
            or {m["object_id"] for m in members} != {o["id"] for o in walls}):
        return
    for board in wall_boards.catalog().values():
        value = properties(board)["thickness"]
        item = next(building_options("wall_insulation", "全楼外墙", members, "thickness",
                                     [value], member_baseline, "m"))
        item["id"] = board["id"]
        item["parameter"]["board"] = wall_boards.assembly(board, layers)
        yield item


def member_baseline(row):
    return 0.0  # thickness of the added layer


def prepare(model, item, *, legacy):
    is_board = "board" in item["parameter"] or item.get("id","").startswith("wall-")
    if is_board and not grouped(item):
        raise ModelError("Registered boards require the entire exterior wall inventory.")
    if grouped(item):
        options = whole_building_options if is_board else historical_options
        approved = next((o for o in options(model) if o["id"] == item["id"]), None)
        if not approved or {k:v for k,v in item.items() if k != "labels"} != approved:
            raise ModelError("Wall inventory or thickness differs from registered options.")
        return item["target"]["members"], item["parameter"].get("board", item["parameter"]["value"])
    return item["target"], item["parameter"]["value"]


def apply(seed, prepared):
    target, thickness = prepared
    if isinstance(thickness, dict):
        return edit_opaque_group(seed, target, "Wall", "insert_board", properties(thickness),
                                 thickness["id"], "wall construction")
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
        verified = []
        for row in target:
            key = surface_zone(after, row, {"wall"}, inventory=right)
            surface_zone(before, row, {"wall"}, inventory=left)
            selected.add(key)
            change = receipts[row["name"]]
            if (original[key]["construction"] != row["construction"] or
                    modified[key]["construction"] != change["construction"]):
                raise ModelError("Wall construction binding mismatch.")
            result = check_layer(original[key]["materials"], modified[key]["materials"], row, thickness, change)
            verified.append(dict(result, target=row["name"], zone=row["zone"], construction=change["construction"]))
        unchanged_bindings(original, modified, selected)
        if isinstance(thickness, dict):
            return dict(board=thickness, surfaces=verified, target_count=len(selected),
                        value=properties(thickness)["thickness"], unchanged_other_bindings=len(original)-len(selected))
        return {"target_count": len(selected), "value": thickness, "unchanged_other_bindings": len(original)-len(selected)}
    old, new, evidence = opaque_change(before, after, target, {"wall"}, receipt)
    return evidence | check_layer(old, new, target, thickness, receipt)


def check_layer(old, new, target, thickness, receipt):
    position = target["layer_index"]
    if len(new) != len(old) + 1 or new[:position] + new[position + 1:] != old:
        raise ModelError("Wall build changed the existing assembly layers.")
    insulation = new[position]
    if isinstance(thickness, dict):
        expected = properties(thickness)
        if (position != 1 or [m["name"] for m in old] != target["original_layers"]
                or insulation["name"] != receipt["material"] or insulation["type"] != old[position]["type"]
                or insulation["properties"] != {**old[position]["properties"], **expected}):
            raise ModelError("Wall board or layer sequence differs from the approved assembly.")
        return dict(insulation=insulation["name"], board_id=thickness["id"], layer_index=position,
                    verified_properties={k: insulation["properties"][k] for k in expected})
    if insulation["name"] != receipt["material"] or any(
        insulation["properties"].get(key) != value for key, value in {**target["properties"], "thickness": thickness}.items()
    ):
        raise ModelError("Wall insulation material differs from the approved properties.")
    return {"insulation": insulation["name"], "value": thickness, "layer_index": position}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if board := parameter.get("board"):
        return describe_group(item, f"全楼 {target['count']} 片外墙外抹灰下增设 {board['name']} {board['thickness_mm']} mm。",
                              f"外抹灰、砌体及内抹灰保留。新增 R={board['r_m2k_w']} m²·K/W。{board['basis']}",
                              "检验断电期间外墙内侧正向传导积分和宿舍 SET 超限度时是否下降，同时核对夜间散热。")
    if grouped(item):
        return describe_group(item, f"全楼外墙外抹灰下增设 {parameter['value']*1000:g} mm 代理保温层。",
                              "登记外墙、空间及保温代理物性已核对。", "检验传导热流和断电 SET 的变化。")
    return (f"在外抹灰下加设 {parameter['value'] * 1000:g} mm 保温，沿用登记模型的保温材料代理。",
            [{"view": "source", "object_id": target["object_id"], "observation": f"外墙服务热区 {target['zone']}。"},
             {"view": "source", "object_id": target["material_id"], "observation": target["basis"]}],
            "检验增设外墙保温能否改变内表面传导热流并降低断电热暴露。")


def diagnostics(item):
    return [(r["name"], VARIABLE) for r in item["target"].get("members", [item["target"]])]
