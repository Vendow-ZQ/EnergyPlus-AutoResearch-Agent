"""Install an opaque horizontal overhang on a registered exterior window."""

from math import atan2, degrees, hypot, isclose

from .building_scope import building_options, grouped, describe_group, require_coverage
from .catalog import ModelError, read_json
from .envelope import approved_revision, field, linked, surface_bindings, unchanged_bindings
from .glazing import building_windows, selectable_windows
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


def shade_targets(model, windows, zones, *, single):
    config = read_json(CONFIG)
    if not approved_revision(model, config):
        return
    selected = {item["object_id"]: item for item in (selectable_windows(model) if windows is None else windows)
                if not single or (item["name"] == config["window"] and item["zone"] == config["zone"])}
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
        yield target


def study_options(model, windows, zones):
    for target in shade_targets(model, windows, zones, single=True):
        for depth in read_json(CONFIG)["overhang_depths_m"]:
            yield candidate("window_shading", target, "overhang_depth", depth, 0.0, "m")


def member_baseline(row):
    return 0.0


def whole_building_options(model):
    config = read_json(CONFIG)
    if model.folder.name not in config["compatible_revisions"] or not approved_revision(model, config):
        return
    windows = building_windows(model)
    members = list(shade_targets(model, windows, None, single=False))
    if not windows or len(members) != len(windows):
        return
    yield from building_options("window_shading", "全楼外窗水平挑檐", members, "overhang_depth",
                                config["overhang_depths_m"], member_baseline, "m")


def prepare(model, item, *, legacy):
    depth = item["parameter"]["value"]
    if grouped(item):
        approved = next((o for o in whole_building_options(model) if o["id"] == item["id"]), None)
        if not approved or any(item[k] != approved[k] for k in ("target", "parameter")):
            raise ModelError("Overhang coverage or depth differs from the registered geometry.")
        return [geometry(row, depth) | {"building": True} for row in item["target"]["members"]]
    return geometry(item["target"], depth)


def geometry(target, depth):
    a, b = target["top_edge"]
    x, y = target["outward_xy"]
    return {**target, "vertices": [a, b, [b[0] + x * depth, b[1] + y * depth, b[2]],
                                   [a[0] + x * depth, a[1] + y * depth, a[2]]], "depth": depth}


def apply(seed, prepared):
    return edit_seed(seed, "add_window_overhang.rb", {"windows": prepared} if isinstance(prepared, list) else prepared)


