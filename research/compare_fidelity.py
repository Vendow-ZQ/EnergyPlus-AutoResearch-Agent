"""Pair screening and full-resolution results by exact inputs and candidate IDs."""
import argparse
import json
from pathlib import Path

from ..energyplus.catalog import ModelError, read_json
from ..workspace import display_path, fingerprint, workspace_path
from .store import study_path


def compare(screen, full):
    keys = ("study_id", "contract_sha256", "baseline_sql", "baseline_idf", "source_weather_sha256", "criteria")
    native_repeat = (screen.get("screening_only") is False and full.get("screening_only") is False
                     and full["minutes"] == 10 and full.get("reuse") is False
                     and all(row.get("cache_hit") is False for row in full["rows"]))
    if (screen["minutes"] != 10 or (full["minutes"] != 1 and not native_repeat) or screen.get("trim") or full.get("trim")
            or any(screen.get(k) != full.get(k) for k in keys)):
        raise ModelError("Expected matched full-period screening and confirmation runs.")
    quick, exact = [{tuple(r["options"]): r for r in report["rows"]} for report in (screen, full)]
    if (len(quick) != len(screen["rows"]) or len(exact) != len(full["rows"]) or () not in exact
            or not exact.keys() <= quick.keys() or len(exact) < 4):
        raise ModelError("Each confirmed variant must have one matched screen.")
    errors = {}
    for key, row in exact.items():
        other = quick[key]
        if row["inputs"]["solver"] != other["inputs"]["solver"] or row["coverage"] != other["coverage"]:
            raise ModelError("Solver or coverage mismatch.")
        errors["+".join(key) or "baseline"] = {
            "score_error": {k: other["scores"][k]-v for k, v in row["scores"].items()},
            "max_abs_air_peak_c": max(abs(other["air_peak_c"][k]-v) for k, v in row["air_peak_c"].items()),
        }
    order = {k: [r for r in screen["analyses"][k]["ranking"] if tuple(r) in exact] == v["ranking"]
             for k, v in full["analyses"].items()}
    return {"screen_minus_full": errors, "same_ranking_on_confirmed_set": order,
            "max_abs_score_error": {k: max(abs(e["score_error"][k]) for e in errors.values())
                                    for k in exact[()]["scores"]},
            "max_abs_air_peak_c": max(e["max_abs_air_peak_c"] for e in errors.values())}


def verify_report(path):
    report = read_json(path)
    folder = study_path(report["study_id"])
    if fingerprint(folder / "contract.json") != report["contract_sha256"]:
        raise ModelError("Frozen contract changed.")
    for row in report["rows"]:
        source = workspace_path(row["folder"])
        if any(fingerprint(source / name) != row["outputs"][name]
               for name in ("in.idf", "eplusout.end", "eplusout.err", "eplusout.sql")):
            raise ModelError("Simulation artifacts changed.")
    return report


def confirmation(screen, full):
    return {"screen": display_path(screen), "full": display_path(full),
            "screen_sha256": fingerprint(screen), "full_sha256": fingerprint(full),
            **compare(verify_report(screen), verify_report(full))}


def latest_confirmed(study_id):
    """Read the last complete paired study, never an orphaned screening report."""
    root = workspace_path(f"workbench/physics/{study_id}")
    candidates = sorted(root.glob("*/confirmation.json"), key=lambda f: f.stat().st_mtime_ns)
    if not candidates:
        raise ModelError("该批次还没有完成组合复核。")
    index = read_json(candidates[-1])
    paths = [workspace_path(index[k]) for k in ("screen", "full")]
    if any(path.parent.parent != root or path.name != "report.json" for path in paths):
        raise ModelError("Unexpected confirmation path.")
    if candidates[-1].parent != paths[0].parent:
        raise ModelError("Confirmation and screening paths do not match.")
    checked = confirmation(*paths)
    if any(index.get(k) != v for k, v in checked.items()):
        raise ModelError("Confirmation or source reports changed.")
    report = read_json(paths[1])
    if report["study_id"] != study_id:
        raise ModelError("Unmatched study.")
    contract = read_json(study_path(study_id) / "contract.json")
    options = {r["id"]: r for r in contract["candidates"]}
    rows = [dict(parameters=[options[k]["parameter"] for k in row["options"]],
                 scores={"SET": row["scores"]["SET"]}, air_peak_c=max(row["air_peak_c"].values()),
                 folder=row["folder"]) for row in report["rows"]]
    screens = read_json(paths[0])["rows"]
    return dict(rows=rows, path=index["full"], errors={"SET": checked["max_abs_score_error"]["SET"]},
                criterion=index["criterion"],
                screened=len(screens), screened_reused=sum(x["cache_hit"] for x in screens),
                confirmed_reused=sum(x["cache_hit"] for x in report["rows"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screen", type=Path)
    parser.add_argument("full", type=Path)
    args = parser.parse_args()
    print(json.dumps(confirmation(args.screen.resolve(), args.full.resolve()), indent=2))
