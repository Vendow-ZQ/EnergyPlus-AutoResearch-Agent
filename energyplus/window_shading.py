"""Whole-building exterior shading discovery, construction and independent readback."""

from math import hypot, isclose

from .building_scope import building_options, grouped, describe_group, require_coverage
from .catalog import ModelError, read_json
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .glazing import exterior_windows
from .inspection import field_key, read_input
from .openstudio_edit import edit_seed
from . import exterior_shade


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
    # Evaluation scope may filter applicability, never the actual intervention.
    for item in whole_building_options(model):
        members = item["target"]["members"]
        if zones is not None and not any(r["zone"].casefold() in
                {z.casefold() for zone in zones for z in (zone,zone+"_Balcony")} for r in members):
            continue
        if windows is not None and not {w["object_id"] for w in windows}.intersection(r["object_id"] for r in members):
            continue
        yield item


def member_baseline(row):
    return None if "existing" in row else 0.0


def whole_building_options(model):
    yield from exterior_shade.options(model)


def legacy_overhangs(model):
    """Replay only previously frozen overhang records using the original member layout."""
    members,_ = exterior_shade.inventory(model)
    from .glazing import building_windows
    old = {w["object_id"]:w for w in building_windows(model, include_openings=True)}
    if set(old) != {m["object_id"] for m in members}:
        raise ModelError("Historical exterior window inventory differs.")
    for row in members:
        old[row["object_id"]].update({k:row[k] for k in ("parent","parent_id","top_edge","outward_xy","facade_azimuth_deg")})
        old[row["object_id"]]["basis"] = "Opaque full-width horizontal overhang sensitivity case; depth is a design assumption."
    yield from building_options("window_shading","全楼外窗水平挑檐",list(old.values()),"overhang_depth",
                                read_json(exterior_shade.LIBRARY)["depths_m"],member_baseline,"m")


