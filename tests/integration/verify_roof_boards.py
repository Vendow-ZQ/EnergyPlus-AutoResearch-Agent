"""Compare roof boards in the registered TY17 whole-building screening path."""
import argparse
from math import isclose
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
from uuid import uuid4

from agent.energyplus.catalog import ModelError, get_model, read_json
from agent.energyplus.roof_boards import FLUX, heat_flux_summary
from agent.energyplus.roof_insulation import whole_building_options
from agent.energyplus.native import convert_idf, energyplus_executable
from agent.energyplus.run_results import load_simulation_result
from agent.energyplus.scenario_runs import audit_simulation
from agent.energyplus.simulation import launch_solver
from agent.metrics.energyplus_sql import open_outputs, output_series
from agent.metrics.resilience import score_resilience
from agent.research.physics_matrix import aggregate_weather, build
from agent.research.store import save_json
from agent.workspace import display_path, fingerprint, workspace_path


def review(root, run, options):
    """Read the paired SQL and preserve signs, coverage and provenance."""
    report = read_json(root/"report.json")
    cases = report["cases"]
    if (report["source"] != fingerprint(run.artifact_paths()[1])
            or report["weather"] != fingerprint(root/"screen.epw")
            or report["solver"] != run.settings["solver_sha256"]
            or not set(cases) <= {"baseline", *options} or "baseline" not in cases):
        raise ModelError("Unmatched screening inputs.")
    t0, t1, t2 = run.outage_window()
    results = {}
    baseline = cases["baseline"]["SET"]["degree_hours_c_h"]
    for key, row in cases.items():
        folder = root/key
        sql = folder/"eplusout.sql"
        if (row["idf"] != fingerprint(folder/"in.idf") or row["sql"] != fingerprint(sql)
                or "Completed Successfully" not in (folder/"eplusout.end").read_text()
                or row["board"] != (options[key]["parameter"]["board"] if key in options else None)):
            raise ModelError("Changed inputs, outputs or catalog: "+key)
        with open_outputs(sql) as db:
            times, flux, minutes = output_series(db, FLUX, "Surface 814", "W/m2", window=(t0,t1))
            score = score_resilience(db, run.zones, t0, t1, t2, "outage")["zones"]["TZ_F05_B518"]["SET"]
        if (minutes != 10 or not isclose(fmean(flux),row["mean_inside_flux_w_m2"])
                or score != row["SET"] or not row["audit"]["grid_schedule_verified"]
                or row["audit"]["event_max_facility_electricity_j_per_interval"] != 0):
            raise ModelError("Mismatched screening evidence: "+key)
        results[key] = dict(degree_hours_c_h=score["degree_hours_c_h"],
                            delta_c_h=score["degree_hours_c_h"]-baseline,
                            flux_wh_m2=heat_flux_summary(times,flux,minutes),
                            log_sha256=fingerprint(folder/"eplusout.err"))
    save_json(root/"comparison.json", dict(report_sha256=fingerprint(root/"report.json"),
              zone="TZ_F05_B518", surface="Surface 814", interval_minutes=10,
              start=t0.isoformat(), end=t1.isoformat(), cases=results))
    print(display_path(root/"comparison.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", nargs="+", default=["roof-v1-xps-100"])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--review", help="Recheck a completed workbench/ty17-boards/<id> without rerunning EnergyPlus")
    args = parser.parse_args()
    model = get_model("taoyuan_11a_b_l0", "taoyuan_20261217_031115")
    options = {i["parameter"]["board"]["id"]: i for i in whole_building_options(model)}
    ids = list(options) if args.all else args.products
    if len(set(ids)) != len(ids) or not set(ids) <= options.keys():
        raise ModelError("Select distinct catalog IDs.")
    run = load_simulation_result(dict(candidate_id="base-55faf423fefb0b03-7548517a", run_id="ty17-v1-reference"))
    if args.review:
        root = workspace_path(args.review)
        if root.parent != workspace_path("workbench/ty17-boards"):
            raise ModelError("Review only archived roof screens.")
        return review(root, run, options)
    original = run.artifact_paths()[1]
    solver = energyplus_executable()
    weather, = workspace_path("models/taoyuan_11a_b_l0/taoyuan_20261217_031115/inputs").glob("*.epw")
    if (not solver or fingerprint(solver) != run.settings["solver_sha256"]
            or fingerprint(weather) != run.settings["weather_sha256"]):
        raise ModelError("Weather or solver mismatch.")
    root = workspace_path("workbench/ty17-boards") / uuid4().hex
    root.mkdir(parents=True)
    print(display_path(root), flush=True)
    aggregate_weather(weather, root/"screen.epw")
    text = original.read_text()
    ref = root/"reference.idf"
    ref.write_text(text)
    parsed = convert_idf(ref, solver)
    t0,t1,t2 = run.outage_window()

    def solve(key):
        item = options.get(key)
        folder = root/key
        folder.mkdir()
        new, expected = build(text, parsed, [item] if item else [], 10)
        idf = folder/"in.idf"
        idf.write_text(new)
        if convert_idf(idf, solver) != expected:
            raise ModelError("Translated product or non-target data mismatch.")
        if launch_solver([str(solver), "-w", str(root/"screen.epw"), "in.idf"], idf, folder/"solver.log", 1800, None):
            raise ModelError(display_path(folder))
        audit = audit_simulation(folder, run.settings)
        if audit["interval_minutes"] != 10 or audit["audited_cooling_proxy_zones"] != 130:
            raise ModelError("Wrong timestep or scope.")
        sql = folder/"eplusout.sql"
        with open_outputs(sql) as db:
            _, flux, _ = output_series(db, "Surface Inside Face Conduction Heat Transfer Rate per Area",
                                        "Surface 814", "W/m2", window=(t0,t1))
            metrics = score_resilience(db, run.zones, t0, t1, t2, "outage")
        result = dict(board=item["parameter"]["board"] if item else None,
                      count=item["target"]["count"] if item else 0, mean_inside_flux_w_m2=fmean(flux),
                      SET=metrics["zones"]["TZ_F05_B518"]["SET"], audit=audit,
                      idf=fingerprint(idf), sql=fingerprint(sql))
        save_json(folder/"summary.json",result)
        print(key, result["mean_inside_flux_w_m2"], result["SET"]["degree_hours_c_h"], flush=True)
        return result

    keys = ["baseline", *ids]
    with ThreadPoolExecutor(4) as pool:
        cases = dict(zip(keys, pool.map(solve, keys), strict=True))
    if any(row["count"] != 29 or row["audit"]["event_max_facility_electricity_j_per_interval"] != 0
           for key,row in cases.items() if key != "baseline") or cases["baseline"]["audit"]["event_max_facility_electricity_j_per_interval"] != 0:
        raise ModelError("Incomplete roof coverage or outage.")
    save_json(root/"report.json",dict(cases=cases, source=fingerprint(original),
              weather=fingerprint(root/"screen.epw"), solver=fingerprint(solver)))
    review(root, run, options)


if __name__ == "__main__":
    main()
