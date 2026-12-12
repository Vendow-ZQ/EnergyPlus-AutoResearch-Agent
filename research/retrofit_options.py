"""Freeze research options and turn one chosen option into a build request."""

from ..energyplus.building_scope import BUILDING, grouped
from ..energyplus.catalog import ModelError
from ..energyplus.measure_options import candidate as option
from ..energyplus.measures import REGISTRY, implementation


def frozen_options(baseline) -> list[dict]:
    return [{**item, "labels": list(measure.labels)} for measure in REGISTRY.values()
            if measure.whole_building_options for item in measure.whole_building_options(baseline)]


def available_options(contract: dict, rounds: list[dict]) -> list[dict]:
    tried = {row.get("option_id") for row in rounds if "run" in row or row.get("phase") == "completed"}
    return [item for item in contract["candidates"] if item["id"] not in tried
            and (contract.get("measure_scope") != BUILDING or grouped(item))]


def selected_option(contract: dict, rounds: list[dict], step: dict) -> dict:
    chosen = next((item for item in contract["candidates"] if item["id"] == step.get("option_id")), None)
    if chosen is None or contract.get("measure_scope") == BUILDING and not grouped(chosen):
        raise ModelError("选择的措施不在该批次冻结的候选清单中。")
    if not step.get("replay_of") and any(
        row is not step and row.get("option_id") == chosen["id"] and ("run" in row or row.get("phase") == "completed")
        for row in rounds
    ):
        raise ModelError("此候选已试验，请选择另一项。")
    return chosen


def public_option(item: dict) -> dict:
    return {"option_id": item["id"], "measure_type": item["type"], "candidate": item,
            "target": item["target"]["name"], "parameter": item["parameter"]}


def build_parameters(item: dict, *, legacy=False) -> dict:
    if legacy:
        measure = implementation(item["type"])
        return {measure.legacy_key: measure.legacy_request(item)}
    return {"measure": item}


def strategy_label(step: dict) -> str:
    parameter = step.get("parameter")
    if not parameter:
        return f"SHGC {step['shgc']:.2f}"
    return (f"{implementation(step['measure_type']).labels[0]} {step['target']} · "
            f"{parameter['name']} {parameter['value']:g} {parameter['unit']}")


def planner_options(options: list[dict]) -> list[dict]:
    groups = {}
    for item in options:
        key = (item["type"], item["target"]["object_id"])
        parameter = item["parameter"]
        evidence = {name: value for name, value in item["target"].items() if name != "members"}
        target = groups.setdefault(key, {"type": item["type"], "target": evidence,
                                          "parameter": {field: parameter[field] for field in
                                                        ("name", "unit", "baseline", "baseline_max") if field in parameter},
                                          "choices": []})
        target["choices"].append({"candidate_id": item["id"], "value": parameter["value"]})
    return list(groups.values())


def reference_choice(options: list[dict], prior: list[dict], zones: list[str], primary_metric: str | None) -> tuple[dict, str]:
    relevant = [item for item in options if item["target"].get("zone") in zones] or options
    last = prior[-1] if prior else {}
    if last:
        kind, target = last["measure_type"], last["target"]
        primary = next((row for row in last["metrics"] if row["id"] == primary_metric), {})
        improved = last["score"]["delta"] > 0 if "score" in last else primary.get("status") == "improved"
        if improved:
            pool = [item for item in relevant if item["type"] == kind and item["target"]["name"] == target]
        else:
            pool = [item for item in relevant if item["type"] != kind]
        relevant = pool or relevant
    target_id = relevant[0]["target"]["object_id"]
    kind = relevant[0]["type"]
    same_target = [item for item in relevant if item["type"] == kind and item["target"]["object_id"] == target_id]

    selected = min(same_target, key=lambda item: abs(item["parameter"]["value"] - item["parameter"]["baseline"]))
    return selected, implementation(kind).describe(selected)[2]
