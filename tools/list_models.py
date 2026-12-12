"""Expose the local EnergyPlus model catalog to the language model."""

from ..energyplus.catalog import list_models


LIST_MODELS_TOOL = {
    "name": "list_models",
    "description": "List the building simulation models and revisions available in the Agent's local model library.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


def get_model_inventory(_values: dict) -> dict:
    return list_models()
