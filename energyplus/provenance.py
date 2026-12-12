"""Fingerprint simulation controls independently of job execution."""

import json
from collections import defaultdict
from hashlib import sha256

from .inspection import field_key


CONTROL_TYPES = {"runperiod", "timestep", "simulationcontrol", "sizingperiod:designday", "runperiodcontrol:daylightsavingtime"}


def control_signatures(objects: list[dict]) -> dict:
    groups = defaultdict(list)
    for obj in objects:
        kind = obj["type"].casefold().removeprefix("os:")
        if kind in CONTROL_TYPES or kind.startswith(("output:", "outputcontrol:")):
            fields = sorted((field_key(f["field"]), f.get("group", -1), json.dumps(f["value"], sort_keys=True))
                            for f in obj["fields"] if field_key(f["field"]) != "handle")
            groups[kind].append(fields)
    return {name: {"objects": len(values), "sha256": sha256(json.dumps(sorted(values)).encode()).hexdigest()}
            for name, values in sorted(groups.items())}
