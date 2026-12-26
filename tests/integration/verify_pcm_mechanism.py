"""Compare an instrumented native CondFD test cell with and without latent storage."""

import argparse
from datetime import datetime
import json
import re
import subprocess

from agent.energyplus.catalog import get_model, read_json
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.phase_change_material import phase_change_idf, verify_phase_change
from agent.energyplus.simulation import resolve_workflow_inputs
from agent.metrics.energyplus_sql import open_outputs, output_series
from agent.metrics.resilience import score_resilience
from agent.tests.integration.verify_taoyuan_roof import MODEL
from agent.workspace import atomic_text, display_path, workspace_path


TARGET = "Test PCM Wall"
MATERIAL = {"name": "Test gypsum reference", "thickness_m": 0.01905, "conductivity_w_mk": 0.7264224,
            "density_kg_m3": 1601.846, "specific_heat_j_kgk": 836.8,
            "temperature_enthalpy": [[-20, 0.01], [20, 33400], [20.5, 70000], [100, 137000]]}
SOURCE = "https://bigladdersoftware.com/epx/docs/25-1/input-output-reference/group-surface-construction-elements.html#materialpropertyphasechange"


def plasterboard():
    """Table 5 and Eq. 9, specific enthalpy relative to -30 °C."""
    mass_per_area = 25.0
    cp = 28300 / mass_per_area
    latent_step = 300000 / mass_per_area / 3
    points = [[t, (t + 30) * cp + increments * latent_step]
              for t, increments in [(-30, 0), (20, 0), (21, 1), (22, 2), (23, 3), (100, 3)]]
    return {"name": "Literature plasterboard 23C", "thickness_m": 0.025,
            "conductivity_w_mk": 0.27, "density_kg_m3": 1000.0,
            "specific_heat_j_kgk": cp, "temperature_enthalpy": points}


def cell(stock=MATERIAL):
    lines = [
        "Version,25.2;",
        "Timestep,60;",
        "SimulationControl,No,No,No,No,Yes;",
        "Building,Test Cell,0,Suburbs,0.04,0.4,MinimalShadowing,30,6;",
        "GlobalGeometryRules,UpperLeftCorner,Counterclockwise,World;",
        "HeatBalanceAlgorithm,ConductionFiniteDifference;",
        "RunPeriod,Test Window,8,8,2026,8,12,2026,,No,No,No,No;",
        "Zone,Test Cell;",
        "ScheduleTypeLimits,Temperature,-60,100,Continuous,Temperature;",
        "Schedule:Compact,Forced Wall Temperature,Temperature,Through: 12/31,For: AllDays,"
        "Until: 08:00,15,Until: 20:00,40,Until: 24:00,15;",
        "SurfaceProperty:OtherSideCoefficients,Wall Forcing,0,0,1,0,0,0,0,Forced Wall Temperature;",
        f"Material,{stock['name']},Smooth,{stock['thickness_m']},{stock['conductivity_w_mk']},"
        f"{stock['density_kg_m3']},{stock['specific_heat_j_kgk']},0.9,0.92,0.92;",
        "Material,Thermal Mass,MediumRough,0.1,0.8,1800,900,0.9,0.7,0.7;",
        f"Construction,Reference wall,{stock['name']};",
        "Construction,Other surfaces,Thermal Mass;",
        "Output:Diagnostics,DisplayAdvancedReportVariables;",
        "Output:SQLite,Simple;",
        "Output:Variable,Environment,Site Outdoor Air Barometric Pressure,Timestep;",
        "Output:Variable,Test Cell,Zone Mean Air Temperature,Timestep;",
        "Output:Variable,Test Cell,Zone Air Relative Humidity,Timestep;",
        "Output:Variable,Test Cell,Zone Mean Radiant Temperature,Timestep;",
        f"Output:Variable,{TARGET},Surface Inside Face Conduction Heat Transfer Rate per Area,Timestep;",
    ]
    for index in range(1, 3):
        lines += [f"Output:Variable,{TARGET},CondFD Surface Temperature Node {index},Timestep;",
                  f"Output:Variable,{TARGET},CondFD Surface Heat Capacitance Inner Half Node {index},Timestep;"]
    for name, kind, points in [
        (TARGET, "Wall", "0,0,3, 0,0,0, 4,0,0, 4,0,3"),
        ("North Wall", "Wall", "4,4,3, 4,4,0, 0,4,0, 0,4,3"),
        ("West Wall", "Wall", "0,4,3, 0,4,0, 0,0,0, 0,0,3"),
        ("East Wall", "Wall", "4,0,3, 4,0,0, 4,4,0, 4,4,3"),
        ("Roof", "Roof", "0,4,3, 0,0,3, 4,0,3, 4,4,3"),
        ("Floor", "Floor", "0,0,0, 0,4,0, 4,4,0, 4,0,0"),
    ]:
        assembly, bound = ("Reference wall", "OtherSideCoefficients,Wall Forcing") if name == TARGET else (
            "Other surfaces", "Adiabatic,")
        lines.append(f"BuildingSurface:Detailed,{name},{kind},{assembly},Test Cell,,{bound},NoSun,NoWind,Autocalculate,4,{points};")
    return "\n".join(lines) + "\n"


