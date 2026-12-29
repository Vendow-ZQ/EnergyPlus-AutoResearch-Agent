"""Set and verify window glazing in OpenStudio and translated inputs."""

from collections import Counter
import json
from hashlib import sha256
from pathlib import Path

from . import inner_balcony
from .building_scope import describe_group, grouped, require_coverage
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .candidates import open_candidate
from .catalog import ModelError, ModelRevision
from .inspection import field_key, input_path, read_input
from .openstudio_edit import edit_seed
from ..workspace import candidate_lock, candidate_path, display_path, fingerprint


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


def building_windows(model, *, include_openings=False):
    seed, stage = input_path(model, "source")
    if stage != "openstudio_seed" or model.entry.suffix.casefold() != ".osw":
        return []
    windows = selectable_windows(model)
    exterior = exterior_windows(seed)
    if inner_balcony.registered(model):
        windows = inner_balcony.windows(seed, windows, exterior, include_openings=include_openings)
        if not include_openings:
            exterior = [o for o in exterior if not o["name"].startswith("Aperture_")]
    if {obj["id"] for obj in exterior} != {item["object_id"] for item in windows}:
        return []
    return windows


def member_baseline(row):
    return row["glazing"]["shgc"]


WINTER = Path(__file__).resolve().parents[1] / "configs/cases/glazing_winter.json"
PROPERTIES = ("u_factor", "shgc", "visible_transmittance")


def winter_products():
    rows = json.loads(WINTER.read_text())
    rows.extend(json.loads(WINTER.with_name("glazing_factorial.json").read_text())["additional_products"])
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ModelError("Expected distinct winter product IDs.")
    for r in rows:
        if (not all(r.get(k) for k in ("assembly", "basis", "source", "reference", "manufacturer", "name"))
                or "winter" not in r["basis"].lower() or not r["source"].startswith("https://")
                or not all(type(r[k]) in (float, int) for k in PROPERTIES)
                or not (0 < r["u_factor"] < 7 and 0 < r["shgc"] < 1 and 0 < r["visible_transmittance"] <= 1)):
            raise ModelError("Incomplete or invalid glazing product.")
    return rows


def screening(u, s, v, limits):
    # EnergyPlus 25.2 Material.cc, SimpleGlazing, branches used by this design only.
    if not ((0 < u <= 3.4 or 4.5 < u < 7) and .15 < s < 1 and 0 < v < 1
            and abs(100*v-round(100*v)) < 1e-8):
        raise ModelError("Outside audited glazing ranges.")
    # U=3.4 is the exact low-side endpoint in the interpolation branch.
    if u > 4.5:
        solar = .939998*s*s+.20332*s if s < .7206 else 1.30415*s-.30515
    else:
        solar = .085775*s*s+.963954*s-.084958
    from math import log
    ri = 1/(.359073*log(u)+6.949915 if u < 5.85 else 1.788041*u-2.886625)
    layer = 1/u-ri-1/(.025342*u+29.163853)
    d = s-solar
    if u > 4.5:
        inside = 1/(29.436546*d**3-21.943415*d*d+9.945872*d+7.426151)
        outside = 1/(2.225824*d+20.577080)
    else:
        inside = 1/(199.8208128*d**3-90.639733*d*d+19.737055*d+6.766575)
        outside = 1/(5.763355*d+20.541528)
    absorbed = d*(outside+layer+inside)/(outside+.5*layer)
    reflected = 1-solar-absorbed
    lower = limits[str(round(v*100))]
    upper = 1-limits[str(100-round(v*100))]
    return dict(minimum=lower, maximum=round(upper,6), direct=round(solar,6),
                resistance=round(layer,6), absorbed=round(absorbed,6), reflected=round(reflected,6),
                energy_ok=s >= lower, equivalent_ok=(layer > 0 and absorbed >= 0 and reflected >= 0
                                                    and lower <= solar <= min(s,upper)))


