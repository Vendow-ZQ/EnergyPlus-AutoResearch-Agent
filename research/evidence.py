"""Read-only research ledger. The planner never queries this global view."""
from collections import defaultdict
from statistics import median

from ..energyplus.catalog import ModelError, read_json, valid_id
from ..workspace import fingerprint
from .batch_audit import audit_batch
from .experiment_design import family, propose, summarize_metrics
from .memory import digest, disabled_sources, scope
from .store import study_path


def archives(root):
    """Index only immutable records. These are pointers, never an authority on live scores."""
    index = defaultdict(list)
    errors = []
    for path in (root / ".memory").glob("*.json"):
        if path.name == "disabled.json":
            continue
        try:
            if path.resolve() != path:
                raise ModelError("Linked archive")
            record = read_json(path)
            if record["version"] not in (1,2) or digest(record) != path.stem:
                raise ModelError("Invalid checksum")
            index[record["study_id"]].append((path.stem, record))
        except (KeyError, ValueError, OSError, TypeError):
            errors.append(path.stem)
    return index, errors


def archive_keys(records):
    """Prefer the current archive when it adds checks to the same legacy evidence."""
    def legacy_digest(record):
        legacy = {key: value for key, value in record.items() if key != "weather"}
        legacy["version"] = 1
        legacy["episodic"] = [
            {key: value for key, value in event.items() if key != "checks"}
            for event in record["episodic"]
        ]
        return digest(legacy)

    superseded = {legacy_digest(record) for _, record in records if record["version"] == 2}
    return [key for key, record in records if record["version"] == 2 or key not in superseded]


def observation(row, sid):
    p = row["parameter"]
    return dict(batch=sid, round=row["round"], id=row["option_id"], measure=row["measure_type"],
                parameter=p["name"], value=p["value"], unit=p["unit"], baseline=p["baseline"],
                baseline_max=p.get("baseline_max"), delta=row["score"]["delta"], score=row["score"]["candidate"],
                baseline_score=row["score"]["baseline"], replay_of=row.get("replay_of"),
                hypothesis=row["hypothesis"], evaluation=row["evaluation"], forecast=row.get("test", {}).get("expected_delta"),
                metrics=[{k: m.get(k) for k in ("zone","id","delta","baseline","candidate","status","unit")}
                         for m in row["metrics"]], **summarize_metrics(row))


def synthesize(group):
    candidates = group.pop("candidates")
    options = {o["id"]: o for o in candidates}
    by_id = defaultdict(list)
    for r in group["observations"]:
        by_id[r["id"]].append(r)
    facts = []
    for key, rows in by_id.items():
        # Repeats are consistency checks, not extra independent evidence.
        values = [r["delta"] for r in rows]
        facts.append(dict(id=key, median_delta=median(values), low=min(values), high=max(values),
                          inconsistent=max(values)-min(values) > 1e-6, repeats=len(values)-1))
    series = defaultdict(list)
    for fact in facts:
        series[family(options[fact["id"]])].append(fact)
    group["series"] = []
    for (measure, target, parameter, unit), points in series.items():
        for point in points:
            point["value"] = options[point["id"]]["parameter"]["value"]
            point["setting_key"] = digest(options[point["id"]])
            for key in ("shade", "strategy", "policy"):
                if key in options[point["id"]]["parameter"]:
                    point[key] = options[point["id"]]["parameter"][key]
            if board := options[point["id"]]["parameter"].get("board"):
                point["board"] = board
            if product := options[point["id"]]["parameter"].get("product"):
                point["product"] = product
        points.sort(key=lambda r:r["value"])
        brackets = [[a["value"], b["value"]] for a,b in zip(points, points[1:])
                    if not (a["inconsistent"] or b["inconsistent"]) and (a["low"]>0) != (b["low"]>0)]
        group["series"].append(dict(measure=measure, target=target, parameter=parameter, unit=unit,
                                    points=points, brackets=brackets))
    available = [o for o in candidates if o["id"] not in by_id]
    group["next"] = propose({}, candidates=candidates, available=available, prior=[],
                            transfer={"semantic":[f for f in facts if not f["inconsistent"]]})["shortlist"]
    for suggestion in group["next"]:
        o = options[suggestion["id"]]
        suggestion.update(measure=o["type"], parameter=o["parameter"])
    group["tested"] = len(facts)
    group["capacity"] = len(options)
    return group


def ledger(study=None):
    root = study_path("inventory").parent
    index, damaged = archives(root)
    disabled = disabled_sources()
    groups, skipped = {}, []
    for path in sorted(root.glob("*/state.json"), reverse=True):
        sid = path.parent.name
        if sid in disabled or (study and sid != study) or not valid_id(sid) or (path.parent/".deleted").exists():
            continue
        try:
            folder = study_path(sid)
            contract_path = folder / "contract.json"
            if path.is_symlink() or contract_path.is_symlink() or (folder/"events.jsonl").is_symlink():
                raise ModelError("Linked files")
            before = fingerprint(path)
            state, contract = read_json(path), read_json(contract_path)
            case = contract["case"]
            if state["status"] != "completed":
                reason = "not_completed"
            elif case.get("feedback") == "masked":
                reason = "masked"
            elif case.get("resilience_index") == "HI":
                reason = "legacy_index"
            elif case.get("annual") or not case.get("zones") or contract.get("measure_scope") != "whole_building":
                reason = "outside_audit_scope"
            else:
                reason = None
            if reason:
                skipped.append(dict(batch=sid, reason=reason))
                continue
            report = audit_batch(sid)
            if (report["issues"] or not report["completed"] or report["status"] != "completed"
                    or before != fingerprint(path) or fingerprint(contract_path) != report["contract_sha256"]
                    or digest(contract) != state.get("contract_digest", digest(contract))):
                raise ModelError("Audit failed or state changed")
            key = digest([scope(contract), report["context_sha256"], case["weather_id"]])
            rows = [observation(r,sid) for r in state["rounds"] if r["phase"] == "completed"]
            eligible = [(k, rec) for k, rec in index[sid] if rec["contract_sha256"] == report["contract_sha256"]
                        and rec["context"] == report["context_sha256"] and rec["scope"] == scope(contract)
                        and [(e["round"],e["option_id"],e["score_delta"]) for e in rec["episodic"]
                             if e["phase"] == "completed"] == [(r["round"],r["id"],r["delta"]) for r in rows]]
            group = groups.setdefault(key, dict(key=key, case={k:case.get(k) for k in
                ("model_id","revision","weather_id","zones","outage_date","start_hour","outage_hours","resilience_index")},
                date_series=report.get("date_series"), candidates=contract["candidates"], batches=[], observations=[]))
            group["batches"].append(dict(id=sid, archives=archive_keys(eligible), parents=contract.get("transfer",{}).get("parents",[])))
            group["observations"].extend(rows)
        except (OSError, KeyError, ValueError, TypeError, RuntimeError, AttributeError, IndexError):
            skipped.append(dict(batch=sid, reason="audit_failed_or_busy"))
    return dict(groups=[synthesize(g) for g in groups.values()], skipped=skipped, invalid_archives=damaged)