def solve(folder, weather, solver, use_pcm, material=MATERIAL):
    folder.mkdir()
    source = folder / "in.idf"
    source.write_text(cell(material) + (phase_change_idf(material) if use_pcm else ""), encoding="utf8")
    if use_pcm:
        receipt = verify_phase_change(source, material, TARGET)
    else:
        receipt = {"algorithm": "CondFD", "material": material["name"]}
    with (folder / "solver.log").open("wb") as log:
        subprocess.run([str(solver), "-w", str(weather), "-d", str(folder), str(source)],
                       stdout=log, stderr=subprocess.STDOUT, timeout=180, check=True)
    return receipt


def series(connection, name, key, unit):
    return output_series(connection, name, key, unit)[1]


def collect(before_path, after_path, interval=(20, 20.5)):
    with open_outputs(before_path) as before, open_outputs(after_path) as after:
        nodes = {}
        rows = after.execute("""
            SELECT Name, Units FROM ReportDataDictionary WHERE KeyValue=? COLLATE NOCASE AND
            (Name LIKE 'CondFD Surface Temperature Node %' OR Name LIKE 'CondFD Surface Heat Capacitance Inner Half Node %')
        """, (TARGET,))
        for name, unit in rows:
            index = re.search(r"\d+$", name).group()
            readings = [(min(values), max(values)) for values in (series(before, name, TARGET, unit),
                                                                   series(after, name, TARGET, unit))]
            nodes.setdefault(index, {})["temperature" if "Temperature" in name else "capacitance"] = readings
        baked = [row for row in nodes.values() if "temperature" in row and "capacitance" in row
                 and row["temperature"][1][0] < interval[0] < interval[1] < row["temperature"][1][1]
                 and row["capacitance"][1][1] > 2 * row["capacitance"][0][1]]
        if not baked:
            raise RuntimeError(f"No node traversed the melt interval with a latent-capacity signal: {nodes}.")
        temperatures = [series(conn, "Zone Mean Air Temperature", "Test Cell", "C") for conn in (before, after)]
        t0, t1, t2 = datetime(2026, 8, 9), datetime(2026, 8, 10), datetime(2026, 8, 13)
        scores = [score_resilience(conn, ["Test Cell"], t0, t1, t2, "outage") for conn in (before, after)]
        return {"nodes_min_max_before_after": nodes, "zone_peak_c_before_after": [max(x) for x in temperatures],
                "test_cell_SET_before_after": scores}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", default="pcm-native-mechanism")
    parser.add_argument("--plasterboard", action="store_true", help="Test the published 23 °C plasterboard proxy")
    args = parser.parse_args()
    material = plasterboard() if args.plasterboard else MATERIAL
    source = "https://doi.org/10.3390/app11104680" if args.plasterboard else SOURCE
    interval = (20, 23) if args.plasterboard else (20, 20.5)
    root = workspace_path(f"workbench/{args.id}")
    root.mkdir()
    model = get_model(**MODEL)
    _, _, _, weather, _ = resolve_workflow_inputs(model.folder, {"entry": model.entry.relative_to(model.folder).as_posix(), "original_workflow": read_json(model.entry)})
    solver = resolve_openstudio().parent.parent / "EnergyPlus/energyplus"
    before, after = root / "baseline", root / "candidate"
    solve(before, weather, solver, False, material)
    readback = solve(after, weather, solver, True, material)
    summary = collect(before / "eplusout.sql", after / "eplusout.sql", interval)
    report = {"scope": "native test cell, prescribed boundary cycle, no actual B518 PCM product",
              "parameter_source": source, "material": material, "candidate": readback, "metrics": summary,
              "baseline": display_path(before), "candidate_outputs": display_path(after)}
    atomic_text(root / "acceptance.json", json.dumps(report, indent=2) + "\n")
    print(display_path(root / "acceptance.json"))


if __name__ == "__main__":
    main()
