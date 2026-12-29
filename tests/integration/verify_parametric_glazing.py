"""Check registered parametric choices, edited OSM and translated IDF on both 1227 copies."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp
from concurrent.futures import ThreadPoolExecutor

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.inspection import input_path
from agent.energyplus.measures import prepare_operations
from agent.energyplus.openstudio import resolve_openstudio
from agent.research.design_space import discover


def verify(case):
    building, revision, cell, expected = case
    model = get_model(building, revision)
    options, _ = discover(model, dict(scenario="outage", outage_date="2026-08-09", start_hour=0,
                                      outage_hours=24), only="window_glazing")
    cells = {item["parameter"]["design_cell"] for item in options}
    if len(options) != 9 or cells != set("A2 A6 A9 B2 B6 B9 C1 C6 C9".split()):
        raise ModelError("Unexpected number of parametric glazing options")
    item, = [o for o in options if o["parameter"]["design_cell"] == cell]
    print(revision, len(options), item["parameter"]["product"], flush=True)
    (measure, op), = prepare_operations({"measure": item}, model, frozen_option=item)
    folder = Path(mkdtemp(prefix="glass-"+cell+"-")) / "candidate"
    print(folder, flush=True)
    shutil.copytree(model.folder, folder)
    seed = input_path(model, "source")[0]
    edited = folder / seed.relative_to(model.folder)
    receipt = measure.apply(edited, op)
    if "error" in receipt:
        raise ModelError(receipt["error"])
    source = measure.verify(seed, edited, op, receipt)
    with (folder / "translate.log").open("w") as log:
        subprocess.run([resolve_openstudio(), "run", "-m", "-w", folder / model.entry.name],
                       cwd=folder, stdout=log, stderr=subprocess.STDOUT, check=True)
    solver = measure.verify(input_path(model, "solver")[0], folder / "run/in.idf", op, receipt)
    if source["target_count"] != expected or solver["target_count"] != expected:
        raise ModelError("Incorrect glazing scope")
    (folder / "verified.json").write_text(json.dumps(dict(targets=expected, parameter=item["parameter"])))
    print(revision, cell, expected, "OSM + IDF verified", flush=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(verify, [("taoyuan_11a_b_l0", "taoyuan_20261227_r6", "B9", 271),
                               ("liyuan_2_tower", "liyuan_20261227_r4", "A2", 46)]))
