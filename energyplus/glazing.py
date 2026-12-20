"""Set and verify window glazing in OpenStudio and translated inputs."""

from collections import Counter
from pathlib import Path

from .building_scope import building_options, describe_group, grouped, require_coverage
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .candidates import open_candidate
from .catalog import ModelError, ModelRevision
from .inspection import field_key, input_path, read_input
from .openstudio_edit import edit_seed
from ..workspace import candidate_lock, candidate_path, display_path


def set_window_glazing(values: dict) -> dict:
    if not 0 < values["u_factor"] < float("inf"):
        raise ModelError("Provide a positive, finite U-factor.")
    candidate_id = values["candidate_id"]
    candidate = candidate_path(candidate_id)
    with candidate_lock(candidate):
        model, _ = open_candidate(candidate_id)
        seed, stage = input_path(model, "source")
        if stage != "openstudio_seed":
            raise ModelError("This operation requires an OpenStudio candidate OSM.")
        receipt = apply_window_glazing(seed, values)
    return {**receipt, "candidate_id": candidate_id, "path": display_path(seed)} if "error" not in receipt else receipt


def apply_window_glazing(seed: Path, values: dict) -> dict:
    try:
        return edit_seed(seed, "set_window_glazing.rb", values)
    except ModelError as error:
        return {"error": str(error)}


def window_glazing(model: ModelRevision, name: str) -> dict:
    seed, _ = input_path(model, "source")
    return glazing_readback(seed, name)


def glazing_readback(seed: Path, name: str) -> dict:
    objects = read_input(seed)["objects"]
    by_id = {obj["id"]: obj for obj in objects}
    osm = seed.suffix.lower() == ".osm"
    window_type = "OS:SubSurface" if osm else "FenestrationSurface:Detailed"
    material_type = ("OS:" if osm else "") + "WindowMaterial:SimpleGlazingSystem"
    windows = [obj for obj in objects if obj["type"] == window_type and obj["name"].casefold() == name.casefold()]
    if len(windows) != 1:
        raise ModelError(f"Expected one window named {name!r} in {seed.name}.")
    refs = [ref for field in windows[0]["fields"] if field_key(field["field"]) == "constructionname"
            for ref in field.get("references", ())]
    if len(refs) == 1 and refs[0]["id"] in by_id:
        construction = by_id[refs[0]["id"]]
        layers = [ref for field in construction["fields"] for ref in field.get("references", ())]
        if len(layers) == 1 and layers[0]["type"] == material_type:
            fields = {field_key(f["field"]): f["value"] for f in by_id[layers[0]["id"]]["fields"]}
            return {"u_factor": fields["ufactor"], "shgc": fields["solarheatgaincoefficient"],
                    "visible_transmittance": fields.get("visibletransmittance")}
    raise ModelError(f"The study window must resolve to a single SimpleGlazing layer: {name}.")


def selectable_windows(model: ModelRevision) -> list[dict]:
    seed, _ = input_path(model, "source")
    objects = read_input(seed)["objects"]
    index = {obj["id"]: obj for obj in objects}

    def linked(obj: dict, key: str) -> dict:
        refs = next((field.get("references", []) for field in obj.get("fields", []) if field_key(field["field"]) == key), [])
        return index.get(refs[0]["id"], {}) if len(refs) == 1 else {}

    choices = []
    for obj in objects:
        if obj["type"] != "OS:SubSurface" or not obj["name"]:
            continue
        subtype = next((field["value"] for field in obj["fields"] if field_key(field["field"]) == "subsurfacetype"), None)
        if subtype not in {"FixedWindow", "OperableWindow"}:
            continue
        construction = linked(obj, "constructionname")
        layers = [ref for field in construction.get("fields", []) for ref in field.get("references", [])]
        if len(layers) != 1 or layers[0]["type"] != "OS:WindowMaterial:SimpleGlazingSystem":
            continue
        parent = linked(obj, "surfacename")
        if not any(field_key(item["field"]) == "outsideboundarycondition" and item["value"] == "Outdoors"
                   for item in parent.get("fields", ())):
            continue
        zone = linked(linked(parent, "spacename"), "thermalzonename")
        if zone.get("name"):
            properties = {field_key(field["field"]): field["value"] for field in index[layers[0]["id"]]["fields"]}
            choices.append({"name": obj["name"], "zone": zone["name"], "object_id": obj["id"],
                            "glazing": {"u_factor": properties["ufactor"],
                                        "shgc": properties["solarheatgaincoefficient"],
                                        "visible_transmittance": properties.get("visibletransmittance")}})
    return sorted(choices, key=lambda item: (item["name"] != "Window_F05_B518", item["name"]))


