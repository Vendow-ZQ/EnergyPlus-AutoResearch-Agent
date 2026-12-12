"""Validate and read back an EnergyPlus CondFD temperature–enthalpy material."""

from math import isfinite

from .catalog import ModelError
from .inspection import field_key, read_input


def validate_material(material):
    points = material["temperature_enthalpy"]
    numbers = ["thickness_m", "conductivity_w_mk", "density_kg_m3", "specific_heat_j_kgk"]
    if any(not isfinite(material[key]) or material[key] <= 0 for key in numbers):
        raise ModelError("PCM thickness, conductivity, density and heat capacity must be finite and positive.")
    if (len(points) < 3 or any(not isfinite(t) or not isfinite(h) for t, h in points)
            or any(b[0] <= a[0] or b[1] < a[1] for a, b in zip(points, points[1:]))):
        raise ModelError("PCM temperature must increase strictly and enthalpy must be nondecreasing.")
    return material


def phase_change_idf(material):
    validated = validate_material(material)
    points = [str(value) for point in validated["temperature_enthalpy"] for value in point]
    return ",\n  ".join(("MaterialProperty:PhaseChange", validated["name"], "0", *points)) + ";\n"


def verify_phase_change(path, material, target):
    validate_material(material)
    objects = read_input(path)["objects"]
    matches = [obj for obj in objects if obj["type"] == "MaterialProperty:PhaseChange" and obj["name"] == material["name"]]
    surfaces = [obj for obj in objects if obj["type"] == "BuildingSurface:Detailed" and obj["name"] == target]
    if len(surfaces) != 1:
        raise ModelError("The approved PCM test surface is missing or ambiguous.")
    surface = surfaces[0]
    index = {obj["id"]: obj for obj in objects}
    fields = {field_key(field["field"]): field for field in surface["fields"]}
    construction = index[fields["constructionname"]["references"][0]["id"]]
    layer_refs = [ref for field in construction["fields"] for ref in field.get("references", [])]
    algorithms = {field["value"] for obj in objects if obj["type"] == "HeatBalanceAlgorithm" for field in obj["fields"]}
    if (len(matches) != 1 or "ConductionFiniteDifference" not in algorithms
            or not layer_refs or layer_refs[0]["name"] != material["name"]):
        raise ModelError("The test surface, PCM layer or CondFD algorithm is missing in the solver input.")
    layer = index[layer_refs[0]["id"]]
    data = {field_key(field["field"]): field["value"] for field in layer["fields"]}
    expected = {"thickness": material["thickness_m"], "conductivity": material["conductivity_w_mk"],
                "density": material["density_kg_m3"], "specificheat": material["specific_heat_j_kgk"]}
    samples = [field["value"] for field in matches[0]["fields"] if "." in field["field"]]
    if any(data.get(key) != value for key, value in expected.items()) or samples != [
        value for point in material["temperature_enthalpy"] for value in point
    ]:
        raise ModelError("Solver PCM properties or temperature–enthalpy curve do not match the input.")
    return {"surface": target, "construction": construction["name"], "material": material, "algorithm": "CondFD"}
