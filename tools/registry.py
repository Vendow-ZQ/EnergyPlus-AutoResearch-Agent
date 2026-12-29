"""Register model-facing tools and dispatch validated requests."""

import json
import math
from subprocess import TimeoutExpired
from typing import Any

from ..energyplus.catalog import ModelError
from .build_experiment_model import BUILD_EXPERIMENT_MODEL_TOOL, build_experiment_model
from .compute_experiment_metrics import COMPUTE_EXPERIMENT_METRICS_TOOL, compute_experiment_metrics
from .create_model_candidate import CREATE_MODEL_CANDIDATE_TOOL, create_model_candidate
from .current_time import TIME_TOOL, get_current_time
from .current_weather import WEATHER_TOOL, get_current_weather
from .edit_file import EDIT_FILE_TOOL, edit_file
from .evaluate_retrofit import EVALUATE_RETROFIT_TOOL, evaluate_or_queue
from .inspect_model import INSPECT_MODEL_TOOL, inspect_model
from .list_models import LIST_MODELS_TOOL, get_model_inventory
from .query_model_objects import QUERY_MODEL_OBJECTS_TOOL, query_model_objects
from .read_experiment_evidence import READ_EXPERIMENT_EVIDENCE_TOOL, read_experiment_evidence
from ..research.doe import frozen_design
from .retrofit_options import SHADES, list_exterior_shading, VENTILATION, list_ventilation_strategies
from .retrofit_options import WALLS, list_wall_assemblies, ROOFS, list_roof_assemblies, LIST, CREATE, DESIGN, list_options, build_registered
from .read_research_context import CONTEXT_TOOL, read_research_context
from .read_file import READ_FILE_TOOL, read_file
from .record_retrofit_plan import RECORD_RETROFIT_PLAN_TOOL, record_retrofit_plan
from .run_energyplus_experiment import ENERGYPLUS_EXPERIMENT_TOOL, run_energyplus_experiment
from .run_experiment_simulation import RUN_EXPERIMENT_SIMULATION_TOOL, run_scenario
from .run_openstudio import RUN_OPENSTUDIO_TOOL, run_openstudio
from .run_terminal import RUN_TERMINAL_TOOL, run_terminal
from .set_window_glazing import SET_WINDOW_GLAZING_TOOL, set_window_glazing


TOOLS = {
    SHADES["name"]: (SHADES, list_exterior_shading),
    VENTILATION["name"]: (VENTILATION, list_ventilation_strategies),
    WALLS["name"]: (WALLS, list_wall_assemblies),
    ROOFS["name"]: (ROOFS, list_roof_assemblies),
    DESIGN["name"]: (DESIGN, frozen_design),
    LIST["name"]: (LIST, list_options),
    CREATE["name"]: (CREATE, build_registered),
    CONTEXT_TOOL["name"]: (CONTEXT_TOOL, read_research_context),
    TIME_TOOL["name"]: (TIME_TOOL, get_current_time),
    WEATHER_TOOL["name"]: (WEATHER_TOOL, get_current_weather),
    LIST_MODELS_TOOL["name"]: (LIST_MODELS_TOOL, get_model_inventory),
    INSPECT_MODEL_TOOL["name"]: (INSPECT_MODEL_TOOL, inspect_model),
    QUERY_MODEL_OBJECTS_TOOL["name"]: (QUERY_MODEL_OBJECTS_TOOL, query_model_objects),
    RECORD_RETROFIT_PLAN_TOOL["name"]: (RECORD_RETROFIT_PLAN_TOOL, record_retrofit_plan),
    READ_FILE_TOOL["name"]: (READ_FILE_TOOL, read_file),
    EDIT_FILE_TOOL["name"]: (EDIT_FILE_TOOL, edit_file),
    RUN_TERMINAL_TOOL["name"]: (RUN_TERMINAL_TOOL, run_terminal),
    CREATE_MODEL_CANDIDATE_TOOL["name"]: (CREATE_MODEL_CANDIDATE_TOOL, create_model_candidate),
    RUN_OPENSTUDIO_TOOL["name"]: (RUN_OPENSTUDIO_TOOL, run_openstudio),
    SET_WINDOW_GLAZING_TOOL["name"]: (SET_WINDOW_GLAZING_TOOL, set_window_glazing),
    ENERGYPLUS_EXPERIMENT_TOOL["name"]: (ENERGYPLUS_EXPERIMENT_TOOL, run_energyplus_experiment),
    BUILD_EXPERIMENT_MODEL_TOOL["name"]: (BUILD_EXPERIMENT_MODEL_TOOL, build_experiment_model),
    RUN_EXPERIMENT_SIMULATION_TOOL["name"]: (RUN_EXPERIMENT_SIMULATION_TOOL, run_scenario),
    COMPUTE_EXPERIMENT_METRICS_TOOL["name"]: (COMPUTE_EXPERIMENT_METRICS_TOOL, compute_experiment_metrics),
    EVALUATE_RETROFIT_TOOL["name"]: (EVALUATE_RETROFIT_TOOL, evaluate_or_queue),
    READ_EXPERIMENT_EVIDENCE_TOOL["name"]: (READ_EXPERIMENT_EVIDENCE_TOOL, read_experiment_evidence),
}
TOOL_SCHEMAS = [schema for schema, _ in TOOLS.values()]
PARAMETER_TYPES = {
    "string": (str,), "boolean": (bool,), "integer": (int,), "number": (int, float), "array": (list,), "object": (dict,),
}
MODEL_READ_TOOLS = {SHADES["name"], VENTILATION["name"], WALLS["name"], ROOFS["name"], LIST["name"], LIST_MODELS_TOOL["name"], INSPECT_MODEL_TOOL["name"], QUERY_MODEL_OBJECTS_TOOL["name"]}
READ_ONLY_TOOLS = MODEL_READ_TOOLS | {DESIGN["name"], CONTEXT_TOOL["name"], READ_FILE_TOOL["name"], RUN_TERMINAL_TOOL["name"], READ_EXPERIMENT_EVIDENCE_TOOL["name"]}
READ_ACTIONS = {
    "record_retrofit_plan": {"get", "list"},
    "compute_experiment_metrics": {"get", "outputs"},
    "run_openstudio": {"status", "version"},
    "run_energyplus_experiment": {"status"},
    "run_experiment_simulation": {"status"},
}


