"""Whole-building candidate coverage, separate from evaluation-zone selection."""

from .catalog import ModelError
from .measure_options import candidate


BUILDING = "whole_building"


def grouped(item):
    target = item.get("target")
    return isinstance(target, dict) and target.get("scope") == BUILDING


def building_options(kind, name, members, parameter, values, original, unit):
    if not members:
        return
    members = sorted(members, key=lambda item: item["object_id"])
    identity = {"object_id": f"whole-building-{kind}", "name": name, "scope": BUILDING,
                "count": len(members), "members": members}
    baseline = sorted({original(member) for member in members})
    for value in values:
        if value in baseline:
            continue
        item = candidate(kind, identity, parameter, value, baseline[0], unit)
        if len(baseline) > 1:
            item["parameter"]["baseline_max"] = baseline[-1]
        yield item


def require_coverage(actual, expected, *, key="object_id"):
    values = [member[key] for member in actual]
    wanted = [member[key] for member in expected]
    if not values or len(set(values)) != len(values) or len(values) != len(wanted) or set(values) != set(wanted):
        raise ModelError("Whole-building candidate must cover every approved object exactly once.")


def describe_group(item, change, observation, hypothesis):
    members = item["target"]["members"]
    return (change, [{"view": "source", "object_id": row["object_id"], "observation": observation}
                     for row in members], hypothesis)
