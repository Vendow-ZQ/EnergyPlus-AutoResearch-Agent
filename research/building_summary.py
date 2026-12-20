"""Compact geometry and construction evidence from the actual outage input."""
from collections import Counter
from math import atan2, degrees, sqrt

from ..energyplus.catalog import ModelError
from ..energyplus.native import convert_idf, energyplus_executable
from ..workspace import fingerprint


def geometry(surface):
    vertices = [(v["vertex_x_coordinate"], v["vertex_y_coordinate"], v["vertex_z_coordinate"])
                for v in surface["vertices"]]
    x = y = z = 0
    for a, b in zip(vertices, vertices[1:] + vertices[:1]):
        x += a[1]*b[2] - a[2]*b[1]
        y += a[2]*b[0] - a[0]*b[2]
        z += a[0]*b[1] - a[1]*b[0]
    area = sqrt(x*x+y*y+z*z) / 2
    if area <= 0:
        raise ModelError("Degenerate surface in solver model.")
    return area, degrees(atan2(x, y)) if abs(x)+abs(y) > 1e-8 else None


def describe_solver(data, zones):
    targets = {zone.upper(): {"outdoors": [], "adjacent_zones": set()} for zone in zones}
    building = next(iter(data["Building"].values()))
    rules = next(iter(data["GlobalGeometryRules"].values()))
    north = building.get("north_axis", 0)
    surfaces = data["BuildingSurface:Detailed"]
    counts = Counter()
    for name, surf in surfaces.items():
        zone = surf["zone_name"]
        boundary = surf["outside_boundary_condition"]
        if boundary == "Outdoors":
            counts[surf["surface_type"], surf["construction_name"]] += 1
        selected = targets.get(zone.upper())
        if selected is None:
            continue
        if boundary == "Surface":
            neighbor = surfaces[surf["outside_boundary_condition_object"]]["zone_name"]
            if zone != neighbor:
                selected["adjacent_zones"].add(neighbor)
        if boundary == "Outdoors":
            area, azimuth = geometry(surf)
            if azimuth is not None:
                if rules.get("vertex_entry_direction") == "Clockwise":
                    azimuth += 180
                if rules.get("coordinate_system", "Relative") == "Relative":
                    azimuth += north + data["Zone"][zone].get("direction_of_relative_north", 0)
                azimuth = round(azimuth % 360, 2) % 360
            selected["outdoors"].append(dict(name=name, type=surf["surface_type"], gross_m2=round(area, 3),
                                             azimuth_deg=azimuth))
    for zone, entry in targets.items():
        entry["adjacent_zones"] = sorted(entry["adjacent_zones"])
        entry["multiplier"] = data["Zone"][zone].get("multiplier", 1)
    totals = []
    for (role, construction), n in sorted(counts.items()):
        stack = data["Construction"][construction]
        layers = [stack.get("outside_layer")] + [stack[k] for k in sorted(
            (k for k in stack if k.startswith("layer_")), key=lambda k: int(k.split("_")[1]))]
        totals.append(dict(type=role, count=n, construction=construction, outside_to_inside=layers))
    return dict(thermal_zones=len(data["Zone"]), spaces=len(data.get("Space", {})), north_axis_deg=north,
                exterior=totals, evaluation=targets)


def from_run(run):
    _, path = run.artifact_paths()
    return {"idf_sha256": fingerprint(path), **describe_solver(convert_idf(path, energyplus_executable()), run.zones)}
