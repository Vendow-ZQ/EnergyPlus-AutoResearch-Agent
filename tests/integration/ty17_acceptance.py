"""Read the named acceptance runs and the held-out window/roof cell, without changing studies."""
import json

from agent.energyplus.catalog import ModelError, read_json
from agent.research.batch_audit import audit_batch
from agent.research.store import study_path
from agent.workspace import workspace_path, fingerprint

STUDY = "20261223173359"
RUNS = ("v1-wall_insulation", "v1-reflective_roof", "v1-window_shading", "v2-window_shading",
        "whole-natural_ventilation", "v1-natural_ventilation", "v1-precooling", "v1-recooling", "v1-roof_pv")


def check(audit):
    if (audit["interval_minutes"] != 1 or audit["outage_intervals"] != 1440 or
            not audit["grid_schedule_verified"] or audit["event_max_facility_electricity_j_per_interval"] != 0):
        raise ModelError("Invalid outage comparison")


def single(run):
    path = f"workbench/ty17-{run}/experiments/outage/measure-acceptance-set.json"
    data = read_json(workspace_path(path))
    check(data["audit"])
    proof = data["physics"]
    if not proof["outputs"] or any(row["status"] != "measured" for row in proof["outputs"]):
        raise ModelError("Missing physical diagnostics.")
    target = data["candidate"]["target"]
    if any(v.get("target_count",1) != target.get("count",1) for v in data["read_back"].values()):
        raise ModelError("Partial read-back.")
    folder = workspace_path(proof["candidate_sql"]).parent
    if "Completed Successfully" not in (folder/"eplusout.end").read_text():
        raise ModelError("Run did not finish.")
    return dict(acceptance=path, baseline=proof["baseline_sql"], model=data["model_record"],
                actual_idf=proof["candidate_idf"], sql=proof["candidate_sql"],
                outputs={k:fingerprint(folder/k) for k in ("in.idf","eplusout.sql","eplusout.err","eplusout.end")},
                coverage=target.get("count",1), parameter=data["candidate"]["parameter"],
                superseded=run=="v1-window_shading", SET=data["SET"],
                diagnostics=[dict(key=r["key"], variable=r["variable"], window=r["window"],
                                  before=r["baseline"]["mean"], after=r["candidate"]["mean"],
                                  unit=r["unit"], changed_hours=r["changed_hours"]) for r in proof["outputs"]])


def comparison():
    audit = audit_batch(STUDY)
    if audit["issues"]:
        raise ModelError(str(audit["issues"]))
    state = read_json(study_path(STUDY)/"state.json")
    roof, glass = state["rounds"][3], state["rounds"][5]
    path = f"workbench/physics/{STUDY}/ty17-joint.json"
    pair = read_json(workspace_path(path))
    row = pair["candidate"]
    check(row["audit"])
    if (pair["contract_sha256"] != audit["contract_sha256"] or
            pair["options"] != [glass["option_id"], roof["option_id"]] or row["options"] != pair["options"]
            or any(fingerprint(workspace_path(row["folder"])/k) != v for k,v in row["outputs"].items())):
        raise ModelError("Combination inputs or artifacts changed.")
    scores = [pair["baseline"]["scores"]["SET"], glass["score"]["candidate"],
              roof["score"]["candidate"], row["scores"]["SET"]]

    def contrast(values):
        return dict(base=values[0], glass=values[1], roof=values[2], joint=values[3],
                    interaction=values[3]-values[2]-values[1]+values[0])

    by_zone = {}
    for zone, data in row["metrics"]["zones"].items():
        values = [pair["baseline"]["metrics"]["zones"][zone]["SET"]["degree_hours_c_h"]]
        for r in (glass,roof):
            m = next(m for m in r["metrics"] if m["id"]=="SET.degree_hours_c_h" and m["zone"]==zone)
            if m["baseline"] != values[0]:
                raise ModelError("Inconsistent single-factor baseline.")
            values.append(m["candidate"])
        by_zone[zone] = contrast(values + [data["SET"]["degree_hours_c_h"]])
    return dict(study=STUDY, source=path, pair_folder=row["folder"], score=contrast(scores), degree_hours=by_zone)


if __name__ == "__main__":
    singles = {k:single(k) for k in RUNS}
    if len({r["baseline"] for r in singles.values()}) != 1:
        raise ModelError("Single-measure controls differ.")
    print(json.dumps(dict(B518=singles, five_zone=comparison()), indent=2, ensure_ascii=False))
