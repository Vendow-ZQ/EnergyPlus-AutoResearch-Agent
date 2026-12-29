"""Compare catalog products in the registered TY17 whole-building screening path."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
from uuid import uuid4

from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.glazing import whole_building_options
from agent.energyplus.native import convert_idf, energyplus_executable
from agent.energyplus.run_results import load_simulation_result
from agent.energyplus.scenario_runs import audit_simulation
from agent.energyplus.simulation import launch_solver
from agent.metrics.energyplus_sql import open_outputs, output_series
from agent.metrics.resilience import score_resilience
from agent.research.physics_matrix import aggregate_weather, build
from agent.research.store import save_json
from agent.workspace import display_path, fingerprint, workspace_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", nargs="+", default=["glass-v1-A1", "glass-v1-B5", "glass-v1-C9"])
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    model = get_model("taoyuan_11a_b_l0", "taoyuan_20261217_031115")
    options = {i["parameter"]["product"]["id"]: i for i in whole_building_options(model)}
    ids = list(options) if args.all else args.products
    if len(set(ids)) != len(ids) or not set(ids) <= options.keys():
        raise ModelError("Select distinct catalog IDs.")
    run = load_simulation_result(dict(candidate_id="base-55faf423fefb0b03-7548517a", run_id="ty17-v1-reference"))
    original = run.artifact_paths()[1]
    solver = energyplus_executable()
    weather, = workspace_path("models/taoyuan_11a_b_l0/taoyuan_20261217_031115/inputs").glob("*.epw")
    if (not solver or fingerprint(solver) != run.settings["solver_sha256"]
            or fingerprint(weather) != run.settings["weather_sha256"]):
        raise ModelError("Weather or solver mismatch.")
    root = workspace_path("workbench/ty17-winter") / uuid4().hex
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
            _, solar, _ = output_series(db, "Surface Window Transmitted Solar Radiation Rate",
                                        "Window_F05_B518", "W", window=(t0,t1))
            metrics = score_resilience(db, run.zones, t0, t1, t2, "outage")
        result = dict(product=item["parameter"]["product"] if item else None,
                      count=item["target"]["count"] if item else 0, mean_solar_w=fmean(solar),
                      SET=metrics["zones"]["TZ_F05_B518"]["SET"], audit=audit,
                      idf=fingerprint(idf), sql=fingerprint(sql))
        save_json(folder/"summary.json",result)
        print(key, result["mean_solar_w"], result["SET"]["degree_hours_c_h"], flush=True)
        return result

    keys = ["baseline", *ids]
    with ThreadPoolExecutor(3) as pool:
        cases = dict(zip(keys, pool.map(solve, keys), strict=True))
    save_json(root/"report.json",dict(cases=cases, source=fingerprint(original),
              weather=fingerprint(root/"screen.epw"), solver=fingerprint(solver)))


if __name__ == "__main__":
    main()
