"""Expose verified experiment model construction."""

from ..energyplus.experiment_models import build_experiment_model
from . import nonempty
from .edit_file import REPLACEMENT_PARAMETERS


BUILD_EXPERIMENT_MODEL_TOOL = {
    "name": "build_experiment_model",
    "description": "Implement selected measures from a saved retrofit plan on a copy of the registered model. "
                   "Returns a numbered candidate after reading back the edits and translating OSW models to IDF. "
                   "The chat interface accepts glazing or a registered roof_insulation option. "
                   "For other supported model fields use an exact source edit and checks.",
    "parameters": {"type": "object", "properties": {
        "model_id": nonempty("Registered baseline model ID."),
        "revision": nonempty("Registered baseline revision."),
        "plan_id": nonempty("Saved retrofit plan ID."),
        "measure_numbers": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1, "maxItems": 8,
                            "description": "One-based positions of the measures being implemented."},
        "candidate_id": nonempty("Optional experiment model number. Auto-assigned if omitted."),
        "roof_insulation": {"type": "object", "properties": {
            "surface_id": nonempty("Exact approved exterior roof OSM surface handle."),
            "thickness_m": {"type": "number", "minimum": 0, "description": "One of this roof's approved thicknesses in meters."},
        }, "required": ["surface_id", "thickness_m"], "additionalProperties": False},
        "glazing": {"type": "array", "minItems": 1, "maxItems": 12, "items": {
            "type": "object", "properties": {
                "window_name": nonempty("Exact OSM fixed or operable SimpleGlazing window name."),
                "u_factor": {"type": "number", "minimum": 0},
                "shgc": {"type": "number", "minimum": 0, "maximum": 1},
                "visible_transmittance": {"type": "number", "minimum": 0, "maximum": 1},
            }, "required": ["window_name", "u_factor", "shgc"], "additionalProperties": False,
        }},
        "source_edit": {"type": "object", "properties": {
            "expected_sha256": nonempty("SHA-256 of the exact source text returned by read_file."),
            "edits": {"type": "array", "minItems": 1, "maxItems": 12, "items": REPLACEMENT_PARAMETERS},
            "checks": {"type": "array", "minItems": 1, "maxItems": 12, "items": {
                "type": "object", "properties": {
                    "view": {"type": "string", "enum": ["source", "solver"]},
                    "object_id": nonempty("Exact object ID returned by the corresponding model view."),
                    "field": nonempty("Field name to read back."),
                    "expected_json": nonempty("Expected field value encoded as JSON, e.g. 0.35 or \"new name\"."),
                }, "required": ["view", "object_id", "field", "expected_json"], "additionalProperties": False,
            }},
        }, "required": ["expected_sha256", "edits", "checks"], "additionalProperties": False},
    }, "required": ["model_id", "revision", "plan_id", "measure_numbers"], "additionalProperties": False},
}
