"""Expose SQL metric calculation and retrieval."""

from ..metrics.experiment_results import compute_experiment_metrics
from . import nonempty
from .simulation_parameters import METRIC_OPTIONS, RUN_REFERENCE_PROPERTIES


COMPUTE_EXPERIMENT_METRICS_TOOL = {
    "name": "compute_experiment_metrics",
    "description": "Read an OpenStudio, scenario or paired EnergyPlus run. Specify the case for a paired run. "
                   "Complete annual SQL supports annual metrics; HI/SET needs an audited outage or control scenario. "
                   "Outage gives five "
                   "metrics each for HI and SET over the event and recovery. Annual calculates cooling demand, peak, "
                   "HVAC and facility electricity, and occupied overheating when the needed series are available. "
                   "Use outputs to discover exact variable names, keys, units and sampling intervals.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["compute", "get", "outputs"]},
        **RUN_REFERENCE_PROPERTIES,
        "output_contains": nonempty("Filter annual or outage SQL output names and keys for action=outputs."),
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        "offset": {"type": "integer", "minimum": 0},
        **METRIC_OPTIONS,
    }, "required": ["action", "candidate_id", "run_id"], "additionalProperties": False},
}
