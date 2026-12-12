"""Expose candidate creation through the tool registry."""

from ..energyplus.candidates import create_model_candidate


CREATE_MODEL_CANDIDATE_TOOL = {
    "name": "create_model_candidate",
    "description": "Copy a registered model revision and its workflow dependencies into a new editable workbench candidate.",
    "parameters": {"type": "object", "properties": {
        "model_id": {"type": "string", "description": "Registered model_id from list_models."},
        "revision": {"type": "string", "description": "Registered revision, required when the model has several."},
        "candidate_id": {"type": "string", "description": "Unique local ID for this candidate."},
    }, "required": ["model_id", "candidate_id"], "additionalProperties": False},
}
