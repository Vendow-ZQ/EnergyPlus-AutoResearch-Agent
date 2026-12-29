"""R6-only wall screening. Accept exactly one registered outage reference, no combinations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from statistics import fmean
import re
from uuid import uuid4

from agent.energyplus.catalog import get_model, ModelError, read_json
from agent.energyplus.insulation import FLUX, heat_flux_summary, properties
from agent.energyplus.native import convert_idf, energyplus_executable
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import audit_simulation
from agent.energyplus.simulation import launch_solver
from agent.energyplus.wall_boards import catalog
from agent.energyplus.wall_insulation import whole_building_options
from agent.metrics.energyplus_sql import open_outputs, output_series, output_series_many
from agent.metrics.resilience import score_resilience
from agent.research.physics_matrix import aggregate_weather, patch
from agent.research.store import save_json
from agent.workspace import display_path, fingerprint, workspace_path, tree_digest

ZONE = "TZ_F05_B518"
WITNESS = "Surface 1483"


def build(text, parsed, option):
    expected = deepcopy(parsed)
    text = patch(text, "Timestep", "", 6)
    timestep, = expected["Timestep"].values()
    if timestep["number_of_timesteps_per_hour"] != 60:
        raise ModelError("Expected original minute input.")
    timestep["number_of_timesteps_per_hour"] = 6
    if option is None:
        return text, expected
    members = option["target"]["members"]
    wall = members[0]["construction"]
    objects = parsed["BuildingSurface:Detailed"]
    targets = {n: o["zone_name"] for n, o in objects.items() if o["surface_type"] == "Wall"
               and o["outside_boundary_condition"] == "Outdoors"}
    if (len(members) != 218 or len(targets) != len(members)
            or targets != {m["name"]: m["zone"] for m in members}
            or targets.get(WITNESS) != ZONE+"_Balcony"
            or {n for n, o in objects.items() if o["construction_name"] == wall} != set(targets)
            or len(re.findall(r"(?im)^\s*"+re.escape(wall)+r"\s*[,;]", text)) != len(targets)+1):
        raise ModelError("Wall construction shared or model inventory changed.")
    stack = expected["Construction"][wall]
    outer, core, inner = members[0]["original_layers"]
    if stack != dict(outside_layer=outer, layer_2=core, layer_3=inner):
        raise ModelError("Unexpected original wall.")
    name = option["id"]
    p = properties(option["parameter"]["board"])
    p["specific_heat"] = p.pop("specificheat")
    material = dict(expected["Material"][core], **p)
    if name in expected["Material"]:
        raise ModelError("Conflicting material name.")
    expected["Material"][name] = material
    stack.update(layer_2=name, layer_3=core, layer_4=inner)
    pattern = rf"(?m)^(Construction,.*\n\s*{re.escape(wall)},.*\n\s*{re.escape(outer)},.*\n)"
    text, n = re.subn(pattern, lambda m: m[1]+f"  {name},\n", text)
    if n != 1:
        raise ModelError("Expected one registered exterior wall construction.")
    fields = ("roughness", "thickness", "conductivity", "density", "specific_heat",
              "thermal_absorptance", "solar_absorptance", "visible_absorptance")
    text += "\nMaterial,\n  "+",\n  ".join([name, *(str(material[k]) for k in fields)])+";\n"
    return text, expected


def trace(root, acceptance):
    """Keep the pre-outage state separate from subsequent changes and from the coarser run."""
    report = read_json(root/"report.json")
    t0, t1 = (datetime.fromisoformat(report[k]) for k in ("start","end"))
    def state(sql, step):
        outputs = {"air_c": ("Zone Mean Air Temperature", ZONE, "C"),
                   "radiant_c": ("Zone Mean Radiant Temperature", ZONE, "C"),
                   "rh_pct": ("Zone Air Relative Humidity", ZONE, "%"),
                   "balcony_ach": ("Zone Ventilation Current Density Air Change Rate", ZONE+"_BALCONY", "ach")}
        with open_outputs(sql) as db:
            series = output_series_many(db, list(outputs.values()), window=(t0-timedelta(minutes=10), t1))
            _, mixing, interval = output_series(db, "Zone Mixing Current Density Volume Flow Rate",
                                                ZONE, "m3/s", "Hourly", window=(t0, t1))
            if interval != 60:
                raise ModelError("Expected hourly mixing.")
        result = {"mixing_m3_s": dict(first_hour=mixing[0], during_outage=fmean(mixing))}
        for field, key in outputs.items():
            times, values, minutes = series[key]
            if minutes != step:
                raise ModelError("Unexpected zone timestep.")
            n = 10//step
            result[field] = dict(preceding_10min=fmean(values[:n]), first_10min=fmean(values[n:2*n]),
                                 during_outage=fmean(values[n:]))
        return dict(sql=display_path(sql), sha256=fingerprint(sql), stats=result)

    screening = {}
    for key, row in report["cases"].items():
        if key != "baseline" and key not in catalog():
            raise ModelError("Not a wall library ID.")
        screening[key] = state(root/key/"eplusout.sql", 10)
        if screening[key]["sha256"] != row["files"]["eplusout.sql"]:
            raise ModelError("Screen SQL changed.")
    minute = {}
    for location in acceptance:
        record = read_json(workspace_path(location))
        key = record["candidate"]["id"]
        if key not in screening or record["candidate"]["parameter"]["board"] != report["cases"][key]["board"]:
            raise ModelError("Different candidate.")
        for label, side in (("baseline", "baseline"), (key, "candidate")):
            sql = workspace_path(record["physics"][side+"_sql"])
            folder = sql.parents[1]
            spec = read_json(folder/"experiment.json")
            result = read_json(folder/"result.json")
            if (spec["baseline_sha256"] != report["inputs"]["model"]
                    or spec["weather_sha256"] != report["inputs"]["original_weather"]
                    or spec["solver_sha256"] != report["inputs"]["solver"]
                    or spec["scenario"] != "outage" or spec["case"] != side
                    or outage_window(spec)[:2] != (t0, t1) or result["status"] != "completed"
                    or result["artifact_sha256"]["eplusout.sql"] != fingerprint(sql)):
                raise ModelError("Different event or changed SQL.")
            if label in minute:
                if minute[label]["sql"] != display_path(sql):
                    raise ModelError("Expected one matched baseline.")
            else:
                minute[label] = state(sql, 1)
    target = root/("paired-state.json" if minute else "screen-state.json")
    save_json(target, dict(zone=ZONE, start=report["start"], end=report["end"],
                           screening=screening, minute=minute))
    print(display_path(target))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-id", default="r6-wall-ref")
    parser.add_argument("--workers", type=int, choices=range(1,5), default=3)
    parser.add_argument("--review", help="Recheck archived inputs, logs and raw SQL")
    parser.add_argument("--trace", help="Read pre-outage and event state from a screen directory")
    parser.add_argument("--acceptance", nargs="+", default=[], help="Minute acceptance records for --trace")
    args = parser.parse_args()
    if args.trace:
        root = workspace_path(args.trace)
        if root.parent != workspace_path("workbench/r6-walls"):
            raise ModelError("Use an R6 wall screen.")
        return trace(root, args.acceptance)
    model = get_model("taoyuan_11a_b_l0", "taoyuan_20261227_r6")
    options = {o["id"]: o for o in whole_building_options(model)}
    work = workspace_path("workbench")
    source, = [p for p in work.glob("base-*/experiments/*") if p.name == args.baseline_id]
    spec = read_json(source/"experiment.json")
    solver = energyplus_executable()
    weather, = (model.folder/"inputs").glob("*.epw")
    if (len(options) != 9 or spec["case"] != "baseline" or spec["scenario"] != "outage"
            or spec["zones"] != [ZONE] or [WITNESS, FLUX] not in spec["diagnostic_outputs"]
            or spec["outage_date"] != "2026-08-09" or spec["start_hour"] != 0 or spec.get("outage_hours",24) != 24
            or spec["baseline_sha256"] != tree_digest(model.folder)
            or fingerprint(solver) != spec["solver_sha256"] or fingerprint(weather) != spec["weather_sha256"]):
        raise ModelError("Unmatched study, model, weather or solver.")
    root = workspace_path(args.review) if args.review else work/"r6-walls"/uuid4().hex
    if root.parent != work/"r6-walls":
        raise ModelError("Review only R6 wall screens.")
    print(display_path(root), flush=True)
    reference = source/"simulation/in.idf"
    if not args.review:
        root.mkdir(parents=True)
        aggregate_weather(weather, root/"screen.epw")
        (root/"reference.idf").write_bytes(reference.read_bytes())
    inputs = dict(reference=display_path(reference), source=fingerprint(reference), model=spec["baseline_sha256"],
                  solver=fingerprint(solver), weather=fingerprint(root/"screen.epw"), original_weather=fingerprint(weather))
    if inputs["source"] != fingerprint(root/"reference.idf"):
        raise ModelError("Original IDF changed.")
    text = reference.read_text()
    parsed = convert_idf(reference, solver)
    t0, t1, t2 = outage_window(spec)

    def solve(key):
        item = options.get(key)
        folder = root/key
        new, expected = build(text, parsed, item)
        idf = folder/"in.idf"
        if not args.review:
            folder.mkdir()
            idf.write_text(new)
        if idf.read_text() != new or convert_idf(idf, solver) != expected:
            raise ModelError("Unexpected change to IDF: "+key)
        if not args.review and launch_solver([str(solver), "-w", str(root/"screen.epw"), "in.idf"],
                                             idf, folder/"solver.log", 7200, None):
            raise ModelError(display_path(folder))
        audit = audit_simulation(folder, spec)
        if (audit["interval_minutes"] != 10 or audit["audited_cooling_proxy_zones"] != 130
                or audit["event_max_facility_electricity_j_per_interval"] != 0):
            raise ModelError("Bad timestep or event coverage.")
        with open_outputs(folder/"eplusout.sql") as db:
            times, flux, minutes = output_series(db, FLUX, WITNESS, "W/m2", window=(t0,t1))
            metrics = score_resilience(db, spec["zones"], t0, t1, t2, "outage")
        result = dict(board=item["parameter"]["board"] if item else None,
                      changed_walls=len(item["target"]["members"]) if item else 0,
                      flux_wh_m2=heat_flux_summary(times,flux,minutes), SET=metrics["zones"][ZONE]["SET"],
                      audit=audit, files={f:fingerprint(folder/f) for f in
                                          ("in.idf","solver.log","eplusout.err","eplusout.end","eplusout.sql")})
        if not args.review:
            save_json(folder/"summary.json", result)
        elif result != read_json(folder/"summary.json"):
            raise ModelError("Screen evidence mismatch: "+key)
        print(key, result["SET"]["degree_hours_c_h"], flush=True)
        return result

    keys = ["baseline", *options]
    with ThreadPoolExecutor(args.workers) as pool:
        cases = dict(zip(keys, pool.map(solve, keys), strict=True))
    for row in cases.values():
        row["delta_c_h"] = row["SET"]["degree_hours_c_h"]-cases["baseline"]["SET"]["degree_hours_c_h"]
    report = dict(cases=cases, inputs=inputs, zone=ZONE, surface=WITNESS,
                  start=t0.isoformat(), end=t1.isoformat(), interval_minutes=10)
    if not args.review:
        save_json(root/"report.json", report)
    elif report != read_json(root/"report.json"):
        raise ModelError("Report differs from solver evidence.")


if __name__ == "__main__":
    main()
