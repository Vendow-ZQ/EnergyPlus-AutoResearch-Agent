"""Expose bounded OpenStudio CLI actions through the tool registry."""

from ..energyplus.simulation import run_openstudio


RUN_OPENSTUDIO_TOOL = {
    "name": "run_openstudio",
    "description": "Check OpenStudio version, translate a candidate, run its simulation, or read saved status. "
                   "For long runs pass wait_seconds=0 to start in the background; check later with candidate_id and run_id.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["version", "translate", "run", "status"],
                   "description": "translate produces in.idf; run performs the EnergyPlus simulation."},
        "candidate_id": {"type": "string", "description": "Required except for version."},
        "run_id": {"type": "string", "description": "Required except for version. Use a new ID for a new attempt."},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 1800, "description": "Process timeout, default 600."},
        "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 30,
                         "description": "For translate/run, use a background worker and wait this long. Omit to wait synchronously."},
    }, "required": ["action"], "additionalProperties": False},
}