def repeated_observation(name: str, arguments: str, result: dict) -> bool:
    if name in READ_ONLY_TOOLS or "error" in result:
        return True
    if result.get("status") in {"already_saved", "already_verified", "already_computed", "already_evaluated",
                                "preview", "queued", "preparing", "running"}:
        return True
    if name not in READ_ACTIONS:
        return False
    return json.loads(arguments).get("action") in READ_ACTIONS[name]


def reusable_call_key(name: str, arguments: str) -> tuple[str, str] | None:
    """Identify equivalent local model reads within one chat turn."""
    if name not in MODEL_READ_TOOLS:
        return None
    try:
        values = json.loads(arguments)
    except ValueError:
        return None
    if isinstance(values, dict) and "candidate_id" in values:
        # Candidate source files can change after an edit in the same turn.
        return None
    return name, json.dumps(values, sort_keys=True)


def validate_value(definition: dict, value: Any, name: str) -> None:
    kind = definition["type"]
    if type(value) not in PARAMETER_TYPES[kind]:
        raise ModelError(f"{name} must be a {kind}.")
    if kind == "number" and type(value) is float and not math.isfinite(value):
        raise ModelError(f"{name} must be finite.")
    if kind == "string" and len(value.strip()) < definition.get("minLength", 0):
        raise ModelError(f"{name} must not be blank.")
    if kind == "object":
        properties = definition["properties"]
        if extra := value.keys() - properties.keys():
            raise ModelError(f"Unexpected arguments for {name}: {', '.join(sorted(extra))}.")
        if missing := set(definition.get("required", ())) - value.keys():
            raise ModelError(f"Missing arguments for {name}: {', '.join(sorted(missing))}.")
        for key, item in value.items():
            validate_value(properties[key], item, f"{name}.{key}")
    if kind == "array":
        minimum, maximum = definition["minItems"], definition["maxItems"]
        if not minimum <= len(value) <= maximum:
            raise ModelError(f"{name} must contain {minimum}–{maximum} items.")
        for index, item in enumerate(value):
            validate_value(definition["items"], item, f"{name}[{index}]")
    if "enum" in definition and value not in definition["enum"]:
        raise ModelError(f"{name} must be one of {', '.join(definition['enum'])}.")
    if ("minimum" in definition and value < definition["minimum"]) or (
        "maximum" in definition and value > definition["maximum"]
    ):
        raise ModelError(f"{name} is outside the allowed range.")


def execute_tool(name: str, arguments: str) -> dict[str, Any]:
    if name not in TOOLS:
        return {"error": f"Unknown tool: {name}"}
    try:
        values = json.loads(arguments)
    except ValueError:
        return {"error": "Tool arguments must be a JSON object."}
    if not isinstance(values, dict):
        return {"error": "Tool arguments must be a JSON object."}
    schema, handler = TOOLS[name]
    try:
        validate_value(schema["parameters"], values, name)
        return handler(values)
    except TimeoutExpired:
        return {"error": "The local tool timed out."}
    except (ModelError, OSError) as exc:
        return {"error": str(exc)}
