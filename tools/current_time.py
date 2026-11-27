"""Look up the current date and time using the system clock."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


TIME_TOOL = {
    "name": "get_current_time",
    "description": "Look up the current date and time using the system clock.",
    "parameters": {
        "type": "object",
        "properties": {
            "timezone": {
                "type": "string",
                "description": "IANA time zone, such as Asia/Shanghai or America/New_York. Defaults to Asia/Shanghai.",
            },
        },
        "additionalProperties": False,
    },
}


def get_current_time(values: dict[str, Any]) -> dict[str, str]:
    timezone = values.get("timezone", "Asia/Shanghai")
    if not isinstance(timezone, str) or not timezone:
        return {"error": "timezone must be a non-empty IANA time zone."}
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return {"error": f"Unknown IANA time zone: {timezone}"}
    return {"timezone": zone.key, "datetime": datetime.now(zone).isoformat(timespec="seconds")}