def factorial_grid():
    from itertools import product
    config = json.loads(WINTER.with_name("glazing_factorial.json").read_text())
    tol, limits = config["tolerance"], config["solar_min"]
    levels = config["levels"]
    if (len(levels) != 3 or len(tol) != 3
            or any(len(axis) != 3 or t <= 0 or min(axis[1]-axis[0], axis[2]-axis[1]) <= 2*t
                   for axis, t in zip(levels, tol))):
        raise ModelError("Expected three ordered, non-overlapping bands for each glazing property.")
    rows = winter_products()
    for n, point in enumerate(product(*levels)):
        check = screening(*point, limits)
        matches = []
        for p in rows:
            xyz = tuple(p[k] for k in PROPERTIES)
            delta = [round(abs(x-y)/t,10) for x,y,t in zip(xyz,point,tol,strict=True)]
            if max(delta) <= 1 and screening(*xyz,limits)["equivalent_ok"]:
                matches.append((sum(d*d for d in delta),p["id"],p))
        best = min(matches)[2] if matches and check["equivalent_ok"] else None
        yield dict(cell="ABC"[n//9]+str(n%9+1), target=point, tolerance=tol, **check, representative=best)


def parametric_grid():
    """Whole-assembly targets. Labels describe analogies, not certified layer stacks."""
    from itertools import product
    from math import isclose
    config = json.loads(WINTER.with_name("glazing_parametric.json").read_text())
    levels = config["levels"]
    if len(levels) != 3 or any(len(a) != 3 or not a[0] < a[1] < a[2]
                               or not isclose(2*a[1], a[0]+a[2]) for a in levels):
        raise ModelError("Expected three increasing, evenly spaced levels per axis.")
    for index, point in enumerate(product(*levels)):
        group, j = divmod(index, 9)
        cell = "ABC"[group]+str(j+1)
        check = screening(*point, config["solar_min"])
        role = "机理对照" if cell in config["boundary"] else "构造类比"
        if not check["equivalent_ok"]:
            role = "模型冲突"
        glass = dict(id=f"glass-{config['version']}-{cell}", cell=cell, kind="parametric",
                     name=config["names"][group][j], role=role,
                     assembly=config["thermal"][group]+"，"+config["optical"][j],
                     basis="等效玻璃系统参数。材料名称仅表示性能类比，未验证制造或安装。",
                     **dict(zip(PROPERTIES, point, strict=True)))
        yield dict(cell=cell, target=point, glass=glass, **check)


def representative_glazing():
    return [c["glass"] for c in parametric_grid() if c["equivalent_ok"]]


def search_glazing(model):
    """Collapse VT only for the two audited thermal models. Keep frozen IDs valid."""
    products = representative_glazing()
    config = json.loads(WINTER.with_name("glazing_parametric.json").read_text())
    expected = config["thermal_search_idf_sha256"].get(model.folder.name)
    if not expected or fingerprint(input_path(model, "solver")[0]) != expected:
        return products
    by_pair = {}
    for glass in products:
        key = glass["u_factor"], glass["shgc"]
        if key not in by_pair or glass["visible_transmittance"] > by_pair[key]["visible_transmittance"]:
            by_pair[key] = glass
    return list(by_pair.values())


def registered_glass(p):
    return p in (representative_glazing() if p.get("kind") == "parametric" else winter_products())


def product_id(product):
    raw = json.dumps(product, sort_keys=True, separators=(",", ":")).encode()
    return "window_glazing-" + sha256(raw).hexdigest()[:14]


def product_label(p):
    prefix = p["cell"]+" "+p["role"] if p.get("kind") == "parametric" else p["manufacturer"]
    return (f"{prefix} {p['name']} · U {p['u_factor']:.2f} W/(m²·K) · "
            f"SHGC {p['shgc']:.2f} · VT {p['visible_transmittance']:.2f}")


def whole_building_options(model):
    from .measure_options import candidate
    members = sorted(building_windows(model), key=lambda row: row["object_id"])
    if not members:
        return
    target = dict(object_id="whole-building-window_glazing", name="全楼外窗", scope="whole_building",
                  count=len(members), members=members)
    original = sorted({member_baseline(row) for row in members if member_baseline(row) is not None})
    if any("assembly" in row for row in members):
        target["name"] = "全楼外窗玻璃（含重叠窗扇等效面，排除常开洞口和内门）"
        original = [None]
    for product in search_glazing(model):
        if all(all(row["glazing"][k] == product[k] for k in PROPERTIES) for row in members):
            continue
        item = candidate("window_glazing", target, "shgc", product["shgc"], original[0], "1")
        item["id"] = product_id(product)
        item["parameter"]["product"] = product
        item["parameter"]["design_cell"] = product["cell"]
        if len(original) > 1:
            item["parameter"]["baseline_max"] = original[-1]
        yield item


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
        product = operation["parameter"].get("product")
        if whole_building:
            expected = building_windows(model)
            require_coverage(members, expected)
            if product is None and any("assembly" in r for r in members):
                raise ModelError("Detailed sliding glazing requires a complete product.")
            if product is not None:
                valid = (registered_glass(product) and operation["id"] == product_id(product)
                         and ("cell" not in product or operation["parameter"].get("design_cell") == product["cell"])
                         and value == product["shgc"] and operation["parameter"]["name"] == "shgc"
                         and operation["parameter"]["unit"] == "1")
            else:
                valid = (value in (i / 20 for i in range(4, 13))
                         and not any(value == member["glazing"]["shgc"] for member in expected))
            if members != sorted(expected, key=lambda member: member["object_id"]) or not valid:
                raise ModelError("Whole-building glazing parameters or evidence do not match the frozen model.")
        elif product is not None:
            raise ModelError("Product replacement requires the complete exterior scope.")
        operation = [{"window_name": row["name"], "object_id": row["object_id"],
                      **({k: product[k] for k in PROPERTIES} if product else
                         {"shgc": value, "u_factor": row["glazing"]["u_factor"]})} for row in members]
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
    return {"windows": operation, "whole_building": whole_building,
            "inner_balcony": whole_building and inner_balcony.registered(model)}


def apply(seed, operations):
    return edit_seed(seed, "set_window_glazing.rb", operations)


def _glazing_values(binding):
    layers = binding.get("materials", [])
    if (binding.get("construction") == inner_balcony.OVERLAP and
            [m["type"].removeprefix("OS:") for m in layers] ==
            ["WindowMaterial:Glazing", "WindowMaterial:Gas", "WindowMaterial:Glazing"]):
        return {"assembly": inner_balcony.OVERLAP}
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
            names = {obj["name"] for obj in exterior_windows(path)}
            if operations.get("inner_balcony"):
                inner_balcony.inventory(path)
                names = {name for name in names if not name.startswith("Aperture_")}
            if names != {name for _, name in keys}:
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
            if (window["status"] != ("unchanged" if window["before"] == window["after"] else "edited") or window["after"]["shgc"] != wanted["shgc"]
                    or window["after"]["u_factor"] != wanted["u_factor"]
                    or window["after"]["visible_transmittance"] != wanted.get("visible_transmittance", window["before"].get("visible_transmittance"))):
                raise ModelError("An exterior window does not match the requested SHGC, U-value and VT.")
        result["target_count"] = len(windows)
    return result


def describe(item):
    parameter = item["parameter"]
    target = item["target"]
    if grouped(item):
        if product := parameter.get("product"):
            return describe_group(item, f"全楼 {target['count']} 个外窗玻璃面统一采用 {product_label(product)}，{product['assembly']}。",
                                  "该外窗属于冻结的整栋改造范围。", "检验整组玻璃性能变化对所选热区的影响。")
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
