"""Expose audited outage and annual scenario simulation."""

from ..energyplus.run_results import OUTAGE_LENGTHS
from ..energyplus.scenario_runs import run_scenario
from . import nonempty


RUN_EXPERIMENT_SIMULATION_TOOL = {
    "name": "run_experiment_simulation",
    "description": "Run a registered OSW model or previously verified candidate in EnergyPlus. For outage use the "
                   "selected power-cut duration and 72-hour recovery audit. Use the same controls on a matched baseline. "
                   "Annual requires a complete normal-power weather year, never a short outage run. Queued runs notify the TUI.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["submit", "status"]},
        "run_id": nonempty("Experiment run number, distinct for each scenario and case."),
        "candidate_id": nonempty("Verified candidate, or the returned ID when checking a run."),
        "model_id": nonempty("Registered baseline model ID when running it directly."),
        "revision": nonempty("Registered model revision when running it directly."),
        "case": {"type": "string", "enum": ["baseline", "candidate"],
                 "description": "Use the verified candidate or its frozen unmodified baseline (default candidate)."},
        "scenario": {"type": "string", "enum": ["outage", "normal_control", "annual"]},
        "outage_date": nonempty("Local outage date YYYY-MM-DD for outage or matched normal control."),
        "start_hour": {"type": "string", "enum": ["00", "12"], "description": "Local start hour, default midnight."},
        "outage_hours": {"type": "integer", "enum": list(OUTAGE_LENGTHS),
                         "description": "Event length in hours for outage or matched normal control, default 24."},
        "zones": {"type": "array", "minItems": 1, "maxItems": 12, "items": nonempty("Exact EnergyPlus thermal zone name.")},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 7200, "description": "Default 1800 seconds."},
        "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 30, "description": "Default 0, return after submission."},
    }, "required": ["action", "run_id"], "additionalProperties": False},
}
