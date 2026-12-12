"""Install an opaque horizontal overhang on a registered exterior window."""

from math import atan2, degrees, hypot, isclose

from .catalog import ModelError, read_json
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .glazing import selectable_windows
from .inspection import field_key, input_path, read_input
from .measure_options import candidate
from .openstudio_edit import edit_seed
from .taoyuan_controls import CONFIG


VARIABLES = ("Surface Outside Face Sunlit Fraction", "Surface Window Transmitted Solar Radiation Rate")


def vertices(obj):
    values = [item["value"] for item in obj["fields"]
              if field_key(item["field"]).endswith(("xcoordinate", "ycoordinate", "zcoordinate"))]
    return list(zip(values[0::3], values[1::3], values[2::3], strict=True))


def outward(points):
    pairs = zip(points, points[1:] + points[:1])
    x = y = z = 0.0
    for a, b in pairs:
        x += (a[1] - b[1]) * (a[2] + b[2])
        y += (a[2] - b[2]) * (a[0] + b[0])
        z += (a[0] - b[0]) * (a[1] + b[1])
    magnitude = hypot(x, y)
    if magnitude < 1e-9 or abs(z) > 1e-8 * magnitude:
        raise ModelError("The supported exterior overhang requires a vertical window facade.")
    return x / magnitude, y / magnitude


def study_options(model, windows, zones):
    config = read_json(CONFIG)
    if (model.folder.parent.name, model.folder.name) != (config["model_id"], config["revision"]):
        return
    selected = {item["object_id"]: item for item in (selectable_windows(model) if windows is None else windows)
                if item["name"] == config["window"] and item["zone"] == config["zone"]}
    if not selected or (zones is not None and config["zone"] not in zones):
        return
    source, _ = input_path(model, "source")
    objects = read_input(source)["objects"]
    index = {obj["id"]: obj for obj in objects}
    for identity, window in selected.items():
        obj = index[identity]
        parent = linked(obj, "surfacename", index)
        space = linked(parent, "spacename", index)
        if (not parent or field(parent, "outsideboundarycondition").get("value") != "Outdoors"
                or any(field(space, key).get("value", 0) != 0
                       for key in ("xorigin", "yorigin", "zorigin", "directionofrelativenorth"))):
            continue
        points = vertices(obj)
        if len(points) != 4:
            continue
        upper = max(point[2] for point in points)
        top = [list(point) for point in points if isclose(point[2], upper, abs_tol=1e-7)]
        if len(top) != 2:
            continue
        ux, uy = outward(vertices(parent))
        # Order the top edge to give the overhang an upward facing front side.
        a, b = top
        if (b[0] - a[0]) * uy - (b[1] - a[1]) * ux < 0:
            top.reverse()
        target = {**window, "parent": parent["name"], "parent_id": parent["id"], "top_edge": top,
                  "outward_xy": [ux, uy], "facade_azimuth_deg": degrees(atan2(ux, uy)) % 360,
                  "basis": "Opaque full-width horizontal overhang sensitivity case; depth is a design assumption."}
        for depth in config["overhang_depths_m"]:
            yield candidate("window_shading", target, "overhang_depth", depth, 0.0, "m")


def prepare(model, item, *, legacy):
    target, depth = item["target"], item["parameter"]["value"]
    a, b = target["top_edge"]
    x, y = target["outward_xy"]
    return {**target, "vertices": [a, b, [b[0] + x * depth, b[1] + y * depth, b[2]],
                                   [a[0] + x * depth, a[1] + y * depth, a[2]]], "depth": depth}


def apply(seed, prepared):
    return edit_seed(seed, "add_window_overhang.rb", prepared)


def verify(before, after, prepared, receipt):
    before_objects = read_input(before)["objects"]
    after_objects = read_input(after)["objects"]
    osm = after.suffix.casefold() == ".osm"
    types = {"OS:ShadingSurface"} if osm else {"Shading:Zone:Detailed", "Shading:Building:Detailed"}
    original = {(obj["type"], obj["name"]): vertices(obj) for obj in before_objects if obj["type"] in types}
    modified = {(obj["type"], obj["name"]): vertices(obj) for obj in after_objects if obj["type"] in types}
    matches = [obj for obj in after_objects if obj["type"] in types and obj["name"] == receipt["shade"]]
    if len(matches) != 1:
        raise ModelError("Expected exactly one approved overhang in the candidate.")
    shade = matches[0]
    points = modified.pop((shade["type"], shade["name"]))
    expected = prepared["vertices"]
    def rounded(items):
        return sorted(tuple(round(coord, 6) for coord in point) for point in items)
    if modified != original or rounded(points) != rounded(expected):
        raise ModelError("Overhang coordinates or pre-existing shading differ from the approved geometry.")
    index = {obj["id"]: obj for obj in after_objects}
    window_kind = "OS:SubSurface" if osm else "FenestrationSurface:Detailed"
    windows = [obj for obj in after_objects if obj["type"] == window_kind and obj["name"] == prepared["name"]]
    if len(windows) != 1:
        raise ModelError("The overhang's target window is missing.")
    parent = linked(windows[0], "surfacename" if osm else "buildingsurfacename", index)
    if parent.get("name") != prepared["parent"] or any(not isclose(a, b, abs_tol=1e-6)
                                                     for a, b in zip(outward(vertices(parent)), prepared["outward_xy"])):
        raise ModelError("Window facade or outward direction changed.")
    if osm:
        group = linked(shade, "shadingsurfacegroupname", index)
        if linked(group, "spacename", index).get("name") != receipt["space"]:
            raise ModelError("Overhang is not attached to the window's space.")
    elif shade["type"] == "Shading:Zone:Detailed":
        base = linked(shade, "basesurfacename", index)
        if not base or linked(base, "spacename", index).get("name") != receipt["space"]:
            raise ModelError(f"EnergyPlus overhang base is outside the window space: {base.get('name')}.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    return {"value": prepared["depth"], "shade": shade["name"], "geometry": points,
            "parent": parent["name"], "facade_azimuth_deg": prepared["facade_azimuth_deg"]}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    return (f"沿外窗上边缘安装全宽水平遮阳板，挑出 {parameter['value']:g} m。",
            [{"view": "source", "object_id": target["object_id"], "observation": target["basis"]},
             {"view": "source", "object_id": target["parent_id"],
              "observation": f"窗所在立面为 {target['parent']}，朝向 {target['facade_azimuth_deg']:g}°。"}],
            "检验外遮阳是否减少窗的受晒比例、透射太阳辐射和断电热暴露。")


def diagnostics(item):
    return [(item["target"]["name"], variable) for variable in VARIABLES]
