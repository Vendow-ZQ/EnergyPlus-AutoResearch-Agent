"""Explicit, content-addressed promotion of audited episodes into frozen planner evidence."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from statistics import median

from ..energyplus.catalog import ModelError, read_json
from ..workspace import candidate_lock, fingerprint
from .batch_audit import audit_batch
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


def snapshot(contract, keys):
    """No ambient lookups. Only explicitly pinned, compatible observations may transfer."""
    if contract["case"].get("feedback") == "masked" or contract["case"].get("annual"):
        raise ModelError("Memory transfer is disabled for masked and annual studies.")
    contexts, parents, group = set(), set(), defaultdict(list)
    valid = {item["id"] for item in contract["candidates"]}
    if len(set(keys)) != len(keys):
        raise ModelError("Duplicate memory reference.")
    checks = defaultdict(list)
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
        pending.extend(record.get("parents", []))
        contexts.add(record["context"])
        if record["study_id"] in parents or len(contexts) > 1:
            raise ModelError("Duplicate study or inconsistent solver conditions.")
        parents.add(record["study_id"])
        seen = {}
        for event in record["episodic"]:
            option = event["option_id"]
            if event["phase"] == "completed" and option in valid:
                if option in seen:
                    if abs(seen[option] - event["score_delta"]) > 1e-6:
                        raise ModelError("Conflicting repeated simulations.")
                    continue
                group[option].append((record["study_id"], event["round"], event["score_delta"]))
                if event.get("checks"):
                    checks[option].append(event["checks"])
                seen[option] = event["score_delta"]
    facts = [{"id": option, "median_delta": median(x[2] for x in evidence),
              "range": [min(x[2] for x in evidence), max(x[2] for x in evidence)],
              "sources": [x[:2] for x in evidence]} for option, evidence in sorted(group.items())]
    if not facts:
        raise ModelError("Memory has no compatible evidence.")
    options = {item["id"]: item for item in contract["candidates"]}
    priority = []
    for fact in sorted(facts, key=lambda row: -row["median_delta"]):
        item = options[fact["id"]]
        param = item["parameter"]
        fact.update(measure=item["type"], value=param["value"], unit=param["unit"])
        if checks[fact["id"]]:
            fact["checks"] = checks[fact["id"]]
        if fact["range"][1]-fact["range"][0] > 1e-6:
            raise ModelError("Conflicting cross-batch results. Audit before transfer.")
        if fact["median_delta"] <= 0:
            continue
        neighbors = [o for i, o in options.items() if i not in group and i not in priority
                     and o["type"] == item["type"] and o["target"]["object_id"] == item["target"]["object_id"]]
        if neighbors:
            preferred = min(neighbors, key=lambda o: (abs(o["parameter"]["value"] - param["value"]), o["id"]))
            priority.append(preferred["id"])
    return {"parents": keys, "context": contexts.pop(), "semantic": facts,
            "procedural": {"rule": "untried-neighbor-v2", "priority": priority, "exclude": sorted(group)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    print(archive(parser.parse_args().study_id))
