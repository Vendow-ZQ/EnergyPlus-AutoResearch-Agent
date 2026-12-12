"""Evaluate an added insulation layer on a registered exterior wall."""

from .catalog import ModelError, read_json
from .envelope import TAOYUAN_ENVELOPE_CONFIG, edit_opaque, field, opaque_change, opaque_targets
from .measure_options import candidate


VARIABLE = "Surface Inside Face Conduction Heat Transfer Rate per Area"


def study_options(model, windows, zones):
    approval = read_json(TAOYUAN_ENVELOPE_CONFIG)
    wall = approval["wall_insulation"]
    for target, stack, objects in opaque_targets(model, zones, approval, "Wall", wall["construction"]):
        if target["name"] != wall["surface"] or [item["name"] for item in stack] != wall["layers"]:
            continue
        sources = [obj for obj in objects if obj["name"] == wall["material"] and obj["type"] == "OS:Material"]
        properties = {"conductivity": wall["conductivity_w_mk"], "density": wall["density_kg_m3"],
                      "specificheat": wall["specific_heat_j_kgk"]}
        if len(sources) != 1 or any(field(sources[0], key).get("value") != value for key, value in properties.items()):
            continue
        target.update(material=sources[0]["name"], material_id=sources[0]["id"], layer_index=1,
                      properties=properties, parameter_source=approval["source"], basis=wall["basis"])
        for value in wall["allowed_thickness_m"]:
            yield candidate("wall_insulation", target, "thickness", value, 0.0, "m")


def prepare(model, item, *, legacy):
    return item["target"], item["parameter"]["value"]


def apply(seed, prepared):
    target, thickness = prepared
    return edit_opaque(seed, target, "Wall", "insert", thickness, "wall insulation", "wall construction")


def verify(before, after, prepared, receipt):
    target, thickness = prepared
    old, new, evidence = opaque_change(before, after, target, {"wall"}, receipt)
    position = target["layer_index"]
    if len(new) != len(old) + 1 or new[:position] + new[position + 1:] != old:
        raise ModelError("Wall build changed the existing assembly layers.")
    insulation = new[position]
    if insulation["name"] != receipt["material"] or any(
        insulation["properties"].get(key) != value for key, value in {**target["properties"], "thickness": thickness}.items()
    ):
        raise ModelError("Wall insulation material differs from the approved properties.")
    return {**evidence, "insulation": insulation["name"], "value": thickness, "layer_index": position}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    return (f"在外抹灰下加设 {parameter['value'] * 1000:g} mm 保温，沿用登记模型的保温材料代理。",
            [{"view": "source", "object_id": target["object_id"], "observation": f"外墙服务热区 {target['zone']}。"},
             {"view": "source", "object_id": target["material_id"], "observation": target["basis"]}],
            "检验增设外墙保温能否改变内表面传导热流并降低断电热暴露。")


def diagnostics(item):
    return [(item["target"]["name"], VARIABLE)]