def exterior_windows(path):
    objects = read_input(path)["objects"]
    index = {obj["id"]: obj for obj in objects}
    osm = path.suffix.casefold() == ".osm"
    kind = "OS:SubSurface" if osm else "FenestrationSurface:Detailed"
    types = {"FixedWindow", "OperableWindow", "Skylight", "TubularDaylightDome", "TubularDaylightDiffuser"} if osm else {
        "Window", "TubularDaylightDome", "TubularDaylightDiffuser"}
    return [obj for obj in objects if obj["type"] == kind
            and field(obj, "subsurfacetype" if osm else "surfacetype").get("value") in types
            and field(linked(obj, "surfacename" if osm else "buildingsurfacename", index),
                      "outsideboundarycondition").get("value") == "Outdoors"]


def building_windows(model):
    seed, stage = input_path(model, "source")
    if stage != "openstudio_seed" or model.entry.suffix.casefold() != ".osw":
        return []
    windows = selectable_windows(model)
    if {obj["id"] for obj in exterior_windows(seed)} != {item["object_id"] for item in windows}:
        return []
    return windows


def member_baseline(row):
    return row["glazing"]["shgc"]


def whole_building_options(model):
    yield from building_options("window_glazing", "全楼外窗", building_windows(model), "shgc",
                                (i / 20 for i in range(4, 13)), member_baseline, "1")


def study_options(model, windows, zones):
    from .measure_options import candidate

    for window in selectable_windows(model) if windows is None else windows:
        if zones is not None and window["zone"] not in zones:
            continue
        baseline = window["glazing"]["shgc"]
        for value in (i / 20 for i in range(4, 13)):
            if abs(value - baseline) > 1e-8:
                yield candidate("window_glazing", window, "shgc", value, baseline, "1")


def prepare(model, operation, *, legacy):
    whole_building = not legacy and grouped(operation)
    if not legacy:
        target = operation["target"]
        members = target.get("members", [target]) if whole_building else [target]
        value = operation["parameter"]["value"]
        if whole_building:
            expected = building_windows(model)
            require_coverage(members, expected)
            if (members != sorted(expected, key=lambda member: member["object_id"])
                    or value not in (i / 20 for i in range(4, 13))
                    or any(value == member["glazing"]["shgc"] for member in expected)):
                raise ModelError("Whole-building glazing parameters or evidence do not match the frozen model.")
        operation = [{"window_name": row["name"], "object_id": row["object_id"], "shgc": value,
                      "u_factor": row["glazing"]["u_factor"]} for row in members]
    seed, stage = input_path(model, "source")
    if stage != "openstudio_seed":
        raise ModelError("Glazing operations require an OSM seed.")
    names = [op["window_name"].casefold() for op in operation]
    if len(set(names)) != len(names):
        raise ModelError("Specify each glazing window once.")
    for op in operation:
        if not (0 < op["u_factor"] < float("inf") and 0 <= op["shgc"] <= 1
                and 0 <= op.get("visible_transmittance", 0) <= 1):
            raise ModelError("Invalid U-factor, SHGC, or visible transmittance.")
        if not whole_building:
            glazing_readback(seed, op["window_name"])
    return {"windows": operation, "whole_building": whole_building}


