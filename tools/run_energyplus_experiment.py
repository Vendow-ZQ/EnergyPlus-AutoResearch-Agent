"""Expose one reproducible EnergyPlus comparison to chat."""

from ..energyplus.experiment import run_energyplus_experiment


ENERGYPLUS_EXPERIMENT_TOOL = {
    "name": "run_energyplus_experiment",
    "description": "Submit a controlled EnergyPlus comparison of an edited OSW candidate and its registered baseline. "
                   "Runs both in the background under matching weather, control and output settings. Use status to "
                   "retrieve this experiment's results. Optionally compare a zone's peak/mean air temperature and overheating.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["submit", "status"]},
        "candidate_id": {"type": "string", "description": "Workbench candidate ID returned by create_model_candidate."},
        "experiment_id": {"type": "string", "description": "Unique experiment ID for this candidate. Reuse it to check status."},
        "zone": {"type": "string", "description": "Optional EnergyPlus zone key for Zone Mean Air Temperature at Zone Timestep."},
        "threshold_c": {"type": "number", "description": "Air temperature threshold in °C. Default 28 when a zone is given."},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 1800, "description": "Simulation timeout per case, default 600."},
        "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 30, "description": "Wait after submission. Default 0."},
    }, "required": ["action", "candidate_id", "experiment_id"], "additionalProperties": False},
}
