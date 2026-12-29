"""Shared construction and material read-back across OpenStudio and EnergyPlus."""

from pathlib import Path

from .catalog import retrofit_profile, ModelError
from .inspection import field_key, input_path, read_input
from .openstudio_edit import edit_seed


TAOYUAN_ENVELOPE_CONFIG = Path(__file__).resolve().parents[1] / "configs/cases/taoyuan_envelope_retrofits.json"


def field(obj: dict, key: str) -> dict:
    return next((item for item in obj.get("fields", []) if field_key(item["field"]) == key), {})


def linked(obj: dict, key: str, index: dict) -> dict:
    refs = field(obj, key).get("references", [])
    return index.get(refs[0]["id"], {}) if len(refs) == 1 else {}


def layers(construction: dict, index: dict) -> list[dict]:
    return [index[ref["id"]] for item in construction["fields"]
            if field_key(item["field"]).startswith(("layer", "outsidelayer"))
            for ref in item.get("references", [])]


def surface_bindings(path: Path) -> dict:
    """Capture effective material stacks for surfaces and other named construction users."""
    objects = read_input(path)["objects"]
    index = {obj["id"]: obj for obj in objects}
    bindings = {}
    for obj in objects:
        construction = linked(obj, "constructionname", index)
        if not construction:
            continue
        materials = []
        for material in layers(construction, index):
            properties = {field_key(item["field"]): item["value"] for item in material["fields"]
                          if field_key(item["field"]) not in {"handle", "name"}}
            materials.append({"name": material["name"], "type": material["type"], "properties": properties})
        bindings[obj["type"], obj["name"]] = {"construction": construction["name"], "materials": materials}
    return bindings


def unchanged_bindings(original, modified, excluded=()):
    differences = [name for kind, name in original.keys() | modified.keys()
                   if (kind, name) not in excluded and original.get((kind, name)) != modified.get((kind, name))]
    if differences:
        raise ModelError(f"Other construction bindings changed: {', '.join(sorted(differences)[:5])}.")


def opaque_operation(target, kind, operation, value, material_label, construction_label):
    return {
        "surface_id": target["object_id"], "surface_type": kind, "construction": target["construction"],
        "material": target["material"], "layer_index": target["layer_index"], "operation": operation,
        "value": value, "material_label": material_label, "construction_label": construction_label,
    }


def edit_opaque(seed, target, kind, operation, value, material_label, construction_label):
    return edit_seed(seed, "opaque_edit.rb", opaque_operation(target, kind, operation, value, material_label, construction_label))


def edit_opaque_group(seed, targets, kind, operation, value, material_label, construction_label):
    return edit_seed(seed, "opaque_edit.rb", {"surfaces": [
        opaque_operation(target, kind, operation, value, material_label, construction_label) for target in targets
    ]})


def approved_revision(model, config):
    return (model.folder.parent.name == config["model_id"]
            and retrofit_profile(model) in (config["revision"], *config.get("compatible_revisions", [])))


def opaque_targets(model, zones, approval, surface_type, construction_name):
    if not approved_revision(model, approval):
        return
    seed, stage = input_path(model, "source")
    if stage != "openstudio_seed" or model.entry.suffix.casefold() != ".osw":
        return
    objects = read_input(seed)["objects"]
    index = {obj["id"]: obj for obj in objects}
    scope = {zone.casefold() for zone in zones} if zones is not None else None
    for obj in objects:
        if (obj["type"] != "OS:Surface" or field(obj, "surfacetype").get("value") != surface_type
                or field(obj, "outsideboundarycondition").get("value") != "Outdoors"):
            continue
        construction = linked(obj, "constructionname", index)
        if construction.get("name") != construction_name:
            continue
        space = linked(obj, "spacename", index)
        zone = linked(space, "thermalzonename", index)
        if zone.get("name") and (scope is None or zone["name"].casefold() in scope):
            target = {"name": obj["name"], "object_id": obj["id"], "space": space["name"], "zone": zone["name"],
                      "construction": construction["name"]}
            yield target, layers(construction, index), objects


def surface_inventory(path):
    objects = read_input(path)["objects"]
    index = {obj["id"]: obj for obj in objects}
    names = {}
    for obj in objects:
        if obj["type"] in {"OS:Surface", "BuildingSurface:Detailed"}:
            names.setdefault(obj["name"], []).append(obj)
    return index, names


def surface_zone(path, target, allowed_types, *, inventory=None):
    index, names = inventory or surface_inventory(path)
    osm = path.suffix.casefold() == ".osm"
    kind = "OS:Surface" if osm else "BuildingSurface:Detailed"
    valid = [obj for obj in names.get(target["name"], ()) if obj["type"] == kind
             and str(field(obj, "surfacetype").get("value")).casefold() in allowed_types
             and str(field(obj, "outsideboundarycondition").get("value")).casefold() == "outdoors"]
    if len(valid) != 1:
        raise ModelError("Missing approved exterior surface in the verification input.")
    surface = valid[0]
    space = linked(surface, "spacename", index)
    zone = linked(space, "thermalzonename", index) if osm else linked(surface, "zonename", index) or linked(space, "zonename", index)
    if zone.get("name", "").casefold() != target["zone"].casefold():
        raise ModelError("Exterior surface no longer belongs to the approved thermal zone.")
    return kind, surface["name"]


def opaque_change(before, after, target, types, receipt):
    surface_zone(before, target, types)
    key = surface_zone(after, target, types)
    original, modified = surface_bindings(before), surface_bindings(after)
    old, new = original.get(key), modified.get(key)
    unchanged_bindings(original, modified, {key})
    if not old or not new or old["construction"] != target["construction"] or new["construction"] != receipt["construction"]:
        raise ModelError("The target surface does not bind the expected isolated construction.")
    shared = sum(k != key and row["construction"] == old["construction"] for k, row in original.items())
    return old["materials"], new["materials"], {"construction": new["construction"], "previous_construction_users_unchanged": shared}
