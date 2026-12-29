"""Taoyuan sliding sash geometry and paired bedroom / balcony mixing."""
from math import dist, isclose
import re

from .building_scope import building_options, describe_group
from .catalog import retrofit_profile, ModelError
from .envelope import field, linked, surface_bindings, unchanged_bindings
from .inspection import input_path, read_input
from .taoyuan_controls import EVENT

DOOR = "Dorm Inner Door Open AC Off"
OVERLAP = "Overlapping Sashes Proxy"
APERTURE = "Clear Aperture Optical Proxy"
POLICIES = {0: "全天关闭", 1: "夜间开启（20:00–08:00）", 2: "全天开启"}
MIXING = "Zone Mixing Current Density Volume Flow Rate"


def value(obj, key):
    return field(obj, key).get("value")


def inventory(path):
    """Reject incomplete sets. The aperture is a heat-balance polygon, never a pane."""
    from .window_shading import vertices
    objects = read_input(path)["objects"]
    index = {o["id"]: o for o in objects}
    osm = path.suffix.lower() == ".osm"
    prefix = "OS:" if osm else ""

    def named(kind):
        return {o["name"]: o for o in objects if o["type"] == prefix + kind}

    always = named("Schedule:Constant").get("Always On Fraction", {})
    if value(always, "value" if osm else "hourlyvalue") != 1:
        raise ModelError("Balcony openings must remain available all year.")
    actuators = named("EnergyManagementSystem:Actuator")
    for actuator in actuators.values():
        component = value(actuator, "actuatedcomponentname" if osm else "actuatedcomponentuniquename")
        if component == "Always On Fraction" or str(component).startswith("AlwaysOpen_"):
            raise ModelError("An actuator could override the permanent exterior opening.")
    windows = named("SubSurface" if osm else "FenestrationSurface:Detailed")
    vents = named("ZoneVentilation:WindandStackOpenArea")
    mixes = named("ZoneMixing")
    ids = [n.removeprefix("Aperture_") for n in windows if n.startswith("Aperture_")]
    if len(ids) != 130 or sum(n.startswith("AlwaysOpen_") for n in vents) != 130:
        raise ModelError("Expected 130 permanent balcony openings.")
    rows = []
    for room in sorted(ids):
        zone = "TZ_" + room
        balcony = zone + "_Balcony"
        vent = vents.get("AlwaysOpen_" + room, {})
        panels = [windows.get(k + room, {}) for k in ("OverlapLeft_", "Aperture_", "OverlapRight_")]
        parent = "surfacename" if osm else "buildingsurfacename"
        wall = linked(panels[1], parent, index)
        location = (linked(linked(wall, "spacename", index), "thermalzonename", index).get("name")
                    if osm else value(wall, "zonename"))
        if (not re.fullmatch(r"F0[1-5]_B5\d\d", room) or location != balcony
                or value(wall, "outsideboundarycondition") != "Outdoors"
                or any(linked(p, parent, index) != wall for p in panels)
                or value(panels[1], "constructionname") != APERTURE
                or (not osm and value(vent, "zoneorspacename") != balcony)
                or value(vent, "openingarea") != 2.94
                or value(vent, "openingareafractionschedulename") != "Always On Fraction"):
            raise ModelError(f"Unverified open balcony boundary: {room}")
        for p, width in zip(panels, (.7, 1.4, .7)):
            points = vertices(p)
            if len(points) != 4 or not all(isclose(a, b, abs_tol=1e-5) for a, b in zip(
                    sorted(dist(x, y) for x, y in zip(points, points[1:] + points[:1])), (width, width, 2.1, 2.1))):
                raise ModelError(f"Sliding sash geometry changed: {room}")
        door = windows.get("GlassDoor_" + room, {})
        partner = windows.get("GlassDoor_" + room + "_Balcony", {})
        if (not door or not partner or value(door, "outsideboundaryconditionobject") != partner["name"]
                or value(partner, "outsideboundaryconditionobject") != door["name"]):
            raise ModelError(f"Missing internal glass door: {room}")
        for stage in (0, 1):
            for side, (dest, src) in enumerate(((balcony, zone), (zone, balcony))):
                mix = mixes.get(f"BalconyTransfer_{room}_{stage}_{side}", {})
                if (value(mix, "zoneorspacename") != dest or value(mix, "sourcezoneorspacename") != src
                        or value(mix, "schedulename") != (DOOR if stage else "Always On Fraction")
                        or value(mix, "designflowratecalculationmethod") != "Flow/Zone"
                        or not (value(mix, "designflowrate") or 0) > 0):
                    raise ModelError(f"Unverified inner-door flow: {room}")
        rows.append(dict(name=door["name"], object_id=door["id"], zone=zone, balcony=balcony,
                         diagnostic_key=zone, baseline_gate=None))
    if sum(value(o, "schedulename") == DOOR for o in mixes.values()) != 260:
        raise ModelError("Unexpected additional door schedule users.")
    return rows


def options(model):
    rows = inventory(input_path(model, "source")[0])
    for item in building_options("natural_ventilation", "130 间宿舍内玻璃门（外窗固定开 50%）",
                                 rows, "inner_door_policy", POLICIES, lambda r: None, "策略编号"):
        item["target"].update(required_scenario=EVENT, basis="0 全天关，1 夜间开，2 全天开。仅控制卧室与阳台之间的玻璃门。")
        item["parameter"]["policy"] = POLICIES[item["parameter"]["value"]]
        yield item


