"""1227 VT-only contrast. Run from dissertation root with python -m agent.tests.integration.verify_glazing_vt."""

import argparse
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.energyplus.glazing import representative_glazing
from agent.energyplus.native import convert_idf, energyplus_executable
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.scenario_runs import (
    MEASURE,
    adapter_digest,
    annual_weather,
    configure_scenario,
)
from agent.research.physics_matrix import aggregate_weather
from agent.workspace import fingerprint

EP = energyplus_executable()
ROOT = Path(os.environ.get("EAA_VT_ROOT", "agent/workbench/vt-1227")).resolve()
CASES = {
    "taoyuan": ("taoyuan_11a_b_l0", "taoyuan_20261227_r6", 2026, 271),
    "liyuan": ("liyuan_2_tower", "liyuan_20261227_r4", 2023, 46),
}
VT = "visible_transmittance"
GLASS = "WindowMaterial:SimpleGlazingSystem"
NAME = "EAA VT test"
TEMP = "Zone Mean Air Temperature"
OUT = ["Zone Other Equipment Convective Heating Rate", "Zone Other Equipment Latent Gain Rate"]
COMFORT = [TEMP, "Zone Air Relative Humidity", "Zone Mean Radiant Temperature"]
LOAD = [
    "Zone Ideal Loads Zone Sensible Heating Energy",
    "Zone Ideal Loads Zone Sensible Cooling Energy",
    "Zone Ideal Loads Zone Total Cooling Energy",
]


def ideal(model, zones):
    # Auxiliary demand diagnostic only: replace the cooling proxies and their EMS.
    assert all(
        v["fuel_type"] == "None" and v["design_level"] < 0 for v in model.pop("OtherEquipment").values()
    )
    for key in list(model):
        if key.startswith("EnergyManagementSystem:"):
            del model[key]
    for name, value in (("dual", 4), ("heat", 18), ("cool", 26)):
        model.setdefault("Schedule:Constant", {})["VT " + name] = {"hourly_value": value}
    model["ThermostatSetpoint:DualSetpoint"] = {
        "VT setpoints": {
            "heating_setpoint_temperature_schedule_name": "VT heat",
            "cooling_setpoint_temperature_schedule_name": "VT cool",
        }
    }
    for z in zones:
        model.setdefault("ZoneControl:Thermostat", {})[z + " thermostat"] = {
            "zone_or_zonelist_name": z,
            "control_type_schedule_name": "VT dual",
            "control_1_object_type": "ThermostatSetpoint:DualSetpoint",
            "control_1_name": "VT setpoints",
        }
        model.setdefault("ZoneHVAC:EquipmentConnections", {})[z + " connections"] = {
            "zone_name": z,
            "zone_conditioning_equipment_list_name": z + " equipment",
            "zone_air_inlet_node_or_nodelist_name": z + " supply",
            "zone_air_node_name": z + " air",
            "zone_return_air_node_or_nodelist_name": z + " return",
        }
        model.setdefault("ZoneHVAC:EquipmentList", {})[z + " equipment"] = {
            "equipment": [
                {
                    "zone_equipment_cooling_sequence": 1,
                    "zone_equipment_heating_or_no_load_sequence": 1,
                    "zone_equipment_name": z + " ideal",
                    "zone_equipment_object_type": "ZoneHVAC:IdealLoadsAirSystem",
                }
            ]
        }
        model.setdefault("ZoneHVAC:IdealLoadsAirSystem", {})[z + " ideal"] = {
            "zone_supply_air_node_name": z + " supply",
            "heating_limit": "NoLimit",
            "cooling_limit": "NoLimit",
            "dehumidification_control_type": "None",
            "humidification_control_type": "None",
        }


