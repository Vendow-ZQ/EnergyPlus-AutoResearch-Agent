"""Expose a window-scoped OpenStudio glazing edit."""

from ..energyplus.glazing import set_window_glazing


SET_WINDOW_GLAZING_TOOL = {
    "name": "set_window_glazing",
    "description": "Change glazing properties on one fixed or operable window in a candidate OSM by its exact "
                   "subsurface name. A new construction is assigned only to that window. Supports SimpleGlazing.",
    "parameters": {"type": "object", "properties": {
        "candidate_id": {"type": "string", "description": "Candidate model to update."},
        "window_name": {"type": "string", "description": "Exact OS:SubSurface name, e.g. Window_F05_B518."},
        "u_factor": {"type": "number", "description": "Positive U-factor in W/(m²·K)."},
        "shgc": {"type": "number", "minimum": 0, "maximum": 1, "description": "Solar heat gain coefficient."},
        "visible_transmittance": {"type": "number", "minimum": 0, "maximum": 1,
                                  "description": "Omit to keep the original value."},
    }, "required": ["candidate_id", "window_name", "u_factor", "shgc"], "additionalProperties": False},
}