def prepare(item):
    level = item["parameter"]["value"]
    state = {0: "0", 1: "((CurrentTime <= 8) || (CurrentTime > 20))", 2: "1"}[level]
    lines = ["IF (Month == 8) && (DayOfMonth == 9)", "SET InnerDoorOverride = " + state,
             "ELSE", "SET InnerDoorOverride = Null", "ENDIF"]
    return dict(members=item["target"]["members"], schedule=DOOR, value=level, lines=lines)


def describe(item):
    return describe_group(item, "断电期间内玻璃门" + item["parameter"]["policy"] + "，外窗保持 50% 开启。",
                          "仅控制卧室与内阳台的双向附加换气，保留基础交换。",
                          "检查区间混合流量及卧室 SET 变化。")


def registered(model):
    return (model.folder.parent.name == "taoyuan_11a_b_l0"
            and retrofit_profile(model) in {"taoyuan_20261227_r5", "taoyuan_20261227_r6", "taoyuan_20261227_r7"})


def native_panes(model, target):
    """Match the frozen panes to an inventory-checked IDF, excluding open polygons."""
    walls = model["BuildingSurface:Detailed"]
    exterior = {name: obj for name, obj in model["FenestrationSurface:Detailed"].items()
                if obj["surface_type"] == "Window"
                and walls[obj["building_surface_name"]]["outside_boundary_condition"] == "Outdoors"}
    openings = {name for name, obj in exterior.items() if obj["construction_name"] == APERTURE}
    members = {m["name"]: m for m in target["members"]}
    if (not openings or any(not n.startswith("Aperture_") for n in openings)
            or set(exterior) - openings != set(members)
            or not len(members) == len(target["members"]) == target["count"]):
        raise ModelError("Frozen panes and exterior glazing scope differ.")
    sashes = {side + name.removeprefix("Aperture") for name in openings for side in ("OverlapLeft", "OverlapRight")}
    if sashes != {name for name, m in members.items() if "assembly" in m}:
        raise ModelError("Incomplete sliding sash pairs.")
    layers = model["Construction"].get(OVERLAP, {})
    if (len(layers) != 3 or layers.get("outside_layer") not in model["WindowMaterial:Glazing"]
            or layers.get("layer_2") not in model["WindowMaterial:Gas"]
            or layers.get("layer_3") not in model["WindowMaterial:Glazing"]):
        raise ModelError("Expected a glazing/gas/glazing sliding sash assembly.")
    for name, member in members.items():
        surface = exterior[name]
        parent = surface["building_surface_name"]
        if walls[parent]["zone_name"].upper() != member["zone"].upper():
            raise ModelError("Glazing zone mismatch.")
        construction = surface["construction_name"]
        if name in sashes:
            side, room = name.split("_", 1)
            if (construction != OVERLAP or member["assembly"] != side
                    or exterior["Aperture_" + room]["building_surface_name"] != parent):
                raise ModelError("Sliding sash binding changed.")
        else:
            stack = model["Construction"][construction]
            props = model["WindowMaterial:SimpleGlazingSystem"].get(stack["outside_layer"])
            if (len(stack) != 1 or not props or member["glazing"] != dict(
                    u_factor=props["u_factor"], shgc=props["solar_heat_gain_coefficient"],
                    visible_transmittance=props.get("visible_transmittance"))):
                raise ModelError("Simple glazing mismatch.")
    return set(members)


def verify(before, after, prepared, receipt):
    members = inventory(after)
    if {r["name"] for r in members} != {r["name"] for r in prepared["members"]}:
        raise ModelError("Inner door coverage changed.")
    def flows(path):
        return {o["name"]: tuple(f["value"] for f in o["fields"] if f["field"] != "Handle")
                for o in read_input(path)["objects"] if o["type"].removeprefix("OS:") in
                ("ZoneMixing", "ZoneVentilation:WindandStackOpenArea", "ZoneVentilation:DesignFlowRate")}

    if flows(before) != flows(after):
        raise ModelError("Door policy changed a flow object instead of its schedule.")

    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    objects = read_input(after)["objects"]

    def ems(kind, name):
        matches = [o for o in objects if o["type"].removeprefix("OS:") == "EnergyManagementSystem:" + kind
                   and o["name"] == name]
        if len(matches) != 1:
            raise ModelError(f"Missing or duplicated inner-door control: {name}")
        return [str(f["value"]).strip() for f in matches[0]["fields"] if f["value"] is not None]

    actuator = ems("Actuator", "InnerDoorOverride")
    lines = ems("Program", "InnerDoorPolicy")
    manager = ems("ProgramCallingManager", "InnerDoorManager")
    if (DOOR not in actuator or "Schedule Value" not in actuator or "Schedule:Year" not in actuator
            or "BeginZoneTimestepBeforeInitHeatBalance" not in manager or "InnerDoorPolicy" not in manager
            or lines[-5:] != prepared["lines"] or receipt["policy"] != prepared["value"]):
        raise ModelError(f"Inner-door EMS mismatch: {actuator}, {lines}, {manager}")
    return dict(target_count=len(members), value=prepared["value"], exterior_open_fraction=.5)


def windows(path, simple, exterior, *, include_openings=False):
    rooms = inventory(path)
    members = list(simple)
    zones = {r["name"].removeprefix("GlassDoor_"): r["balcony"] for r in rooms}
    for obj in exterior:
        name = obj["name"]
        role, _, room = name.partition("_")
        if role not in ("OverlapLeft", "OverlapRight", "Aperture"):
            continue
        if role == "Aperture" and not include_openings:
            continue
        if room not in zones or value(obj, "constructionname") != (APERTURE if role == "Aperture" else OVERLAP):
            raise ModelError(f"Unexpected balcony window: {name}")
        members.append(dict(name=name, object_id=obj["id"], zone=zones[room], assembly=role,
                            glazing=dict(u_factor=None, shgc=None, visible_transmittance=None)))
    return members
