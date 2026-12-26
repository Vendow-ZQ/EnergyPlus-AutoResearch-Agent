"""Matched 10-min all-window diagnostics on direct copies of the two archived solver inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from agent.energyplus.catalog import read_json, ModelError
from agent.energyplus.native import energyplus_executable, convert_idf
from agent.energyplus.simulation import launch_solver
from agent.energyplus.scenario_runs import audit_simulation
from agent.energyplus.run_results import load_simulation_result
from agent.metrics.energyplus_sql import open_outputs, output_series_many
from agent.research.physics_matrix import aggregate_weather, patch
from agent.research.store import save_json
from agent.workspace import fingerprint, workspace_path, display_path

SOLAR = "Surface Window Transmitted Solar Radiation Rate"
LIT = "Surface Outside Face Sunlit Fraction"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--alternate", action="store_true")
    alternate = parser.parse_args().alternate
    report = read_json(workspace_path("workbench/ty17-v2-window_shading/experiments/outage/measure-acceptance-set.json"))
    root = workspace_path("workbench/ty17-shading-check") / uuid4().hex
    root.mkdir(parents=True)
    weather = root/"screen.epw"
    run = load_simulation_result(dict(candidate_id="ty17-v2-window_shading",run_id="outage"))
    source = next(workspace_path("models/taoyuan_11a_b_l0/taoyuan_20261217_031115/inputs").glob("*.epw"))
    solver = energyplus_executable()
    if fingerprint(source) != run.settings["weather_sha256"] or fingerprint(solver) != run.settings["solver_sha256"]:
        raise ModelError("Unmatched weather or simulator")
    aggregate_weather(source, weather)
    targets = report["candidate"]["target"]["members"]
    t0,t1,_ = run.outage_window()

    def simulate(key):
        original = workspace_path(report["physics"][key+"_idf"])
        folder = root/key
        folder.mkdir()
        idf = folder/"in.idf"
        text = patch(original.read_text(), "Timestep", "", 6)
        text += "".join(f"\nOutput:Variable,{r['name']},{v},Timestep;" for r in targets
                        if r["name"] != "Window_F05_B518" for v in (SOLAR,LIT))
        if alternate:
            text += "\nShadowCalculation,PolygonClipping,Periodic,20,15000,ConvexWeilerAtherton;"
        idf.write_text(text+"\n")
        model = convert_idf(idf,solver)
        if len(model.get("Shading:Building:Detailed",{})) != (141 if key=="candidate" else 0):
            raise ModelError("Unexpected shading inventory")
        code = launch_solver([str(solver), "-w", str(weather),"in.idf"],idf,folder/"solver.log",900,None)
        if code:
            raise ModelError(display_path(folder))
        audit = audit_simulation(folder,run.settings)
        if audit["interval_minutes"] != 10:
            raise ModelError("Step mismatch")
        with open_outputs(folder/"eplusout.sql") as db:
            return output_series_many(db,[(v,r["name"],unit) for r in targets for v,unit in [(SOLAR,"W"),(LIT,"")]],
                                      window=(t0,t1))

    with ThreadPoolExecutor(max_workers=2) as pool:
        before,after = pool.map(simulate,["baseline","candidate"])
    rows = {}
    for r in targets:
        values = {}
        for v,unit in [(SOLAR,"W"),(LIT,"")]:
            pair = v,r["name"],unit
            t,a,dt=before[pair]
            u,b,step=after[pair]
            if t!=u or dt!=step or len(a)!=144:
                raise ModelError("Misaligned outputs")
            values[v] = dict(baseline=sum(a)/len(a), candidate=sum(b)/len(b),
                             changed=sum(abs(x-y)>1e-7 for x,y in zip(a,b,strict=True)))
        rows[r["name"]]=values
    result = dict(path=display_path(root), minutes=10, alternate=alternate, windows=len(rows),
                  changed={v:sum(r[v]["changed"]>0 for r in rows.values()) for v in (SOLAR,LIT)},
                  mean_total_w={k:sum(r[SOLAR][k] for r in rows.values()) for k in ("baseline","candidate")})
    save_json(root/"report.json",dict(**result,rows=rows))
    print(result,flush=True)


if __name__=="__main__":
    main()
