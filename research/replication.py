"""Read-only paired contrasts across frozen weather events, separate from planner memory."""
from ..energyplus.catalog import ModelError, read_json, valid_id
from ..workspace import fingerprint, workspace_path
from .compare_fidelity import verify_report
from .store import study_path, require_visible_study
from .study_scores import resilience_score


def checked_scores(row, method, minutes):
    audit = row["audit"]
    if (not audit["grid_schedule_verified"] or audit["interval_minutes"] != minutes
            or audit["event_max_facility_electricity_j_per_interval"] != 0):
        raise ModelError("Missing outage evidence.")
    values = {"SET": resilience_score(row["metrics"]["zones"], "SET", method)["score"]}
    if values["SET"] != row["scores"]["SET"]:
        raise ModelError("Score mismatch.")
    return values


def contrasts(scores):
    """The factorial interaction is a difference of differences, in index points."""
    result = {}
    for key, score in scores.items():
        if not key:
            continue
        delta = {k:v-scores[()][k] for k,v in score.items()}
        terms = None
        if len(key)==2:
            a,b = key
            terms = {k:v-scores[(a,)][k]-scores[(b,)][k]+scores[()][k] for k,v in score.items()}
        result["+".join(key)] = dict(delta=delta, interaction=terms)
    return result


def read_campaign(folder):
    manifest = read_json(folder/"manifest.json")
    if fingerprint(folder/"protocol.json") != manifest["protocol_sha256"]:
        raise ModelError("Protocol changed.")
    spec = read_json(folder/"protocol.json")
    ids = spec["ids"]
    events, common, reports = [], None, {}
    for sid in spec["anchors"]:
        source = study_path(sid)
        require_visible_study(source)
        frozen = read_json(source/"contract.json")
        case = frozen["case"]
        if (fingerprint(source/"contract.json") != manifest["sources"][sid] or case.get("feedback")=="masked"
                or case.get("annual") or frozen["measure_scope"]!="whole_building"):
            raise ModelError("Incompatible scope.")
        parameters = {o["id"]:o for o in frozen["candidates"] if o["id"] in ids}
        link = read_json(folder/f"{sid}.json")
        path = workspace_path(link["path"])
        if (path.parent.parent != workspace_path(f"workbench/physics/{sid}") or path.name!="report.json"
                or fingerprint(path)!=link["sha256"]):
            raise ModelError("Changed panel.")
        report = verify_report(path)
        if report["study_id"]!=sid or report["minutes"]!=10 or report.get("trim") or report["ids"]!=ids:
            raise ModelError("Unexpected screen.")
        method = frozen["score_method"]
        scope = (frozen["baseline_sha256"], method, parameters, case["zones"], case["outage_hours"],
                 report["source_weather_sha256"], report["rows"][0]["inputs"]["solver"])
        if common is not None and common != scope:
            raise ModelError("Only the outage event may vary.")
        common = scope
        scores = {tuple(row["options"]):checked_scores(row,method,10) for row in report["rows"]}
        if (len(scores)!=9 or len(report["rows"])!=9 or () not in scores or
                {"+".join(k) for k in scores if k} != set(manifest["space"]) or
                any(row["inputs"]["solver"] != scope[-1] for row in report["rows"])):
            raise ModelError("Incomplete or mixed panel.")
        events.append(dict(batch=sid,date=case["outage_date"],hour=case["start_hour"],screen=contrasts(scores),full={}))
        reports[sid] = report
    if len(events)<2 or len({(e["date"],e["hour"]) for e in events})!=len(events):
        raise ModelError("Not distinct events.")
    if (folder/"confirmed.json").exists():
        for file,checksum in read_json(folder/"confirmed.json").items():
            path=workspace_path(file)
            if path.parent.parent!=folder or path.name!="full.json" or fingerprint(path)!=checksum:
                raise ModelError("Invalid confirmation.")
            full=read_json(path)
            if not full["options"]:
                continue
            sid=full["study_id"]
            screen=reports[sid]
            row=full["candidate"]
            base=workspace_path(full["baseline_folder"])
            source=workspace_path(row["folder"])
            if (full["minutes"]!=1 or row["options"]!=full["options"]
                    or any(screen[k]!=full[k] for k in ("baseline_sql","baseline_idf","contract_sha256"))
                    or fingerprint(base/"eplusout.sql")!=full["baseline_sql"] or fingerprint(base/"in.idf")!=full["baseline_idf"]
                    or row["inputs"]["solver"]!=common[-1]
                    or any(fingerprint(source/name)!=row["outputs"][name] for name in
                           ("in.idf","eplusout.sql","eplusout.end","eplusout.err"))):
                raise ModelError("Unmatched confirmation artifacts.")
            a,b = (checked_scores(x,method,1) for x in (full["baseline"],row))
            delta = {k:b[k]-a[k] for k in a}
            if delta["SET"] != full["delta"]["SET"]:
                raise ModelError("Confirmation changed.")
            event=next(e for e in events if e["batch"]==sid)
            key="+".join(row["options"])
            if key not in event["screen"]:
                raise ModelError("Unscreened variant.")
            event["full"][key]=delta
    return dict(name=folder.name, events=events, zones=case["zones"], hours=case["outage_hours"],
                model=case["revision"], parameters={k:o["parameter"] for k,o in parameters.items()})


def replications():
    from .memory import disabled_sources
    disabled = disabled_sources()
    results, excluded = [], []
    for path in sorted(workspace_path("workbench/campaigns").glob("*/manifest.json")):
        if path.resolve()!=path or not valid_id(path.parent.name):
            continue
        try:
            if disabled.intersection(read_json(path.parent / "protocol.json")["anchors"]):
                continue
            results.append(read_campaign(path.parent))
        except (ValueError, OSError, TypeError, KeyError, IndexError, RuntimeError, StopIteration):
            excluded.append(path.parent.name)
    return dict(campaigns=results, excluded=excluded)
