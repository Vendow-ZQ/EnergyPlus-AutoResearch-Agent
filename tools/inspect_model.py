"""Expose model and workflow inspection to the language model."""

from ..energyplus.inspection import inspect_model


INSPECT_MODEL_TOOL = {
    "name": "inspect_model",
    "description": "Start here for model health checks. Read model inventory, workflow, dependencies, run dates, "
                   "timestep, simulation controls and output meters without running the model. Use both views to "
                   "compare configured OpenStudio inputs with archived EnergyPlus inputs in one call.",
    "parameters": {
        "type": "object",
        "properties": {
            "model_id": {"type": "string", "description": "Use the model_id field from list_models. Pass the revision separately."},
            "revision": {"type": "string", "description": "Required when the model has multiple revisions."},
            "view": {"type": "string", "enum": ["source", "solver", "both"],
                     "description": "Choose source (default), the archived solver input, or both views in one call."},
        },
        "required": ["model_id"],
        "additionalProperties": False,
    },
}