def apply(seed, operations):
    return edit_seed(seed, "set_window_glazing.rb", operations)


def _glazing_values(binding):
    layers = binding.get("materials", [])
    if len(layers) != 1 or layers[0]["type"].removeprefix("OS:") != "WindowMaterial:SimpleGlazingSystem":
        raise ModelError("Expected one SimpleGlazing layer.")
    fields = layers[0]["properties"]
    return {"u_factor": fields["ufactor"], "shgc": fields["solarheatgaincoefficient"],
            "visible_transmittance": fields.get("visibletransmittance")}


def verify(before, after, operations, receipt):
    original, modified = surface_bindings(before), surface_bindings(after)
    target_kind = "OS:SubSurface" if after.suffix.casefold() == ".osm" else "FenestrationSurface:Detailed"
    submitted = operations["windows"]
    require_coverage([{"name": row["window"]} for row in receipt["windows"]],
                     [{"name": row["window_name"]} for row in submitted], key="name")
    keys = {(target_kind, window["window"]) for window in receipt["windows"]}
    if operations["whole_building"]:
        for path in (before, after):
            if {obj["name"] for obj in exterior_windows(path)} != {name for _, name in keys}:
                raise ModelError("Window read-back does not cover the entire exterior window inventory.")
    other_users = Counter(v["construction"] for k, v in original.items() if k not in keys and k[0] == target_kind)
    windows = []
    for window in receipt["windows"]:
        key = target_kind, window["window"]
        old, new = original.get(key, {}), modified.get(key, {})
        if (new.get("construction") != window["construction"] or len(new.get("materials", [])) != 1
                or new["materials"][0]["name"] != window["glazing"]
                or _glazing_values(old) != window["before"]
                or _glazing_values(new) != window["after"]):
            raise ModelError(f"Construction or glazing read-back mismatch for {window['window']}.")
        shared = other_users[old.get("construction")]
        windows.append({**window, "previous_construction_users_unchanged": shared})
    unchanged_bindings(original, modified, keys)
    result = {"windows": windows, "value": windows[0]["after"]["shgc"]}
    if operations["whole_building"]:
        expected = {row["window_name"]: row for row in submitted}
        for window in windows:
            wanted = expected[window["window"]]
            if (window["status"] != "edited" or window["after"]["shgc"] != wanted["shgc"]
                    or window["after"]["u_factor"] != wanted["u_factor"]
                    or window["after"]["visible_transmittance"] != window["before"]["visible_transmittance"]):
                raise ModelError("An exterior window does not match the common SHGC and its existing U-value/VT.")
        result["target_count"] = len(windows)
    return result


def describe(item):
    parameter = item["parameter"]
    target = item["target"]
    if grouped(item):
        return describe_group(item, f"全楼 {target['count']} 扇外窗统一采用 SHGC {parameter['value']:.2f}，各窗保留原 U 值和可见光透射率。",
                              "该外窗属于冻结的整栋改造范围。",
                              "检验全楼外窗采用同一 SHGC 时，所选热区的断电热暴露如何变化。")
    return (f"将 SHGC 设为 {parameter['value']:.2f}，保持原 U 值及可见光透射率。",
            [{"view": "source", "object_id": target["object_id"],
              "observation": f"目标窗基线 SHGC 为 {parameter['baseline']:.2f}。"}],
            "检验改变外窗太阳得热能否减少断电热暴露。")


def legacy_request(item):
    target = item["target"]
    return [{"window_name": target["name"], "shgc": item["parameter"]["value"],
             "u_factor": target["glazing"]["u_factor"]}]


def diagnostics(item):
    target = item["target"]
    return [(row["name"], "Surface Window Transmitted Solar Radiation Rate")
            for row in target.get("members", [target])]
