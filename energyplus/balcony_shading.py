"""Adjust every verified balcony slab in a registered building."""

import json
from math import isclose
from pathlib import Path

from .building_scope import building_options, describe_group, require_coverage
from .catalog import ModelError, read_json
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .inspection import input_path, read_input
from .openstudio_edit import edit_seed
from .window_shading import vertices


APPROVAL = Path(__file__).resolve().parents[1] / "configs/cases/liyuan_building_balcony_shading.json"
AXES = {"x_pos": (0, 1), "x_neg": (0, -1), "y_pos": (1, 1), "y_neg": (1, -1)}
VARIABLE = "Surface Outside Face Sunlit Fraction"


def footprint(points):
    return sorted(tuple(round(value, 6) for value in point) for point in points)


def matching_members(model):
    approval = read_json(APPROVAL)
    revisions = {approval["revision"], *approval.get("compatible_revisions", [])}
    if (model.folder.parent.name != approval["model_id"] or model.folder.name not in revisions
            or model.entry.suffix.casefold() != ".osw"):
        return []
    objects = read_input(input_path(model, "source")[0])["objects"]
    index = {row["id"]: row for row in objects}
    group = next((obj for obj in objects if obj["type"] == "OS:ShadingSurfaceGroup" and obj["name"] == approval["group"]), {})
    if field(group, "shadingsurfacetype").get("value") != "Building":
        return []
    slabs = {row["name"]: row for row in objects if row["type"] == "OS:ShadingSurface"
             and linked(row, "shadingsurfacegroupname", index).get("id") == group["id"]}
    openings = {row["name"]: row for row in objects if row["type"] == "OS:SubSurface" and row["name"].startswith("BalconyDoor_")}
    members = []
    for metadata in (obj for obj in objects if obj["type"] == "OS:AdditionalProperties"):
        properties = [row["value"] for row in metadata["fields"][2:]]
        features = {name: value for name, _, value in zip(properties[0::3], properties[1::3], properties[2::3], strict=True)}
        if features.get("space_kind") != "dorm_room":
            continue
        room = linked(metadata, "objectname", index)
        zone = linked(room, "thermalzonename", index)
        prefix, _, number = room.get("name", "").partition("_R")
        opening = openings.get(f"BalconyDoor_{prefix}_Bath{number}", {})
        facade = linked(opening, "surfacename", index)
        shade = slabs.get(f"BalconySlabAbove_{room.get('name')}", {})
        direction = AXES.get(features.get("primary_window_normal"))
        if (not zone or not shade or not direction or not features.get("outdoor_balcony_xy")
                or field(facade, "outsideboundarycondition").get("value") != "Outdoors"):
            return []
        points = vertices(shade)
        axis, sign = direction
        coordinates = [point[axis] for point in points]
        if (len(points) != 4 or len({point[2] for point in points}) != 1
                or footprint([point[:2] for point in points]) != footprint(json.loads(features["outdoor_balcony_xy"]))
                or not isclose(max(coordinates) - min(coordinates), approval["baseline_depth_m"], abs_tol=1e-6)):
            return []
        multiplier = field(zone, "multiplier").get("value") or 1
        members.append({"name": shade["name"], "object_id": shade["id"], "zone": zone["name"],
                        "room_id": room["id"], "diagnostic_key": opening["name"], "multiplier": multiplier,
                        "vertices": [list(point) for point in points], "direction": [axis, sign],
                        "group": group["name"], "original_depth": approval["baseline_depth_m"],
                        "allowed_depths": approval["allowed_depth_m"], "basis": approval["basis"]})
    if (len(members) != approval["slab_count"] or sum(row["multiplier"] for row in members) != approval["represented_balcony_count"]
            or {row["name"] for row in members} != slabs.keys() or len(openings) != len(members)):
        return []
    return sorted(members, key=lambda row: row["object_id"])


def member_baseline(row):
    return row["original_depth"]


def whole_building_options(model):
    members = matching_members(model)
    if not members:
        return
    for item in building_options("balcony_shading", "全楼阳台", members, "shade_depth", members[0]["allowed_depths"],
                                 member_baseline, "m"):
        item["target"]["represented_count"] = sum(row["multiplier"] for row in members)
        yield item


def prepare(model, item, *, legacy):
    members = item["target"]["members"]
    approved = matching_members(model)
    require_coverage(members, approved)
    depth = item["parameter"]["value"]
    if members != approved or depth not in approved[0]["allowed_depths"]:
        raise ModelError("The balcony group or proposed depth differs from the registered options.")
    targets = []
    for row in approved:
        axis, sign = row["direction"]
        points = [point.copy() for point in row["vertices"]]
        edge = max(sign * point[axis] for point in points)
        outer = [point for point in points if isclose(sign * point[axis], edge, abs_tol=1e-6)]
        if len(outer) != 2:
            raise ModelError("A registered balcony slab lacks a straight outer edge.")
        for point in outer:
            point[axis] += sign * (depth - row["original_depth"])
        targets.append({**row, "edited_vertices": points})
    return {"group": approved[0]["group"], "slabs": targets, "depth": depth}


def apply(seed, prepared):
    return edit_seed(seed, "extend_balcony_shading.rb", prepared)


def shade_inventory(path):
    objects = read_input(path)["objects"]
    kinds = {"OS:ShadingSurface", "Shading:Building:Detailed", "Shading:Zone:Detailed", "Shading:Site:Detailed"}
    return {obj["name"]: obj for obj in objects if obj["type"] in kinds}


def verify(before, after, prepared, receipt):
    targets = prepared["slabs"]
    require_coverage(receipt["slabs"], [{"target": row["name"]} for row in targets], key="target")
    old, new = shade_inventory(before), shade_inventory(after)
    for row in targets:
        original, updated = old.pop(row["name"], None), new.pop(row["name"], None)
        if (not original or not updated or original["type"] != updated["type"]
                or footprint(vertices(original)) != footprint(row["vertices"])
                or footprint(vertices(updated)) != footprint(row["edited_vertices"])
                or field(original, "transmittanceschedulename").get("value") != field(updated, "transmittanceschedulename").get("value")
                or field(original, "shadingsurfacegroupname").get("value") != field(updated, "shadingsurfacegroupname").get("value")):
            raise ModelError(f"Balcony depth, binding or outline read-back failed for {row['name']}.")
    if old != new:
        raise ModelError("Non-target shading changed during the balcony retrofit.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    return {"value": prepared["depth"], "target_count": len(targets),
            "represented_count": sum(row["multiplier"] for row in targets), "group": prepared["group"],
            "slabs": [row["name"] for row in targets]}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    return describe_group(item, f"全楼 {target['count']} 个代表阳台的遮阳统一延伸至 {parameter['value']:g} m。",
                          "既有阳台轮廓、楼层倍率及邻接阳台门均已确认。",
                          "检验全楼阳台遮阳加深对太阳暴露和目标热区断电热暴露的影响。")


def diagnostics(item):
    return [(row["diagnostic_key"], VARIABLE) for row in item["target"]["members"]]
