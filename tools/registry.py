"""Register model-facing tools and dispatch validated requests."""

import json
from typing import Any

from .current_time import TIME_TOOL, get_current_time
from .current_weather import WEATHER_TOOL, get_current_weather


TOOLS = {
    TIME_TOOL["name"]: (TIME_TOOL, get_current_time),
    WEATHER_TOOL["name"]: (WEATHER_TOOL, get_current_weather),
}
TOOL_SCHEMAS = [schema for schema, _ in TOOLS.values()]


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
    if values.keys() - schema["parameters"]["properties"].keys():
        return {"error": f"Unexpected arguments for {name}."}
    return handler(values)