def prepare(model, item, *, legacy):
    depth = item["parameter"]["value"]
    if grouped(item):
        choices = legacy_overhangs(model) if item["parameter"]["name"] == "overhang_depth" else whole_building_options(model)
        approved = next((o for o in choices if o["id"] == item["id"]), None)
        if approved:
            require_coverage(item["target"]["members"],approved["target"]["members"])
        if not approved or any(item[k] != approved[k] for k in ("target", "parameter")):
            raise ModelError("Overhang coverage or depth differs from the registered geometry.")
        if "shade" in item["parameter"]:
            return exterior_shade.prepare(item)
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
    world = any(obj["type"] == "GlobalGeometryRules" and
                str(field(obj,"coordinatesystem").get("value")).casefold()=="world" for obj in after_objects)
    window_kind = "OS:SubSurface" if osm else "FenestrationSurface:Detailed"
    windows = {obj["name"]: obj for obj in after_objects if obj["type"] == window_kind}
    shades = {obj["name"]: obj for obj in after_objects if obj["type"] in types}
    if len(shades) != sum(obj["type"] in types for obj in after_objects):
        raise ModelError("Duplicate overhang geometry.")
    assembly = isinstance(prepared, dict) and "shade" in prepared
    multiple = assembly or isinstance(prepared, list)
    targets = prepared["windows"] if assembly else prepared if multiple else [prepared]
    members = prepared["members"] if assembly else targets
    receipts = receipt["windows"] if multiple else [receipt]
    if multiple:
        require_coverage(exterior_windows(after), members, key="name")
        if assembly:
            require_coverage(exterior_windows(before),members,key="name")
            if "origin" in members[0]:
                expected = exterior_shade.prepare(dict(target=dict(members=members),
                                                       parameter=dict(shade=prepared["shade"])))
                if expected != prepared:
                    raise ModelError("Incomplete shade assignment or changed geometry.")
            if "origin" in members[0]:
                for row in members:
                    win = windows[row["name"]]
                    parent = linked(win,"surfacename" if osm else "buildingsurfacename",index)
                    origin = surface_frame(parent,index,osm,world)
                    points = [exterior_shade.transform(p,origin) for p in vertices(win)]
                    top,sill = exterior_shade.rectangle(points,row["outward_xy"],row["name"])
                    if (parent["name"] != row["parent"] or abs(sill-row["sill"])>exterior_shade.EPS or
                            exterior_shade.signature(top)!=exterior_shade.signature(row["top_edge"])):
                        raise ModelError(f"Window position changed: {row['name']}")
            old = {w["name"]:vertices(w) for w in exterior_windows(before)}
            if any(old.get(w["name"]) != vertices(w) for w in exterior_windows(after)):
                raise ModelError("Shading changed an exterior opening.")
    if len(receipts) != len(targets):
        raise ModelError("Incomplete overhang receipt.")
    results = []
    for target, entry in zip(targets, receipts, strict=True):
        shade, window = shades.get(entry["shade"]), windows.get(target["name"])
        if not shade or not window or (shade["type"], shade["name"]) not in modified:
            raise ModelError("Missing window or assigned overhang.")
        if assembly and field(shade, "transmittanceschedulename").get("value"):
            raise ModelError("Expected opaque fixed shading.")
        identity = (shade["type"], shade["name"])
        if old := target.get("replace"):
            if old["name"] != shade["name"] or identity not in original:
                raise ModelError("A planned resize did not preserve the original plate.")
            previous = original.pop(identity)
            if osm:
                previous = [exterior_shade.transform(p,old["origin"]) for p in previous]
        points = modified.pop(identity)
        if target.get("replace"):
            if osm:
                origin = old["origin"]
            elif shade["type"] == "Shading:Zone:Detailed":
                origin = surface_frame(linked(shade,"basesurfacename",index),index,False,world)
                previous = [exterior_shade.transform(p,origin) for p in previous]
            else:
                origin = [0]*4
            points = [exterior_shade.transform(p,origin) for p in points]
            if exterior_shade.signature(previous) != exterior_shade.signature(old["points"]):
                raise ModelError("Original shade geometry changed.")
        results.append(check_geometry(window, shade, points, target, entry, index, osm, world))
    if modified != original:
        raise ModelError("Pre-existing shading changed.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    if multiple:
        result = {"value": targets[0]["depth"], "target_count": len(members), "shades": results}
        if assembly:
            result.update(shade=prepared["shade"])
        return result
    return results[0]


def surface_frame(parent, index, osm, world):
    if world:
        return [0]*4
    space = linked(parent,"spacename" if osm else "zonename",index)
    if not space:
        raise ModelError("Unresolved window coordinate system.")
    return exterior_shade.frame(space)


def check_geometry(window, shade, points, prepared, receipt, index, osm, world=False):
    def rounded(items):
        return sorted(tuple(round(coord, 6) for coord in point) for point in items)
    if rounded(points) != rounded(prepared["vertices"]):
        raise ModelError("Overhang coordinates differ from the approved geometry.")
    parent = linked(window, "surfacename" if osm else "buildingsurfacename", index)
    wall_points = vertices(parent)
    if "origin" in prepared:
        origin = surface_frame(parent,index,osm,world)
        wall_points = [exterior_shade.transform(p,origin) for p in wall_points]
    if parent.get("name") != prepared["parent"] or any(not isclose(a, b, abs_tol=1e-6)
                                                     for a, b in zip(outward(wall_points), prepared["outward_xy"])):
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
        if prepared.get("replace"):
            if base.get("name") != prepared["parent"]:
                raise ModelError("Existing shade assigned to another wall.")
        elif not base or linked(base, "spacename", index).get("name") != receipt["space"]:
            raise ModelError(f"EnergyPlus overhang base is outside the window space: {base.get('name')}.")
    return {"value": prepared["depth"], "shade": shade["name"], "geometry": points,
            "parent": parent["name"], "facade_azimuth_deg": prepared["facade_azimuth_deg"]}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    if "shade" in parameter:
        return describe_group(item, f"全楼外窗设置 {parameter['value']:g} m {parameter['shade']['name']}。",
                              target["basis"] + " 调整已有同向板总深度，保留其余遮阳。", "比较匹配的受晒比例、透射太阳辐射和 SET。")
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
