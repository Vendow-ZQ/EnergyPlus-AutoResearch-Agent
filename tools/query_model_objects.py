"""Expose paged EnergyPlus and OpenStudio object queries to the language model."""

from ..energyplus.inspection import query_model_objects


QUERY_MODEL_OBJECTS_TOOL = {
    "name": "query_model_objects",
    "description": "Query objects and references in a registered model or a workbench candidate. "
                   "After inspect_model, filter to evidence that matters for a conclusion. Use field_names to get "
                   "the needed fields from several matching objects as part of the first query.",
    "parameters": {
        "type": "object",
        "properties": {
            "model_id": {"type": "string", "description": "Building model ID returned by list_models."},
            "revision": {"type": "string", "description": "Required when the model has multiple revisions."},
            "candidate_id": {"type": "string", "description": "Candidate ID instead of model_id and revision."},
            "run_id": {"type": "string", "description": "Required for a candidate solver view after translation or simulation."},
            "view": {"type": "string", "enum": ["source", "solver"],
                     "description": "Read the source input (default) or the archived EnergyPlus solver input."},
            "object_type": {"type": "string", "description": "Exact type, e.g. OS:ThermalZone or Zone."},
            "name": {"type": "string", "description": "Exact object name. Matching is case-insensitive."},
            "name_contains": {"type": "string", "description": "Case-insensitive substring of the object name."},
            "object_id": {"type": "string", "description": "Exact ID from a previous object or object reference."},
            "include_fields": {"type": "boolean",
                               "description": "Defaults to true for exact name, object ID, or field_names queries."},
            "field_names": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 12,
                            "description": "Return only these field names. Ignores case and separators, for example "
                                           "'Reporting Frequency' matches reporting_frequency."},
            "offset": {"type": "integer", "minimum": 0, "description": "Use next_offset to read further objects."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Objects per page. Default 10."},
            "field_offset": {"type": "integer", "minimum": 0,
                             "description": "Use next_field_offset with one object ID to read further fields."},
            "field_limit": {"type": "integer", "minimum": 1, "maximum": 60, "description": "Fields per object. Default 30."},
        },
        "required": [],
        "additionalProperties": False,
    },
}