def verify(before, after, prepared, receipt):
    before_objects = read_input(before)["objects"]
    after_objects = read_input(after)["objects"]
    osm = after.suffix.casefold() == ".osm"
    types = {"OS:ShadingSurface"} if osm else {"Shading:Zone:Detailed", "Shading:Building:Detailed"}
    original = {(obj["type"], obj["name"]): vertices(obj) for obj in before_objects if obj["type"] in types}
    modified = {(obj["type"], obj["name"]): vertices(obj) for obj in after_objects if obj["type"] in types}
    index = {obj["id"]: obj for obj in after_objects}
    window_kind = "OS:SubSurface" if osm else "FenestrationSurface:Detailed"
    windows = {obj["name"]: obj for obj in after_objects if obj["type"] == window_kind}
    shades = {obj["name"]: obj for obj in after_objects if obj["type"] in types}
    if len(shades) != sum(obj["type"] in types for obj in after_objects):
        raise ModelError("Duplicate overhang geometry.")
    multiple = isinstance(prepared, list)
    targets = prepared if multiple else [prepared]
    receipts = receipt["windows"] if multiple else [receipt]
    if multiple:
        from .glazing import exterior_windows
        require_coverage(exterior_windows(after), targets, key="name")
    if len(receipts) != len(targets):
        raise ModelError("Incomplete overhang receipt.")
    results = []
    for target, entry in zip(targets, receipts, strict=True):
        shade, window = shades.get(entry["shade"]), windows.get(target["name"])
        if not shade or not window or (shade["type"], shade["name"]) not in modified:
            raise ModelError("Missing window or assigned overhang.")
        points = modified.pop((shade["type"], shade["name"]))
        results.append(check_geometry(window, shade, points, target, entry, index, osm))
    if modified != original:
        raise ModelError("Pre-existing shading changed.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    if multiple:
        return {"value": targets[0]["depth"], "target_count": len(results), "shades": results}
    return results[0]


def check_geometry(window, shade, points, prepared, receipt, index, osm):
    def rounded(items):
        return sorted(tuple(round(coord, 6) for coord in point) for point in items)
    if rounded(points) != rounded(prepared["vertices"]):
        raise ModelError("Overhang coordinates differ from the approved geometry.")
    parent = linked(window, "surfacename" if osm else "buildingsurfacename", index)
    if parent.get("name") != prepared["parent"] or any(not isclose(a, b, abs_tol=1e-6)
                                                     for a, b in zip(outward(vertices(parent)), prepared["outward_xy"])):
        raise ModelError("Window facade or outward direction changed.")
    if osm:
        group = linked(shade, "shadingsurfacegroupname", index)
        if prepared.get("building"):
            if field(group, "shadingsurfacetype").get("value") != "Building":
                raise ModelError("Expected building-level shading.")
        elif linked(group, "spacename", index).get("name") != receipt["space"]:
            raise ModelError("Overhang is not attached to the window's space.")
    elif prepared.get("building") and shade["type"] != "Shading:Building:Detailed":
        raise ModelError("Incorrect solar shading reference frame.")
    elif shade["type"] == "Shading:Zone:Detailed":
        base = linked(shade, "basesurfacename", index)
        if not base or linked(base, "spacename", index).get("name") != receipt["space"]:
            raise ModelError(f"EnergyPlus overhang base is outside the window space: {base.get('name')}.")
    return {"value": prepared["depth"], "shade": shade["name"], "geometry": points,
            "parent": parent["name"], "facade_azimuth_deg": prepared["facade_azimuth_deg"]}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if grouped(item):
        return describe_group(item, f"全楼外窗统一增加 {parameter['value']:g} m 水平挑檐。",
                              "按各立面外法线从窗顶边向外挑出。", "检验逐窗透射太阳辐射和 SET 的变化。")
    return (f"沿外窗上边缘安装全宽水平遮阳板，挑出 {parameter['value']:g} m。",
            [{"view": "source", "object_id": target["object_id"], "observation": target["basis"]},
             {"view": "source", "object_id": target["parent_id"],
              "observation": f"窗所在立面为 {target['parent']}，朝向 {target['facade_azimuth_deg']:g}°。"}],
            "检验外遮阳是否减少窗的受晒比例、透射太阳辐射和断电热暴露。")


def diagnostics(item):
    return [(r["name"], v) for r in item["target"].get("members", [item["target"]]) for v in VARIABLES]


def audit_diagnostics(evidence, item):
    """Separate a changed room score from measured window-level shading."""
    measurements = {(row["key"].casefold(), row["variable"]): row
                    for row in evidence["outputs"] if row["status"] == "measured"}
    target = item["target"]
    members = target.get("members", [target])
    windows = {}
    for member in members:
        name = member["name"]
        sunlit, solar = (measurements.get((name.casefold(), variable)) for variable in VARIABLES)
        if not sunlit or not solar:
            continue
        windows[name] = {
            "sunlit_fraction_delta": sunlit["candidate"]["mean"] - sunlit["baseline"]["mean"],
            "transmitted_solar_delta_w": solar["candidate"]["mean"] - solar["baseline"]["mean"],
            "direct_response_observed": sunlit["changed_hours"] > 0 or solar["changed_hours"] > 0,
        }
    return {"target_count": len(members), "measured_count": len(windows), "windows": windows,
            "interpretation": "Use only measured windows to assess shading. Unchanged sunlit fraction and "
                              "transmitted solar power do not support a direct shading benefit at that window."}
