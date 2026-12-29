"""Reproduce a one-minute, six-measure Taoyuan outage check in an isolated directory."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import shutil
import subprocess

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.inner_balcony import DOOR, MIXING, inventory, registered
from agent.energyplus.inspection import input_path
from agent.energyplus.measures import implementation
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import (
    MEASURE, adapter_digest, audit_simulation, configure_scenario, diagnostic_conditions,
)
from agent.energyplus.taoyuan_controls import EVENT
from agent.metrics.energyplus_sql import open_outputs, output_series_many
from agent.metrics.resilience import score_resilience
from agent.research.design_space import discover
from agent.workspace import fingerprint

ZONE = "TZ_F05_B518"
SOLAR = "Surface Window Transmitted Solar Radiation Rate"
OUTPUTS = [[ZONE, MIXING], ["OverlapLeft_F05_B518", SOLAR], ["Aperture_F05_B518", SOLAR],
           ["Always On Fraction", "Schedule Value"]]
# Match physical interventions by identity, independent of library order.
CASES = {"wall_insulation": .075, "reflective_roof": .30, "window_shading": .8, "natural_ventilation": 2,
         "window_glazing": "glass-v1-A1", "roof_insulation": "roof-v1-xps-100"}


def select(options, kind, wanted):
    def key(option):
        parameter = option["parameter"]
        if kind == "roof_insulation":
            return option["id"]
        if kind == "window_glazing":
            return parameter["product"]["id"]
        return parameter["value"]

    selected, = [o for o in options if o["type"] == kind and key(o) == wanted]
    return selected


def case_folder(root, case):
    return root / ("roof_board" if case == "roof_insulation" else case)


def period(text, pixel=False):
    """Keep native weather, step and warmup. Limit only the weather run to the audit window."""
    if len(re.findall(r"(?m)^RunPeriod,", text)) != 1 or not re.search(r"Timestep,\s*60;", text):
        raise ModelError("Expected one weather period and the native one-minute timestep.")
    if pixel:
        if "ShadowCalculation," in text:
            raise ModelError("Unexpected shadow calculation override.")
        text += "\nShadowCalculation,PixelCounting,Periodic,20,15000,SutherlandHodgman,512;\n"
        for part in ("Aperture", "OverlapLeft", "OverlapRight"):
            text += f"Output:Variable,{part}_F05_B518,Surface Outside Face Sunlit Fraction,Timestep;\n"
        text += f"Output:Variable,OverlapRight_F05_B518,{SOLAR},Timestep;\n"
    return re.sub(r"(?m)^RunPeriod,[^;]*;", "RunPeriod,Test,7,26,2026,8,12,2026,Sunday,No,No,No,Yes,Yes;", text)


def simulate(model, case, item, folder, spec):
    shutil.copytree(model.folder, folder)
    if item:
        measure = implementation(case)
        operation = measure.prepare(model, item, legacy=False)
        seed = input_path(model, "source")[0]
        edited = folder / seed.relative_to(model.folder)
        receipt = measure.apply(edited, operation)
        measure.verify(seed, edited, operation, receipt)
        (folder / "receipt.json").write_text(json.dumps([operation, receipt]))
    workflow = folder / model.entry.name
    weather = folder / json.loads(workflow.read_text())["weather_file"]
    configure_scenario(workflow, folder, spec)
    cli = resolve_openstudio()
    with (folder / "translate.log").open("w") as log:
        subprocess.run([cli, "run", "-m", "-w", workflow], cwd=folder, stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    run = folder / "minute"
    run.mkdir()
    (run / "in.idf").write_text(period((folder / "run/in.idf").read_text(), spec.get("pixel")))
    with (run / "solve.log").open("w") as log:
        subprocess.run([cli.parent.parent / "EnergyPlus/energyplus", "-w", weather, "in.idf"],
                       cwd=run, stdout=log, stderr=subprocess.STDOUT, check=True)


def inspect_case(model, case, item, root, spec):
    folder = case_folder(root, case)
    run = folder / "minute"
    actual = run / "in.idf"
    if actual.read_text() != period((folder / "run/in.idf").read_text(), spec.get("pixel")):
        raise ModelError(f"Unexpected solver input for {case}.")
    seed = input_path(model, "source")[0]
    if fingerprint(folder / "solver/in.idf") != model.manifest["source_idf_sha256"]:
        raise ModelError("Calibrated source mismatch.")
    weather = json.loads(model.entry.read_text())["weather_file"]
    if fingerprint(folder / weather) != fingerprint(model.folder / weather):
        raise ModelError("Weather mismatch.")
    inventory(actual)
    result = dict(input_sha256=fingerprint(actual))
    if item:
        measure = implementation(case)
        operation, receipt = json.loads((folder / "receipt.json").read_text())
        if operation != json.loads(json.dumps(measure.prepare(model, item, legacy=False))):
            raise ModelError(f"Receipt does not match the approved option for {case}.")
        source = measure.verify(seed, folder / seed.relative_to(model.folder), operation, receipt)
        solver = measure.verify(root / "base/minute/in.idf", actual, operation, receipt)
        if source["target_count"] != solver["target_count"] or solver["target_count"] != item["target"]["count"]:
            raise ModelError(f"Incomplete measure coverage for {case}.")
        result.update(option=item["id"], parameter=item["parameter"], targets=solver["target_count"])
    elif fingerprint(folder / seed.relative_to(model.folder)) != fingerprint(seed):
        raise ModelError("Control seed changed.")
    return result


def inspect_output(root, case, spec, result):
    run = case_folder(root, case) / "minute"
    if spec.get("pixel") and ",PixelCounting,Periodic,20,15000,SutherlandHodgman,512," not in (run / "eplusout.eio").read_text():
        raise ModelError("Expected PixelCounting 512 on both sides.")
    result["sql_sha256"] = fingerprint(run / "eplusout.sql")
    result["audit"] = audit_simulation(run, spec)
    t0, t1, t2 = outage_window(spec)
    with open_outputs(run / "eplusout.sql") as db:
        result["SET"] = score_resilience(db, [ZONE], t0, t1, t2, "outage")["zones"][ZONE]["SET"]
        if spec.get("pixel"):
            names = ["Aperture_F05_B518", "OverlapLeft_F05_B518", "OverlapRight_F05_B518"]
            sun = "Surface Outside Face Sunlit Fraction"
            panel_data = output_series_many(db, [(var, name, unit) for name in names
                                                  for var, unit in ((SOLAR, "W"), (sun, ""))], window=(t0, t1))
            result["panels"] = {}
            for (var, name, _), (_, series, step) in panel_data.items():
                if step != 1 or len(series) != 1440:
                    raise ModelError("Incomplete panel observations.")
                result["panels"].setdefault(name, {})[var] = sum(series) / len(series)
            result["total_mean_w"] = sum(v[SOLAR] for v in result["panels"].values())
        outer = ("Schedule Value", "Always On Fraction", "")
        door = ("Schedule Value", DOOR, "")
        mixing = (MIXING, ZONE, "m3/s")
        outputs = output_series_many(db, [outer, door, mixing], window=(t0 - timedelta(days=14), t2))
    if set(outputs[outer][1]) != {1} or any(series[2] != 1 for series in outputs.values()):
        raise ModelError("The permanent exterior opening or one-minute output changed.")
    stamps, schedule, _ = outputs[door]
    event = [i for i, stamp in enumerate(stamps) if t0 <= stamp < t1]
    flow = outputs[mixing][1]
    if len(event) != 1440 or outputs[mixing][0] != stamps:
        raise ModelError("Incomplete door diagnostics.")
    result.update(exterior_open_fraction=.5, door_schedule_hours=sum(schedule[i] for i in event)/60,
                  mean_mixing_m3_s=sum(flow[i] for i in event)/len(event))
    return result, schedule, event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", default="taoyuan_20261227_r5")
    parser.add_argument("--pixel", action="store_true", help="Use matched PixelCounting 512 (requires graphics)")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    model = get_model("taoyuan_11a_b_l0", args.revision)
    if not registered(model):
        raise ModelError("Select a calibrated inner-balcony package.")
    options, _ = discover(model, EVENT)
    glass_ids = {o["parameter"]["product"]["id"] for o in options if o["type"] == "window_glazing"}
    if CASES["window_glazing"] not in glass_ids:
        CASES["window_glazing"] = "glass-v1-A2"
    if args.verify_only:
        # Old receipts retain their exact parameters even after an ID library change.
        previous = json.loads((root / "acceptance.json").read_text())["cases"]["window_glazing"]
        if "product" in previous.get("parameter", {}):
            if previous["parameter"]["product"]["id"] in glass_ids:
                CASES["window_glazing"] = previous["parameter"]["product"]["id"]
            else:
                old = select(options, "window_glazing", CASES["window_glazing"])
                options.append({**old, "parameter": previous["parameter"], "id": previous["option"]})
                CASES["window_glazing"] = previous["parameter"]["product"]["id"]
    cases = {"base": None, **{k: select(options, k, i) for k, i in CASES.items()}}
    spec = dict(EVENT, zones=[ZONE], adapter_sha256=adapter_digest(MEASURE.parent, 24),
                **diagnostic_conditions(dict(diagnostic_outputs=OUTPUTS)))
    spec["pixel"] = args.pixel
    report = dict(pixel_resolution=512 if args.pixel else None, model=model.describe(), source=model.manifest, event=EVENT, zone=ZONE,
                  weather_sha256=fingerprint(model.folder / json.loads(model.entry.read_text())["weather_file"]),
                  cases={})
    for case, item in cases.items():
        if not args.verify_only:
            simulate(model, case, item, case_folder(root, case), spec)
        inputs = inspect_case(model, case, item, root, spec)
        result, schedule, event = inspect_output(root, case, spec, inputs)
        if case == "base":
            reference = schedule
        expected = reference.copy()
        if case == "natural_ventilation":
            for i in event:
                expected[i] = 1
            if result["mean_mixing_m3_s"] <= report["cases"]["base"]["mean_mixing_m3_s"]:
                raise ModelError("No increase in the measured bedroom mixing flow.")
        if schedule != expected:
            raise ModelError(f"Unexpected door schedule in {case}.")
        report["cases"][case] = result
        print(case, result["SET"]["degree_hours_c_h"], flush=True)
    (root / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
