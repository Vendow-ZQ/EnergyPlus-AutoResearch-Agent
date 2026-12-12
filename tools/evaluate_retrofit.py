"""Expose immediate and deferred comparison of baseline and retrofit metrics."""

from ..energyplus.catalog import ModelError
from ..metrics.retrofit_evaluation import evaluate_retrofit
from ..research.evaluation_jobs import queue_evaluation
from .simulation_parameters import METRIC_OPTIONS, RUN_REFERENCE_PROPERTIES


RUN_REFERENCE = {"type": "object", "properties": RUN_REFERENCE_PROPERTIES,
                 "required": ["candidate_id", "run_id"], "additionalProperties": False}

EVALUATE_RETROFIT_TOOL = {
    "name": "evaluate_retrofit",
    "description": "Compare baseline and verified retrofit outcomes. The default action compare reads saved metrics. "
                   "Use when_ready after submitting both runs to calculate the metrics and compare automatically "
                   "when both complete, then notify the TUI. Annual comparisons need the same explicit method.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["compare", "when_ready"]},
        "baseline": RUN_REFERENCE, "candidate": RUN_REFERENCE,
        **METRIC_OPTIONS,
    }, "required": ["baseline", "candidate"], "additionalProperties": False},
}


def evaluate_or_queue(values: dict) -> dict:
    options = {key: values[key] for key in METRIC_OPTIONS.keys() & values.keys()}
    if values.get("action", "compare") == "when_ready":
        return queue_evaluation(values, options)
    if options:
        raise ModelError("Set metric options during calculation or use action=when_ready.")
    return evaluate_retrofit(values)
