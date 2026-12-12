"""Shared tool parameters for selecting a run and its metric profile."""

from . import nonempty


RUN_REFERENCE_PROPERTIES = {
    "candidate_id": nonempty("The candidate or baseline-copy ID returned by the simulation tool."),
    "run_id": nonempty("Run ID, or the experiment ID for a paired A/B run."),
    "source": {"type": "string", "enum": ["openstudio", "scenario", "paired"],
               "description": "Specify this when the same ID exists in more than one solver-run namespace."},
    "case": {"type": "string", "enum": ["baseline", "candidate"], "description": "Required for an A/B paired run."},
    "metrics_id": nonempty("Metric record ID. Defaults to metrics."),
}

ANNUAL_METHOD = {"type": "object", "properties": {
    "cooling_sources": {"type": "array", "minItems": 1, "maxItems": 500, "items": {
        "type": "object", "properties": {
            "key": nonempty("Exact SQL cooling output key, such as an Ideal Loads equipment name."),
            "weight": {"type": "number", "minimum": 0,
                       "description": "Documented representation factor. Use 1 if the series already includes its multiplier."},
        }, "required": ["key", "weight"], "additionalProperties": False,
    }},
    "cooling_scope": nonempty("Describe zone and system coverage, dehumidification controls, and multiplier basis."),
    "sensible_output": nonempty("Exact hourly sensible cooling demand output in J; defaults to Ideal Loads supply air."),
    "latent_output": nonempty("Exact hourly latent cooling demand output in J; defaults to Ideal Loads supply air."),
    "conditioned_area_m2": {"type": "number", "minimum": 0},
    "conditioned_area_basis": nonempty("Area evidence if overriding net conditioned area from EnergyPlus SQL."),
    "hvac_meters": {"type": "array", "minItems": 1, "maxItems": 10,
                    "items": nonempty("Non-overlapping hourly electricity meter in J.")},
    "hvac_scope": nonempty("Meter scope and whether independent dehumidification, fans, and compressors are covered."),
    "threshold_c": {"type": "number", "description": "Occupied overheating threshold based on air temperature."},
    "threshold_basis": nonempty("Source or rule justifying the annual overheating threshold."),
    "zones": {"type": "array", "minItems": 1, "maxItems": 12, "items": nonempty("Occupied thermal-zone key.")},
    "bedroom_zones": {"type": "array", "minItems": 1, "maxItems": 12, "items": nonempty("Bedroom thermal zone key.")},
    "night_start_hour": {"type": "integer", "minimum": 0, "maximum": 23, "description": "Default 22."},
    "night_end_hour": {"type": "integer", "minimum": 0, "maximum": 23, "description": "Default 7."},
}, "additionalProperties": False}

METRIC_OPTIONS = {
    "metric_profile": {"type": "string", "enum": ["temperature", "resilience", "annual"],
                       "description": "Infer from the registered scenario when omitted."},
    "resilience_index": {"type": "string", "enum": ["HI", "SET"], "description": "Omit to calculate both indices."},
    "temperature": {"type": "object", "properties": {
        "zone": nonempty("Exact Zone Mean Air Temperature output key."),
        "threshold_c": {"type": "number", "description": "Use the paired threshold or 28 °C by default."},
    }, "additionalProperties": False},
    "annual": ANNUAL_METHOD,
}
