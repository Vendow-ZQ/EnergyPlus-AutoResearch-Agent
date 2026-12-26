"""Freeze research options and turn one chosen option into a build request."""

from collections import Counter

from ..energyplus.building_scope import BUILDING, grouped
from ..energyplus.catalog import ModelError
from ..energyplus.measure_options import candidate as option
from ..energyplus.measures import REGISTRY, implementation
from .experiment_design import declining_directions


def frozen_options(baseline) -> list[dict]:
    return [{**item, "labels": list(measure.labels)} for measure in REGISTRY.values()
            if measure.whole_building_options and measure.key != "roof_pv"
            for item in measure.whole_building_options(baseline)]


def available_options(contract: dict, rounds: list[dict]) -> list[dict]:
    tried = {row.get("option_id") for row in rounds if "run" in row or row.get("phase") == "completed"}
    tried.update(contract.get("transfer", {}).get("procedural", {}).get("exclude", []))
    return [item for item in contract["candidates"] if item["id"] not in tried
            and (contract.get("measure_scope") != BUILDING or grouped(item))]


def improvement_search(contract: dict) -> bool:
    case = contract.get("case", {})
    return (case.get("search_goal") == "improve" and case.get("resilience_index") == "SET"
            and case.get("feedback") != "masked" and not case.get("manual_order") and not case.get("annual"))


def decision_pool(contract: dict, rounds: list[dict]) -> tuple[list[dict], dict]:
    options = available_options(contract, rounds)
    if not improvement_search(contract):
        return options, {}
    prior = [row for row in rounds if row.get("phase", "completed") == "completed"]
    blocked = declining_directions(contract["candidates"], prior, contract.get("transfer"), options)
    return [item for item in options if item["id"] not in blocked], blocked


def selected_option(contract: dict, rounds: list[dict], step: dict) -> dict:
    chosen = next((item for item in contract["candidates"] if item["id"] == step.get("option_id")), None)
    if chosen is None or contract.get("measure_scope") == BUILDING and not grouped(chosen):
        raise ModelError("选择的措施不在该批次冻结的候选清单中。")
    if chosen["id"] in contract.get("transfer", {}).get("procedural", {}).get("exclude", []):
        raise ModelError("此候选已由来源批次验证。")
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


def target_evidence(item, zones):
    """Summarize the frozen census without exposing mutable handles to the model."""
    target = {k: v for k, v in item["target"].items() if k != "members"}
    if not zones or not grouped(item):
        return target
    members = item["target"]["members"]
    original = implementation(item["type"]).member_baseline
    if original is None:
        raise ModelError("整栋候选缺少构件原值读取方法。")
    counts = Counter(original(row) for row in members)
    target["baseline_distribution"] = [{"value": value, "count": counts[value]} for value in sorted(counts)]
    selected = {zone.upper() for zone in zones}
    target["evaluation_members"] = [
        {"name": row["name"], "zone": row["zone"], "baseline": original(row)}
        for row in members if row["zone"].upper() in selected
    ]
    return target


def planner_options(options: list[dict], zones=None) -> list[dict]:
    groups = {}
    for item in options:
        key = (item["type"], item["target"]["object_id"])
        parameter = item["parameter"]
        if key not in groups:
            summary = {k: parameter[k] for k in ("name", "unit", "baseline", "baseline_max") if k in parameter}
            if zones and "baseline_max" in summary:
                summary["baseline_min"] = summary.pop("baseline")
            groups[key] = {"type": item["type"], "target": target_evidence(item, zones),
                           "parameter": summary, "choices": []}
        groups[key]["choices"].append({"candidate_id": item["id"], "value": parameter["value"]})
    return list(groups.values())


def planner_history(rounds, *, compact=False):
    """Keep the most recent interpretation and retain objective comparisons for older trials."""
    fields = ("round", "option_id", "measure_type", "target", "parameter", "hypothesis",
              "assessment", "metrics", "score", "evaluation", "annual", "physical_evidence")
    history = [{key: row[key] for key in fields if key in row} for row in rounds]
    if not compact:
        return history
    for row in history:
        row["parameter"] = {k: row["parameter"][k] for k in ("name", "unit", "value")}
        if "annual" in row:
            row["annual"] = {k: row["annual"][k] for k in ("metrics", "evaluation") if k in row["annual"]}
        if row is history[-1]:
            continue
        row.pop("assessment", None)
        row.pop("hypothesis", None)
        if "score" in row:
            row["score"] = {k: row["score"][k] for k in ("candidate", "delta")}
        row["metrics"] = [{k: v for k, v in metric.items() if k not in ("label", "baseline", "percent_change")}
                          for metric in row["metrics"]]
        if "physical_evidence" in row:
            row["physical_evidence"] = {"outputs": [
                {k: item[k] for k in ("key", "variable", "unit", "status", "changed_hours",
                                       "max_absolute_timestep_delta") if k in item}
                for item in row["physical_evidence"].get("outputs", [])]}
    return history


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

    selected = (same_target[0] if same_target[0]["parameter"]["baseline"] is None else
                min(same_target, key=lambda item: abs(item["parameter"]["value"] - item["parameter"]["baseline"])))
    return selected, implementation(kind).describe(selected)[2]


def decision_history(prior, feedback):
    """Project from an allowlist before constructing any planner request."""
    result = []
    for step in prior:
        row = {key: step[key] for key in ("round", "option_id", "measure_type")}
        row["parameter"] = {k: step["parameter"][k] for k in ("name", "value", "unit")}
        if feedback == "full":
            if "score" in step:
                row["delta"] = step["score"]["delta"]
            row["metrics"] = [{k: v for k, v in metric.items() if k in ("id", "zone", "delta", "status", "unit")}
                              for metric in step["metrics"]]
            if step is prior[-1]:
                row.update({k: step[k] for k in ("hypothesis", "assessment") if k in step})
                row["diagnostics"] = [{k: out.get(k) for k in ("key", "variable", "status", "changed_hours")}
                                      for out in step.get("physical_evidence", {}).get("outputs", [])]
            if "annual" in step:
                row["annual"] = step["annual"].get("metrics")
        result.append(row)
    return result


def model_card(options, zones):
    """Render full target census once per type. Never expand per-member handles into a prompt."""
    card = {}
    for item in options:
        kind = item["type"]
        if kind in card or not grouped(item):
            continue
        members = item["target"]["members"]
        counts = Counter(m["zone"].upper() for m in members)
        facts = {"objects": len(members), "zones": len(counts),
                 "in_evaluation_zones": {z: counts[z.upper()] for z in zones}}
        if kind == "window_glazing":
            glazing = Counter(tuple(m["glazing"][k] for k in ("u_factor", "shgc", "visible_transmittance"))
                              for m in members)
            facts["glass"] = [{"U_W_m2K": u, "SHGC": g, "VT": vt, "count": n}
                              for (u, g, vt), n in glazing.items()]
        if kind == "roof_insulation":
            stacks = Counter((m["material"], m["thickness_m"], m["conductivity_w_mk"]) for m in members)
            facts["layers"] = [{"material": name, "mm": 1000*t, "W_mK": k, "count": n}
                               for (name, t, k), n in stacks.items()]
        card[kind] = facts
    return card
