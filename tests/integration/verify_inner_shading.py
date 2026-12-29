"""Matched GPU check for the three modeled portions of the B518 balcony window."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

from agent.energyplus.catalog import ModelError
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import audit_simulation
from agent.energyplus.taoyuan_controls import EVENT
from agent.metrics.energyplus_sql import open_outputs, output_series_many
from agent.metrics.resilience import score_resilience
from agent.tests.integration.verify_inner_balcony import SOLAR, ZONE
from agent.workspace import fingerprint

PARTS = ("Aperture_F05_B518", "OverlapLeft_F05_B518", "OverlapRight_F05_B518")
SUN = "Surface Outside Face Sunlit Fraction"
METHOD = "PixelCounting,Periodic,20,15000,SutherlandHodgman,512"


def pixel_input(source):
    text = source.read_text()
    if "ShadowCalculation," in text:
        raise ModelError("Expected a default shadow solver in the verified source.")
    text += f"\nShadowCalculation,{METHOD};\n"
    for name in PARTS:
        text += f"Output:Variable,{name},{SUN},Timestep;\n"
    return text + f"Output:Variable,{PARTS[-1]},{SOLAR},Timestep;\n"


def check(root, case, weather, verify_only):
    source = root / case / "minute/in.idf"
    accepted = json.loads((root / "acceptance.json").read_text())
    if (fingerprint(source) != accepted["cases"][case]["input_sha256"]
            or fingerprint(weather) != accepted["weather_sha256"]):
        raise ModelError("Expected the same accepted IDF and weather as the six-measure comparison.")
    folder = root / "pixel512-native" / case
    expected = pixel_input(source)
    actual = folder / "in.idf"
    if not verify_only:
        folder.mkdir(parents=True)
        actual.write_text(expected)
        solver = resolve_openstudio().parent.parent / "EnergyPlus/energyplus"
        with (folder / "solve.log").open("w") as log:
            subprocess.run([solver, "-w", weather, "in.idf"], cwd=folder, stdout=log,
                           stderr=subprocess.STDOUT, check=True, timeout=7200)
    if actual.read_text() != expected or f",{METHOD}," not in (folder / "eplusout.eio").read_text():
        raise ModelError("Unmatched geometry or shadow-calculation settings.")
    audit = audit_simulation(folder, dict(EVENT, zones=[ZONE]))
    t0, t1, t2 = outage_window(EVENT)
    with open_outputs(folder / "eplusout.sql") as db:
        score = score_resilience(db, [ZONE], t0, t1, t2, "outage")["zones"][ZONE]["SET"]
        outputs = output_series_many(db, [(variable, name, unit) for name in PARTS
                                           for variable, unit in ((SUN, ""), (SOLAR, "W"))], window=(t0, t1))
    means = {}
    for (variable, name, _), (_, series, minutes) in outputs.items():
        if len(series) != 1440 or minutes != 1:
            raise ModelError("Incomplete shading time series.")
        means.setdefault(name, {})[variable] = sum(series) / len(series)
    return dict(SET=score, audit=audit, panels=means, total_mean_w=sum(row[SOLAR] for row in means.values()),
                idf_sha256=fingerprint(actual), sql_sha256=fingerprint(folder / "eplusout.sql"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    weather, = (root / "base/inputs").glob("*.epw")
    cases = ("base", "window_shading")
    with ThreadPoolExecutor(2) as pool:
        results = dict(zip(cases, pool.map(lambda k: check(root, k, weather, args.verify_only), cases)))
    report = dict(method=METHOD, event=EVENT, zone=ZONE, cases=results, weather_sha256=fingerprint(weather))
    (root / "pixel512-native/comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    for key, row in results.items():
        print(key, row["total_mean_w"], row["SET"]["degree_hours_c_h"])


if __name__ == "__main__":
    main()