def prepare(b, mode):
    owner, rev, year, count = CASES[b]
    path = Path("agent/models").resolve() / owner / rev
    base = path / "solver/in.idf"
    folder = ROOT / b / mode
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "settings.json").exists() or (folder / "adapter").exists():
        raise FileExistsError("Use a fresh EAA_VT_ROOT or --compare for existing runs")
    original = convert_idf(base, EP)
    assert not any(k.lower().startswith("daylighting:") for k in original)
    zones = sorted(
        "TZ_" + n.split("_", 1)[1] for n in original["OtherEquipment"] if n.startswith("ACMoistureRemoval_")
    )
    assert len(zones) == (130 if b == "taoyuan" else 28) and set(zones) <= original["Zone"].keys()
    weights = {z: original["Zone"][z].get("multiplier", 1) for z in zones}
    if mode == "outage":
        copy = folder / "adapter"
        if not (copy / "run/in.idf").exists():
            shutil.copytree(path, copy)
            workflow = copy / (b + ".osw")
            configure_scenario(
                workflow,
                copy,
                {
                    "scenario": "outage",
                    "zones": zones,
                    "outage_date": f"{year}-08-09",
                    "start_hour": 0,
                    "adapter_sha256": adapter_digest(MEASURE.parent, 24),
                },
            )
            with (folder / "translate.log").open("w") as log:
                subprocess.run(
                    [resolve_openstudio(), "run", "-m", "-w", workflow],
                    cwd=copy,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
        model = convert_idf(copy / "run/in.idf", EP)
        (weather,) = (path / "inputs").glob("*.epw")
        if b == "taoyuan":
            aggregate_weather(weather, folder / "ten.epw")
            weather = folder / "ten.epw"
        next(iter(model["Timestep"].values()))["number_of_timesteps_per_hour"] = 6
        period = next(iter(model["RunPeriod"].values()))
        period.update(begin_month=7, begin_day_of_month=26, end_month=8, end_day_of_month=12)
        period.pop("day_of_week_for_start_day", None)
        if b == "taoyuan":
            # Prevent cyclic AC control during repeated initialization days only.
            # Restore the unmodified control from July 26, 14 days before outage.
            guarded = 0
            for key, program in model["EnergyManagementSystem:Program"].items():
                if (
                    key.endswith("DynamicController") and not key.endswith("InitializeDynamicController")
                ) or key.startswith("WetCoilMoisture"):
                    lines = program["lines"]
                    actuator = lines[-1]["program_line"].split()[1]
                    assert actuator in model["EnergyManagementSystem:Actuator"]
                    program["lines"] = (
                        [{"program_line": x} for x in ("IF WarmupFlag", f"SET {actuator} = 0", "ELSE")]
                        + lines
                        + [{"program_line": "ENDIF"}]
                    )
                    guarded += 1
            assert guarded == 260
        fields = COMFORT + OUT
        freq = "Timestep"
    else:
        model = original
        (weather,) = (Path("models").resolve() / owner / "inputs/weather").glob("*TMY*.epw")
        year = annual_weather(weather)
        next(iter(model["Timestep"].values()))["number_of_timesteps_per_hour"] = 1
        period = next(iter(model["RunPeriod"].values()))
        period.update(
            begin_month=1,
            begin_day_of_month=1,
            end_month=12,
            end_day_of_month=31,
            begin_year=year,
            end_year=year,
        )
        period.pop("day_of_week_for_start_day", None)
        freq = "Hourly"
        fields = OUT + [TEMP]
        if mode == "ideal":
            ideal(model, zones)
            fields = LOAD
    windows = model["FenestrationSurface:Detailed"]
    targets = [
        w
        for w in windows.values()
        if w["surface_type"] == "Window"
        and model["BuildingSurface:Detailed"][w["building_surface_name"]]["outside_boundary_condition"]
        == "Outdoors"
        and w["construction_name"] != "Clear Aperture Optical Proxy"
    ]
    assert len(targets) == count
    for w in targets:
        w["construction_name"] = NAME
    model["Construction"][NAME] = {"outside_layer": NAME + " layer"}
    mats = model[GLASS]
    data = {
        "source": fingerprint(base),
        "weather": fingerprint(weather),
        "engine": fingerprint(EP),
        "zones": weights,
        "year": year,
        "count": count,
    }
    model["Output:Variable"] = {}

    def add(key, var):
        v = model["Output:Variable"]
        v[str(len(v) + 1)] = {"key_value": key, "variable_name": var, "reporting_frequency": freq}

    for var in fields:
        add("*", var)
    if mode == "outage":
        add("Environment", "Site Outdoor Air Barometric Pressure")
        add("Baseline Grid Available", "Schedule Value")
    for k in list(model):
        if k.lower().startswith("output:meter"):
            del model[k]
    model["Output:Meter"] = {
        str(i): {"key_name": name, "reporting_frequency": freq}
        for i, name in enumerate(["Electricity:Facility", "InteriorLights:Electricity"])
    }
    model["Output:SQLite"] = {"audit": {"option_type": "SimpleAndTabular"}}
    jobs = []
    for g in representative_glazing():
        if g["cell"] not in ("B4", "B5", "B6"):
            continue
        mats[NAME + " layer"] = {
            "u_factor": g["u_factor"],
            "solar_heat_gain_coefficient": g["shgc"],
            "visible_transmittance": g[VT],
        }
        sub = folder / g["cell"]
        if b == "taoyuan" and mode == "outage":
            sub = sub / "converged"
        sub.mkdir(parents=True, exist_ok=True)
        source = sub / "in.epJSON"
        content = json.dumps(model, sort_keys=True)
        if source.exists() and source.read_text() != content:
            raise ValueError("Refusing to overwrite different inputs")
        source.write_text(content)
        jobs.append((sub, weather))
    assert len(jobs) == 3
    (folder / "settings.json").write_text(json.dumps(data, indent=2))
    return jobs


def solve(job):
    folder, weather = job
    end = folder / "eplusout.end"
    if end.exists():
        raise FileExistsError("Use a fresh EAA_VT_ROOT or --compare for existing runs")
    print("start", folder, flush=True)
    with (folder / "solver.log").open("w") as log:
        proc = subprocess.run(
            [EP, "-w", weather, "in.epJSON"], cwd=folder, stdout=log, stderr=subprocess.STDOUT, check=False
        )
    print(folder, proc.returncode, (folder / "solver.log").read_text()[-170:], flush=True)

    proc.check_returncode()


def read_matrix(db, size):
    import numpy as np

    labels = dict(
        db.execute(
            "select ReportDataDictionaryIndex,Name||'|'||coalesce(KeyValue,'') from ReportDataDictionary"
        )
    )
    times = db.execute(
        "select TimeIndex,Year,Month,Day,Hour,Minute,Interval from Time where coalesce(warmupflag,0)=0 order by TimeIndex"
    ).fetchall()
    assert len(times) == size and len(set(labels.values())) == len(labels)
    from datetime import datetime, timedelta

    dt = 10 if size == 2592 else 60
    start = datetime(times[0][1], times[0][2], times[0][3])
    for i, (t, y, m, d, h, minute, interval) in enumerate(times):
        assert (
            interval == dt
            and t == i + 1
            and datetime(y, m, d) + timedelta(hours=h, minutes=minute)
            == start + timedelta(minutes=dt * (i + 1))
        )
    values = np.full((max(labels) + 1, size), np.nan)
    cur = db.execute("select ReportDataDictionaryIndex,TimeIndex,Value from ReportData")
    while rows := cur.fetchmany(50000):
        idx, ts, x = np.array(rows).T
        values[idx.astype(int), ts.astype(int) - 1] = x
    result = {k: values[i] for i, k in labels.items()}
    assert all(np.isfinite(x).all() for x in result.values())
    return times, result


def compare(b, mode):
    import numpy as np

    from agent.energyplus.run_results import outage_window
    from agent.metrics.energyplus_sql import open_outputs
    from agent.metrics.resilience import score_resilience

    folder = ROOT / b / mode
    meta = json.loads((folder / "settings.json").read_text())
    owner, rev, _, count = CASES[b]
    assert (
        meta["source"] == fingerprint(Path("agent/models") / owner / rev / "solver/in.idf")
        and meta["count"] == count
    )
    weights = meta["zones"]
    outage = mode == "outage"
    size = 2592 if outage else 8760
    results = {}
    for cell, vt in zip(["B4", "B5", "B6"], [0.2, 0.5, 0.8]):
        path = folder / cell
        if b == "taoyuan" and mode == "outage":
            path = path / "converged"
        if (path / "gpu/in.epJSON").is_file():
            assert fingerprint(path / "in.epJSON") == fingerprint(path / "gpu/in.epJSON")
            path = path / "gpu"
        source = path / "in.epJSON"
        model = json.loads(source.read_text())
        glass = model[GLASS][NAME + " layer"]
        assert glass == {"u_factor": 3.4, "solar_heat_gain_coefficient": 0.5, "visible_transmittance": vt}
        assert (
            sum(w["construction_name"] == NAME for w in model["FenestrationSurface:Detailed"].values())
            == meta["count"]
        )
        del glass[VT]
        if cell == "B4":
            control = model
        assert control == model
        sql = path / "eplusout.sql"
        status = (path / "eplusout.end").read_text().strip()
        assert "Completed Successfully" in status and " 0 Severe Errors" in status
        with open_outputs(sql) as db:
            times, values = read_matrix(db, size)
            if cell == "B4":
                base = values
                base_times = times
            assert values.keys() == base.keys() and times == base_times
            diff = max(float(np.max(np.abs(x - base[k]))) for k, x in values.items())
            stats = {}
            if outage:
                date = f"{meta['year']}-08-09"
                event = outage_window({"outage_date": date, "start_hour": 0, "outage_hours": 24})
                idx = [i for i, t in enumerate(times) if t[2:4] == (8, 9)]
                assert len(idx) == 144 and values["Schedule Value|BASELINE GRID AVAILABLE"][idx].max() == 0
                assert sum(values["Schedule Value|BASELINE GRID AVAILABLE"] == 0) == 144
                assert not values["Electricity:Facility|"][idx].any()
                assert all(not values[k + "|" + z][idx].any() for z in weights for k in OUT)
                scores = score_resilience(db, list(weights), *event, "outage")["zones"]
                if cell == "B4":
                    base_scores = scores
                stats["all_set_metrics_identical"] = scores == base_scores
                stats["mean_SET_degree_hours"] = sum(
                    scores[z]["SET"]["degree_hours_c_h"] * w for z, w in weights.items()
                ) / sum(weights.values())
                stats["max_SET_C"] = max(s["SET"]["peak_index_c"] for s in scores.values())
                (path / "set.json").write_text(json.dumps(scores, indent=2))
            elif mode == "annual":
                stats["facility_kWh"] = values["Electricity:Facility|"].sum() / 3.6e6
                stats["lighting_kWh"] = values["InteriorLights:Electricity|"].sum() / 3.6e6
                for key, var in zip(("sensible_removed_kWh", "latent_removed_kWh"), OUT):
                    stats[key] = -sum(w * values[var + "|" + z].sum() for z, w in weights.items()) / 1000
            else:
                # EP's ideal air system energy already includes zone multipliers.
                for key, var in zip(("heating_kWh", "cooling_sensible_kWh", "cooling_total_kWh"), LOAD):
                    stats[key] = sum(values[var + "|" + z + " IDEAL"].sum() for z in weights) / 3.6e6
        results[cell] = {
            "vt": vt,
            "stats": stats,
            "max_abs_delta": diff,
            "series": len(values),
            "steps": size,
            "input_sha256": fingerprint(source),
            "sql_sha256": fingerprint(sql),
            "status": status,
        }
        print(b, mode, cell, diff, stats, flush=True)
    (folder / "comparison.json").write_text(json.dumps({"meta": meta, "cases": results}, indent=2))


def report():
    """Compact audit record, without simulation outputs or absolute paths."""
    summary = {
        "engine": "EnergyPlus 25.2.0",
        "u_factor": 3.4,
        "shgc": 0.5,
        "reference": "B4",
        "buildings": {},
    }
    for b, (owner, rev, year, count) in CASES.items():
        cases = {}
        summary["buildings"][rev] = cases
        for mode in ("outage", "annual", "ideal"):
            run = json.loads((ROOT / b / mode / "comparison.json").read_text())
            meta = run["meta"]
            assert meta["source"] == fingerprint(Path("agent/models") / owner / rev / "solver/in.idf")
            assert set(run["cases"]) == {"B4", "B5", "B6"} and meta["count"] == count
            zones = meta.pop("zones")
            meta.update(zone_count=len(zones), zone_multiplier_sum=sum(zones.values()))
            cases[mode] = run
    print(json.dumps(summary, indent=2, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("outage", "annual", "ideal", "report"))
    parser.add_argument("--compare", nargs="?", const="both", choices=("both", *CASES))
    args = parser.parse_args()
    mode = args.mode
    if not __debug__:
        raise RuntimeError("Assertions must be enabled for evidence checks")
    if mode == "report":
        report()
    elif args.compare:
        for b in CASES:
            if args.compare in ("both", b):
                compare(b, mode)
    else:
        with ThreadPoolExecutor(2) as pool:
            jobs = list(pool.map(lambda b: prepare(b, mode), CASES))
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(solve, [job for pair in zip(*jobs) for job in pair]))
