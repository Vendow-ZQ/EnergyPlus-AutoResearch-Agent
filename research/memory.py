"""Explicit, content-addressed promotion of audited episodes into frozen planner evidence."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from statistics import median

from ..energyplus.catalog import ModelError, read_json, valid_id
from ..workspace import candidate_lock, fingerprint
from .batch_audit import audit_batch
from .experiment_design import family, propose
from .store import save_json, study_path


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def scope(contract):
    case = contract["case"]
    return digest({"case": {k: case.get(k) for k in ("model_id", "revision", "resilience_index", "outage_date",
                    "start_hour", "outage_hours", "annual")}, "zones": sorted(case["zones"]),
                   **{k: contract.get(k) for k in ("baseline_sha256", "measure_scope", "measure_schema", "score_method",
                                                   "diagnostic_outputs", "candidates")}})


def archive(study_id):
    report = audit_batch(study_id)
    if report["issues"] or report["status"] != "completed" or not report["completed"]:
        raise ModelError("Only finished and audited batches can be promoted.")
    folder = study_path(study_id)
    contract = read_json(folder / "contract.json")
    if fingerprint(folder/"contract.json") != report["contract_sha256"]:
        raise ModelError("Study changed during promotion.")
    if contract["case"].get("resilience_index") != "SET":
        raise ModelError("Only SET studies can publish new planner memories.")
    if contract["case"].get("feedback") == "masked":
        raise ModelError("Masked controls cannot publish planner memories.")
    events = [{key: row[key] for key in ("round", "option_id", "phase", "score_delta", "evaluation", "hashes",
                                        "diagnostics", "replay_of") if key in row} for row in report["rounds"]]
    record = dict(version=2, weather=contract["case"]["weather_id"], study_id=study_id, context=report["context_sha256"], scope=scope(contract),
                  contract_sha256=report["contract_sha256"], episodic=events, errors=report["tool_errors"],
                  retries=report["model_retries"], pauses=report["pauses"])
    for event, row in zip(events, report["rounds"], strict=True):
        if row.get("checks"):
            event["checks"] = row["checks"]
    if contract.get("transfer"):
        record["parents"] = contract["transfer"]["parents"]
    key = digest(record)
    root = folder.parent / ".memory"
    root.mkdir(exist_ok=True)
    with candidate_lock(root):
        path = root / f"{key}.json"
        if not path.exists():
            save_json(path, record)
        elif digest(read_json(path)) != key:
            raise ModelError("Memory archive checksum mismatch.")
    return key


def snapshot(contract, keys, *, automatic=False):
    """Summarize verified evidence. Automatic selection uses direct sources only."""
    if contract["case"].get("feedback") == "masked" or contract["case"].get("annual"):
        raise ModelError("Memory transfer is disabled for masked and annual studies.")
    contexts, parents, group = set(), set(), defaultdict(list)
    valid = {item["id"] for item in contract["candidates"]}
    if len(set(keys)) != len(keys):
        raise ModelError("Duplicate memory reference.")
    checks = defaultdict(list)
    disabled = disabled_sources()
    pending = list(keys)
    visited = set()
    while pending:
        key = pending.pop()
        if key in visited:
            continue
        visited.add(key)
        if len(key) != 64 or set(key) - set("0123456789abcdef"):
            raise ModelError("Expected a memory digest.")
        record = read_json(study_path("inventory").parent / ".memory" / f"{key}.json")
        if (digest(record) != key or record["version"] not in (1,2) or record["scope"] != scope(contract)
                or record["version"]==2 and record.get("weather")!=contract["case"].get("weather_id")):
            raise ModelError("Memory versions, evidence or experimental conditions differ.")
        if record["study_id"] in disabled:
            raise ModelError("Memory source disabled.")
        if not automatic:
            pending.extend(record.get("parents", []))
        contexts.add(record["context"])
        if record["study_id"] in parents or len(contexts) > 1:
            raise ModelError("Duplicate study or inconsistent solver conditions.")
        parents.add(record["study_id"])
        seen = {}
        for event in record["episodic"]:
            option = event["option_id"]
            if event["phase"] == "completed" and option in valid:
                if option in seen and abs(seen[option] - event["score_delta"]) <= 1e-6:
                    continue
                if option in seen and not automatic:
                    raise ModelError("Conflicting repeated simulations.")
                group[option].append((record["study_id"], event["round"], event["score_delta"]))
                if event.get("checks"):
                    checks[option].append(event["checks"])
                seen[option] = event["score_delta"]
    facts = [{"id": option, "median_delta": median(x[2] for x in evidence),
              "range": [min(x[2] for x in evidence), max(x[2] for x in evidence)],
              "sources": [x[:2] for x in evidence]} for option, evidence in sorted(group.items())]
    conflicts = []
    if automatic:
        conflicts = [fact for fact in facts if fact["range"][1] - fact["range"][0] > 1e-6]
        facts = [fact for fact in facts if fact not in conflicts]
    if not facts and not conflicts:
        raise ModelError("Memory has no compatible evidence.")
    options = {item["id"]: item for item in contract["candidates"]}
    priority = []
    for fact in sorted(facts, key=lambda row: -row["median_delta"]):
        item = options[fact["id"]]
        param = item["parameter"]
        fact.update(measure=item["type"], value=param["value"], unit=param["unit"])
        if "board" in param:
            fact["board"] = param["board"]
        for key in ("shade", "strategy", "policy"):
            if key in param:
                fact[key] = param[key]
        if "product" in param:
            fact["product"] = param["product"]
        if checks[fact["id"]]:
            fact["checks"] = checks[fact["id"]]
        if fact["range"][1]-fact["range"][0] > 1e-6:
            raise ModelError("Conflicting cross-batch results. Audit before transfer.")
        if fact["median_delta"] <= 0:
            continue
        neighbors = [o for i, o in options.items() if i not in group and i not in priority
                     and o["type"] == item["type"] and o["target"]["object_id"] == item["target"]["object_id"]]
        if "board" in param or "shade" in param or "policy" in param:
            neighbors = [o for o in neighbors if family(o) == family(item)]
        if glass := param.get("product"):
            neighbors = [o for o in neighbors if all(o["parameter"].get("product", {}).get(k) == glass[k]
                                                       for k in ("u_factor", "visible_transmittance"))]
        if neighbors:
            preferred = min(neighbors, key=lambda o: (abs(o["parameter"]["value"] - param["value"]), o["id"]))
            priority.append(preferred["id"])
    result = {"parents": keys, "context": contexts.pop(), "semantic": facts,
            "procedural": {"rule": "untried-neighbor-v2", "priority": priority, "exclude": sorted(group)}}

    if automatic:
        result["learning"] = learning_summary(options, facts, conflicts)
    return result


def learning_summary(options, facts, conflicts):
    """Derive testable lessons from unique audited settings within one scope."""
    series = defaultdict(list)
    for fact in facts:
        series[family(options[fact["id"]])].append(fact)
    lessons = []
    for points in series.values():
        points.sort(key=lambda point: point["value"])
        changes = [b["median_delta"] - a["median_delta"] for a, b in zip(points, points[1:])]
        trend = "single"
        if changes:
            trend = ("increasing" if min(changes) > 1e-6 else "decreasing" if max(changes) < -1e-6
                     else "flat" if max(map(abs, changes)) <= 1e-6 else "mixed")
        best = max(points, key=lambda point: point["median_delta"])
        errors = [(abs(check["prediction_error"]), point["id"], check["prediction_error"])
                  for point in points for check in point.get("checks", [])
                  if isinstance(check.get("prediction_error"), (float, int))]
        lesson = dict(best_tested=best["id"], score_trend_with_parameter=trend,
                      tested=[point["id"] for point in points])
        if errors:
            _, option, error = max(errors)
            lesson["largest_forecast_miss"] = dict(id=option, observed_minus_expected=error)
        lessons.append(lesson)
    tested = {f["id"] for f in facts + conflicts}
    pending = propose({}, candidates=list(options.values()), prior=[], transfer={"semantic": facts},
                      available=[o for key, o in options.items() if key not in tested])["shortlist"]
    for item in pending + conflicts:
        option = options[item["id"]]
        item.update(measure=option["type"], parameter=option["parameter"])
    return dict(lessons=lessons, pending_tests=pending, conflicting_results=conflicts)


def enabled_groups(records):
    groups = defaultdict(list)
    for item in records:
        if item["enabled"]:
            groups[item["scope"], item["context"], item["case"]["weather_id"]].append(item)
    return groups.values()


def memory_view():
    from .reflection import destination, recall
    records = memory_records()
    summaries = []
    for sources in enabled_groups(records):
        first = sources[0]
        contract = read_json(study_path(first["batch"]) / "contract.json")
        merged = snapshot(contract, [item["key"] for item in sources], automatic=True)
        report = recall(sources, merged["semantic"]) if merged["semantic"] else {"status":"conflict"}
        if report["status"] in ("pending", "failed"):
            try:
                report["destination"] = destination(first["batch"])
            except ValueError:
                pass
        options = {o["id"]: o for o in contract["candidates"]}
        pending = report.get("notes", {}).get("pending", [])
        settings = {q["option"]: dict(measure=options[q["option"]]["type"],
                                     parameter=options[q["option"]]["parameter"]) for q in pending}
        key = digest([first["scope"], first["context"], first["case"]["weather_id"]])
        summaries.append(dict(key=key, case=first["case"], batches=[item["batch"] for item in sources],
                              verified=merged["semantic"], settings=settings,
                              conflicts=merged["learning"]["conflicting_results"], **report))
    return dict(memories=[dict(batch=r["batch"], enabled=r["enabled"]) for r in records], groups=summaries)


def eligible(contract):
    case = contract["case"]
    return (contract.get("measure_scope") == "whole_building" and bool(case.get("zones"))
            and case.get("resilience_index") == "SET" and not case.get("annual")
            and case.get("feedback") != "masked")


def _memory_root():
    return study_path("inventory").parent / ".memory"


def disabled_sources():
    path = _memory_root() / "disabled.json"
    if not path.exists():
        return set()
    return set(read_json(path)["batches"])


def set_enabled(study_id, enabled):
    if type(enabled) is not bool or not valid_id(study_id):
        raise ModelError("请选择有效的记忆批次和启用状态。")
    root = _memory_root()
    root.mkdir(parents=True, exist_ok=True)
    with candidate_lock(root):
        disabled = disabled_sources()
        if enabled:
            disabled.discard(study_id)
        else:
            disabled.add(study_id)
        save_json(root / "disabled.json", {"batches": sorted(disabled)})


def memory_records():
    """List current audited archives, one per completed source batch and context."""
    root = _memory_root()
    disabled = disabled_sources()
    records = {}
    for path in sorted(root.glob("*.json")):
        if len(path.stem) != 64 or path.is_symlink():
            continue
        try:
            record = read_json(path)
            # Current archives include the weather identity, required for automatic reuse.
            if record["version"] != 2 or digest(record) != path.stem:
                continue
            study_id = record["study_id"]
            folder = study_path(study_id)
            if (folder / ".deleted").exists():
                continue
            state = read_json(folder / "state.json")
            if state["status"] != "completed" or fingerprint(folder / "contract.json") != record["contract_sha256"]:
                continue
            contract = read_json(folder / "contract.json")
            if not eligible(contract):
                continue
            archive_rounds = [(r["round"], r["option_id"], r["score_delta"])
                              for r in record["episodic"] if r["phase"] == "completed"]
            current_rounds = [(r["round"], r["option_id"], r["score"]["delta"])
                              for r in state["rounds"] if r["phase"] == "completed"]
            if not current_rounds or archive_rounds != current_rounds:
                continue
            item = {"batch": study_id, "key": path.stem, "scope": record["scope"], "context": record["context"],
                    "enabled": study_id not in disabled, "rounds": len(current_rounds), "case": contract["case"]}
            records[(study_id, record["context"])] = item
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(records.values(), key=lambda item: item["batch"], reverse=True)


def automatic_snapshot(contract, context, study_id):
    if not eligible(contract) or contract["case"].get("manual_order"):
        return None
    scope_key = scope(contract)
    sources = [item for item in memory_records() if item["enabled"] and item["batch"] != study_id
               and item["scope"] == scope_key and item["context"] == context
               and item["case"]["weather_id"] == contract["case"]["weather_id"]]
    if not sources:
        return None
    try:
        result = snapshot(contract, [item["key"] for item in sources], automatic=True)
    except ModelError:
        return None  # No consistent observations survived validation.
    if not result["semantic"]:
        return None
    from .reflection import recall
    report = recall(sources, result["semantic"], wait=True)
    if {s["batch"] for s in sources} & disabled_sources():
        return None
    if report["status"] == "ready":
        result["reflection"] = report["notes"]
        result["reflection_version"] = report["version"]
    result["source_batches"] = [item["batch"] for item in sources]
    # Historical options remain available for independent repeats in the new batch.
    result["procedural"]["exclude"] = []
    return result


def archive_completed(study_id):
    folder = study_path(study_id)
    state = read_json(folder / "state.json")
    if state["status"] == "completed" and eligible(read_json(folder / "contract.json")):
        synchronized = any(item["batch"] == study_id for item in memory_records())
        if not synchronized:
            return archive(study_id)
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    print(archive(parser.parse_args().study_id))
