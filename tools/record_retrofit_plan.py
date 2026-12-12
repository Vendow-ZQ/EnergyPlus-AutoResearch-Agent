"""Expose durable retrofit proposal records to the language model."""

from ..energyplus.retrofit_plans import record_retrofit_plan
from . import nonempty


RECORD_RETROFIT_PLAN_TOOL = {
    "name": "record_retrofit_plan",
    "description": "Save the retrofit strategies you proposed after reading a registered building model. "
                   "Provide the model evidence, planned changes and how to test them. The record is saved outside "
                   "the chat and marked untested. Use list and get to retrieve records in later sessions.",
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["save", "list", "get"]},
            "model_id": {"type": "string", "description": "Building model ID from list_models."},
            "revision": {"type": "string", "description": "Exact registered model revision."},
            "plan_id": {"type": "string", "description": "Plan identifier for save or get."},
            "offset": {"type": "integer", "minimum": 0, "description": "List offset. Use next_offset to continue."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Plan IDs per list page."},
            "plan": {
                "type": "object",
                "properties": {
                    "objective": {"type": "string", "minLength": 1, "description": "Building problem and study goal."},
                    "constraints": {"type": "string", "minLength": 1, "description": "Relevant assumptions or constraints."},
                    "hypothesis": {"type": "object", "properties": {
                        "statement": nonempty("Testable prediction for the planned change compared with the baseline."),
                        "primary_metric": nonempty("Main outcome, zone, and units."),
                        "acceptance_criterion": nonempty("Predefined improvement and any trade-off that would reject the proposal."),
                    }, "required": ["statement", "primary_metric", "acceptance_criterion"], "additionalProperties": False},
                    "experiment_evidence": {"type": "object", "properties": {
                        "baseline_metrics": nonempty("Baseline metrics_record path returned by read_experiment_evidence."),
                        "previous_evaluation": nonempty("Previous round's evaluation_record path."),
                    }, "additionalProperties": False},
                    "measures": {
                        "type": "array", "minItems": 1, "maxItems": 8,
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "minLength": 1},
                                "target": {"type": "string", "minLength": 1, "description": "Objects or scope to modify."},
                                "change": {"type": "string", "minLength": 1, "description": "Proposed fields, values or ranges and units."},
                                "rationale": {"type": "string", "minLength": 1, "description": "Expected mechanism, direction and key trade-offs."},
                                "verification": {"type": "string", "minLength": 1, "description": "Comparison conditions, metrics and acceptance criteria where known."},
                                "evidence": {
                                    "type": "array", "minItems": 1, "maxItems": 5,
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "view": {"type": "string", "enum": ["source", "solver"]},
                                            "object_id": {"type": "string", "minLength": 1,
                                                          "description": "Exact object ID from query_model_objects when citing an object."},
                                            "observation": {"type": "string", "minLength": 1,
                                                            "description": "Observed model setting or explicit evidence gap."},
                                        },
                                        "required": ["view", "observation"],
                                        "additionalProperties": False,
                                    },
                                },
                            },
                            "required": ["title", "target", "change", "rationale", "verification", "evidence"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["objective", "measures"],
                "additionalProperties": False,
            },
        },
        "required": ["action", "model_id", "revision"],
        "additionalProperties": False,
    },
}
