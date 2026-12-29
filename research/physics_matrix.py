"""Parallel whole-building factorial screening on an audited outage IDF."""
import argparse
import csv
import json
import re
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from functools import partial
from hashlib import sha256
from itertools import product
from time import monotonic, time_ns
from uuid import uuid4

from ..energyplus import inner_balcony
from ..energyplus.building_scope import grouped
from ..energyplus.catalog import ModelError, read_json, local_path, valid_id
from ..energyplus.native import convert_idf, energyplus_executable
from ..energyplus.run_results import load_simulation_result
from ..energyplus.simulation import RunCancelled, launch_solver
from ..energyplus.scenario_runs import audit_simulation
from ..metrics.energyplus_sql import open_outputs, output_series_many
from ..metrics.resilience import score_resilience, thermal_series
from ..workspace import candidate_lock, display_path, fingerprint, tree_digest, workspace_path
from .outage_study import OutageDriver
from .compare_fidelity import confirmation
from .objectives import evaluate_air, rank_air, validate_criteria
from .store import require_visible_study, save_json, study_path
from .study_scores import resilience_score

GLASS, ROOF = "window_glazing", "roof_insulation"
BALCONY_SCREEN_WARMUP_DAYS = 100
FIELDS = {GLASS: ("WindowMaterial:SimpleGlazingSystem", "solar_heat_gain_coefficient"),
          ROOF: ("Material", "thickness")}


def aggregate_weather(source, dest):
    """Invert only verified tenfold subdivision, preserving states and summing rain."""
    with source.open() as src, dest.open("w", newline="") as out:
        reader = csv.reader(src)
        header = [next(reader) for _ in range(8)]
        if header[7][2] != "60" or "1 minute zero-order subdivision of original 10 minute" not in header[6][1]:
            raise ModelError("Screening needs a verified 10-minute source EPW.")
        header[7][2] = "6"
        header[6][1] = "Verified reversal of tenfold subdivision"
        writer = csv.writer(out, lineterminator="\n")
        writer.writerows(header)
        for n, first in enumerate(reader):
            block = [first] + [next(reader, None) for _ in range(9)]
            for i, row in enumerate(block):
                if (not row or len(row) != 35 or row[:4] != first[:4] or row[5:] != first[5:]
                        or int(row[4]) != 10 * (n % 6) + i + 1):
                    raise ModelError("EPW has unresolved sub-interval variation or missing records.")
            first[4] = block[-1][4]
            for col, missing in [(33, 999), (34, 99)]:
                if float(first[col]) < missing:
                    first[col] = str(float(first[col]) * 10)
            writer.writerow(first)


def material_key(model, item):
    """Require exact exterior coverage and exclusive use of the shared layer."""
    kind = item["type"]
    if kind not in FIELDS or not grouped(item):
        raise ModelError("Only whole-building glazing and roof insulation are supported.")
    owners = model["BuildingSurface:Detailed"]
    if kind == GLASS:
        category = "FenestrationSurface:Detailed"
        targets = {name: obj for name, obj in model[category].items() if obj["surface_type"] == "Window"
                   and owners[obj["building_surface_name"]]["outside_boundary_condition"] == "Outdoors"}
    else:
        category = "BuildingSurface:Detailed"
        targets = {name: obj for name, obj in owners.items() if obj["surface_type"] == "Roof"
                   and obj["outside_boundary_condition"] == "Outdoors"}
    members = item["target"]["members"]
    if (not targets or set(targets) != {m["name"] for m in members}
            or len(targets) != len(members) or len(members) != item["target"]["count"]):
        raise ModelError("Frozen targets and solver scope differ.")
    names = set()
    for m in members:
        surface = targets[m["name"]]
        parent = owners[surface["building_surface_name"]] if kind == GLASS else surface
        if parent["zone_name"].upper() != m["zone"].upper():
            raise ModelError("Target zone mismatch.")
        stack = model["Construction"][surface["construction_name"]]
        layer = "outside_layer" if kind == GLASS or not m["layer_index"] else f"layer_{m['layer_index']+1}"
        name = stack[layer]
        props = model[FIELDS[kind][0]][name]
        if kind == ROOF:
            if (name != m["material"] or props["thickness"] != m["thickness_m"]
                    or props["conductivity"] != m["conductivity_w_mk"]):
                raise ModelError("Roof layer mismatch.")
        else:
            if (props["u_factor"], props["solar_heat_gain_coefficient"], props["visible_transmittance"]) != tuple(
                    m["glazing"][key] for key in ("u_factor", "shgc", "visible_transmittance")):
                raise ModelError("Glazing mismatch.")
        names.add(name)
    if len(names) != 1:
        raise ModelError("Expected one uniform layer.")
    name = names.pop()
    stacks = {k for k, layers in model["Construction"].items() if name in layers.values()}
    users = {(typ, key) for typ, records in model.items() for key, rec in records.items()
             if rec.get("construction_name") in stacks}
    if users != {(category, obj) for obj in targets}:
        raise ModelError("Material also affects non-target construction users.")
    return name


def patch(text, kind, name, value):
    # Only the canonical OpenStudio export. EnergyPlus independently parses the result below.
    pattern = rf"(?m)^(Timestep,.*\n\s*)60(?=;)" if kind == "Timestep" else (
        rf"(?m)^({re.escape(kind)},.*\n\s*{re.escape(name)},.*\n[^\n]+\n\s*)[\d.eE+-]+(?=,)")
    result, n = re.subn(pattern, lambda match: match[1] + str(value), text)
    if n != 1:
        raise ModelError(f"Expected one canonical {kind} entry for {name}.")
    return result


def bind_balcony_glass(text, expected, item, glass):
    """Give only verified panes a new equivalent assembly. Leave shared layers intact."""
    if not grouped(item) or item["parameter"]["baseline"] is not None:
        raise ModelError("Expected a whole-building mixed glazing product.")
    pending = inner_balcony.native_panes(expected, item["target"])
    construction = "Retrofit Equivalent Window"
    layer = construction + " Layer"
    typ, field = FIELDS[GLASS]
    if construction in expected["Construction"] or layer in expected[typ]:
        raise ModelError("Retrofit glazing already exists.")
    props = {"u_factor": glass["u_factor"], field: glass["shgc"],
             "visible_transmittance": glass["visible_transmittance"]}
    expected[typ][layer] = props
    expected["Construction"][construction] = {"outside_layer": layer}

    def replace(match):
        name = match[2].strip()
        if name not in pending:
            return match[0]
        pending.remove(name)
        expected["FenestrationSurface:Detailed"][name]["construction_name"] = construction
        return match[1] + construction

    pattern = r"(?m)^(FenestrationSurface:Detailed,.*\n\s*([^,\n]+),.*\n\s*Window,.*\n\s*)[^,\n]+(?=,)"
    text = re.sub(pattern, replace, text)
    if pending:
        raise ModelError("Missing canonical window construction entries.")
    values = ", ".join(map(str, props.values()))
    return text + f"\n{typ}, {layer}, {values};\nConstruction, {construction}, {layer};\n"


def build(text, model, choices, minutes):
    expected = deepcopy(model)
    if minutes == 10 and next(iter(expected["Timestep"].values())).get("number_of_timesteps_per_hour") != 6:
        text = patch(text, "Timestep", "", 6)
        next(iter(expected["Timestep"].values()))["number_of_timesteps_per_hour"] = 6
        if inner_balcony.APERTURE in expected.get("Construction", {}):
            # At 10 min, the R6 roof variant can still be converging on day 25.
            # Extend only the blank cap for all arms, preserving both tolerances and EMS.
            building, = expected["Building"].values()
            if "maximum_number_of_warmup_days" not in building:
                text, count = re.subn(r"(?m)^([ \t]*)(?=,[ \t]*!- Maximum Number of Warmup Days\b)",
                                      lambda m: m[1] + str(BALCONY_SCREEN_WARMUP_DAYS), text)
                if count != 1:
                    raise ModelError("Expected a single default warmup limit.")
                building["maximum_number_of_warmup_days"] = BALCONY_SCREEN_WARMUP_DAYS
    for item in choices:
        typ, field = FIELDS[item["type"]]
        param = item["parameter"]
        glass = param.get("product") if item["type"] == GLASS else None
        if glass is not None:
            from ..energyplus.glazing import product_id, registered_glass
            if not registered_glass(glass) or item["id"] != product_id(glass) or glass["shgc"] != param["value"]:
                raise ModelError("Invalid glazing product or ID.")
            if any("assembly" in m for m in item["target"]["members"]):
                text = bind_balcony_glass(text, expected, item, glass)
                continue
        name = material_key(model, item)
        if expected[typ][name][field] != param["baseline"]:
            raise ModelError("Baseline value changed.")
        if item["type"] == ROOF and ("board" in param or item["id"].startswith("roof-")):
            from ..energyplus.roof_boards import properties, validate
            values = properties(validate(item))
            block = (rf"(?m)^({re.escape(typ)},.*\n\s*{re.escape(name)},.*\n[^\n]+\n\s*)"
                     + r"[\d.eE+-]+(,.*\n\s*)"*3 + r"[\d.eE+-]+(?=,)")
            text, n = re.subn(block, lambda m: "".join(a+str(b) for a,b in zip(m.groups(), values.values(), strict=True)), text)
            if n != 1:
                raise ModelError("Expected a single complete roof material.")
            expected[typ][name].update(zip(("thickness","conductivity","density","specific_heat"), values.values(), strict=True))
            continue
        if glass is not None:
            block = rf"(?m)^({re.escape(typ)},.*\n\s*{re.escape(name)},.*\n\s*)[\d.eE+-]+(,.*\n\s*)[\d.eE+-]+(,.*\n\s*)[\d.eE+-]+(?=;)"
            values = (glass["u_factor"], glass["shgc"], glass["visible_transmittance"])
            text, n = re.subn(block, lambda m: "".join(a + str(b) for a, b in zip(m.groups(), values)), text)
            if n != 1:
                raise ModelError("Expected one complete SimpleGlazingSystem record.")
            expected[typ][name].update(zip(("u_factor", field, "visible_transmittance"), values))
            continue
        text = patch(text, typ, name, param["value"])
        expected[typ][name][field] = param["value"]
    return text, expected


def measure(folder, run, frozen):
    audit = audit_simulation(folder, run.settings)
    t0, t1, t2 = run.outage_window()
    with open_outputs(folder / "eplusout.sql") as db:
        metrics = score_resilience(db, run.zones, t0, t1, t2, "outage")
        peaks = {zone: float(max(data["air"])) for zone, _, data in
                 thermal_series(db, run.zones, (t0, t1), index="air")}
        diagnostics = {}
        # New contracts may request other mechanisms and multiple variables for a key.
        # The native two-factor runner only interprets its own physical endpoints.
        units = {"Surface Window Transmitted Solar Radiation Rate": "W",
                 "Surface Inside Face Conduction Heat Transfer Rate per Area": "W/m2"}
        requests = [(variable, key, units[variable])
                    for key, variable in run.settings["diagnostic_outputs"] if variable in units]
        for (variable, key, unit), (_, series, _) in output_series_many(db, requests, window=(t0, t1)).items():
            diagnostics[key] = {"variable": variable, "unit": unit, "mean": sum(series)/len(series),
                                "peak": max(series), "samples": len(series)}
    scores = {"SET": resilience_score(metrics["zones"], "SET", frozen["score_method"])["score"]}
    return dict(audit=audit, metrics=metrics, scores=scores, air_peak_c=peaks, diagnostics=diagnostics)


def check_stop(cancel_file):
    if cancel_file and cancel_file.exists():
        raise RunCancelled


def solve(root, run, frozen, executable, weather, raw, model, choices, minutes, reuse, cancel_file=None):
    check_stop(cancel_file)
    started = monotonic()
    text, expected = build(raw, model, choices, minutes)
    inputs = {"in.idf": sha256(text.encode()).hexdigest(), "epw": fingerprint(weather),
              "solver": fingerprint(executable)}
    key = sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    slot = root / key
    slot.mkdir(exist_ok=True)
    with candidate_lock(slot):
        check_stop(cancel_file)
        receipt = slot / "verified.json"
        cached = reuse and receipt.is_file()
        files = ("in.idf", "eplusout.sql", "eplusout.err", "eplusout.end")
        if cached:
            saved = read_json(receipt)
            folder = slot / saved["attempt"]
            if (folder.resolve().parent != slot or saved["inputs"] != inputs
                    or saved["outputs"] != {f: fingerprint(folder/f) for f in files}):
                raise ModelError("Cached physics artifact changed.")
        else:
            folder = slot / uuid4().hex
            folder.mkdir()
            (folder / "in.idf").write_text(text)
            save_json(folder / "request.json", dict(inputs=inputs, choices=[c["id"] for c in choices]))
        if convert_idf(folder / "in.idf", executable) != expected:
            raise ModelError("Unexpected change in submitted IDF.")
        elapsed = solver_start_ns = solver_end_ns = None
        if not cached:
            start = monotonic()
            solver_start_ns = time_ns()
            code = launch_solver([str(executable), "-w", str(weather), "in.idf"], folder / "in.idf",
                                 folder / "solver.log", run.settings["timeout_seconds"], cancel_file)
            solver_end_ns = time_ns()
            if code:
                raise ModelError(f"EnergyPlus exited with code {code}. See {display_path(folder)}/solver.log")
            elapsed = monotonic() - start
        if ("Completed Successfully" not in (folder / "eplusout.end").read_text()
                or fingerprint(folder / "in.idf") != inputs["in.idf"] or fingerprint(weather) != inputs["epw"]):
            raise ModelError("EnergyPlus did not finish with requested inputs.")
        results = measure(folder, run, frozen)
        if results["audit"]["interval_minutes"] != minutes:
            raise ModelError("Solver timestep mismatch.")
        outputs = {f: fingerprint(folder/f) for f in files}
        if not cached:
            save_json(receipt, dict(attempt=folder.name, inputs=inputs, outputs=outputs))
        return dict(options=[c["id"] for c in choices], coverage={c["type"]: c["target"]["count"] for c in choices},
                    inputs=inputs, outputs=outputs, folder=display_path(folder), cache_hit=cached, solver_s=elapsed,
                    solver_start_ns=solver_start_ns, solver_end_ns=solver_end_ns,
                    elapsed_s=monotonic()-started, **results)


def factorial(rows, index):
    scores = {tuple(row["options"]): row["scores"][index] for row in rows}
    base = scores[()]
    effects = []
    for pair, joint in scores.items():
        if len(pair) != 2:
            continue
        a, b = (scores[(key,)] for key in pair)
        effects.append(dict(pair=pair, total=joint-base, glazing_given_roof=joint-b,
                            roof_given_glazing=joint-a, interaction=joint-a-b+base))
    return {"ranking": sorted(scores, key=scores.get, reverse=True), "effects": effects}


def prepare_solver(batch, root, run, frozen, executable, weather, idf, minutes, reuse, cancel_file):
    """Bind one audited environment. The caller chooses individual rows or a full grid."""
    if minutes == run.audit["interval_minutes"]:
        pass  # The registered subhourly EPW already matches this control.
    elif minutes == 10 and run.audit["interval_minutes"] == 1:
        aggregate_weather(weather, batch / "screen.epw")
        weather = batch / "screen.epw"
    else:
        raise ModelError("Requested timestep does not match the frozen weather and baseline.")
    model = convert_idf(idf, executable)
    if inner_balcony.APERTURE in model.get("Construction", {}):
        inner_balcony.inventory(idf)
    return partial(solve, root, run, frozen, executable, weather, idf.read_text(), model,
                   minutes=minutes, reuse=reuse, cancel_file=cancel_file)


def run_cell(batch, compute, run, criteria, choices):
    path = batch / ("+".join(c["id"] for c in choices) + ".json" if choices else "base.json")
    try:
        row = compute(choices)
        if criteria is not None:
            row["air"] = evaluate_air(row, run, criteria)
        save_json(path, row)
        return row
    except Exception as error:
        save_json(path, {"status": "failed", "error": str(error)})
        raise


def native_context(study_id, ids):
    source = study_path(study_id)
    require_visible_study(source)
    driver = OutageDriver(source)
    frozen = driver.frozen
    if (driver.settings.annual or not driver.settings.zones
            or tree_digest(driver.baseline.folder) != frozen["baseline_sha256"]):
        raise ModelError("Requires a frozen, zone-scored outage batch.")
    driver.require_prepared_baseline()
    run = load_simulation_result(driver.state["baseline"]["run"])
    sql, idf = run.artifact_paths()
    weather = local_path(driver.baseline.folder, read_json(driver.baseline.entry)["weather_file"], base=driver.baseline.entry.parent)
    executable = energyplus_executable()
    if (not executable or fingerprint(executable) != run.settings["solver_sha256"]
            or fingerprint(weather) != run.settings["weather_sha256"] or run.audit["interval_minutes"] not in (1, 10)):
        raise ModelError("Solver, baseline or weather does not match.")
    options = {opt["id"]: opt for opt in frozen["candidates"]}
    if len(set(ids)) != len(ids) or any(not valid_id(i) or i not in options or options[i]["type"] not in FIELDS for i in ids):
        raise ModelError("Choose distinct frozen option IDs for glazing and insulation.")
    if "contract_digest" not in driver.state:
        from .retrofit_options import frozen_options
        current = {o["id"]: o for o in frozen_options(driver.baseline)}
        if any(options[i] != current.get(i) for i in ids):
            raise ModelError("Historical option no longer matches its registered implementation.")
    return source, frozen, run, sql, idf, weather, executable, options


def confirm_variant(study_id, ids, cancel_file=None):
    """Recheck exactly one nominated screen winner against the already audited native Web baseline."""
    start = monotonic()
    check_stop(cancel_file)
    source, frozen, run, sql, idf, weather, solver, options = native_context(study_id, ids)
    if len({options[i]["type"] for i in ids}) != len(ids):
        raise ModelError("Choose at most one setting per intervention.")
    reference = measure(sql.parent, run, frozen)
    result = dict(study_id=study_id, contract_sha256=fingerprint(source/"contract.json"),
                  baseline_sql=fingerprint(sql), baseline_idf=fingerprint(idf), baseline_folder=display_path(sql.parent),
                  baseline=reference, minutes=run.audit["interval_minutes"], options=ids)
    if ids:
        root = workspace_path(f"workbench/physics/{study_id}")
        root.mkdir(exist_ok=True, parents=True)
        row = solve(root, run, frozen, solver, weather, idf.read_text(), convert_idf(idf, solver),
                    [options[i] for i in ids], run.audit["interval_minutes"], True, cancel_file)
        result["candidate"] = row
    else:
        row = reference
    result["delta"] = {k: row["scores"][k]-v for k, v in reference["scores"].items()}
    result["elapsed_s"] = monotonic()-start
    return result


def _init_worker(execute):
    # The large immutable IDF and parsed model cross the process boundary once per worker.
    global _worker_cell
    _worker_cell = execute


def _apply_cell(choices):
    return _worker_cell(choices)


def matrix(study_id, ids, minutes=10, workers=4, reuse=False, criteria=None, cancel_file=None):
    check_stop(cancel_file)
    start = monotonic()
    if not 1 <= workers <= 8 or minutes not in (1, 10):
        raise ModelError("Invalid worker count or timestep.")
    source, frozen, run, sql, idf, weather, executable, options = native_context(study_id, ids)
    axes = [[None]+[options[i] for i in ids if options[i]["type"] == k] for k in FIELDS]
    if any(len(axis) < 2 for axis in axes):
        raise ModelError("Each factor needs at least one approved ID.")
    combos = [[c for c in pair if c] for pair in product(*axes)]
    if criteria is not None:
        validate_criteria(criteria, [[item["id"] for item in choices] for choices in combos])
    root = workspace_path(f"workbench/physics/{study_id}")
    batch = root / uuid4().hex
    batch.mkdir(parents=True)
    meta = dict(study_id=study_id, criteria=criteria, contract_sha256=fingerprint(source/"contract.json"), baseline_sql=fingerprint(sql),
                baseline_idf=fingerprint(idf), minutes=minutes, workers=workers, ids=ids, reuse=reuse,
                source_weather_sha256=run.settings["weather_sha256"])
    save_json(batch / "design.json", meta)
    compute = prepare_solver(batch, root, run, frozen, executable, weather, idf, minutes, reuse, cancel_file)
    execute = partial(run_cell, batch, compute, run, criteria)
    with ProcessPoolExecutor(max_workers=min(workers, len(combos)), initializer=_init_worker,
                             initargs=(execute,)) as pool:
        rows = list(pool.map(_apply_cell, combos))
    check_stop(cancel_file)
    if minutes == run.audit["interval_minutes"]:
        reference = measure(sql.parent, run, frozen)
        if any(rows[0][key] != value for key, value in reference.items()):
            raise ModelError("Native rerun did not reproduce the frozen full-resolution reference.")
    report = dict(**meta, elapsed_s=monotonic()-start, rows=rows, screening_only=minutes != run.audit["interval_minutes"],
                  analyses={"SET": factorial(rows, "SET")})
    if criteria is not None:
        report["analyses"]["air"] = {"ranking": rank_air(rows)}
    path = batch / "report.json"
    save_json(path, report)
    return path


def search(study_id, ids, criterion="SET", *, criteria=None, workers=4, reuse=False, cancel_file=None, progress=None):
    """Screen all combinations, confirm the leading feasible pair and its two ablations."""
    if criterion not in ("SET", "air") or (criterion == "air" and criteria is None):
        raise ModelError("Specify SET or air with a documented threshold.")
    kwargs = dict(workers=workers, reuse=reuse, criteria=criteria, cancel_file=cancel_file)
    screen = matrix(study_id, ids, minutes=10, **kwargs)
    report = read_json(screen)
    ranking = report["analyses"][criterion]["ranking"]
    feasible = {tuple(row["options"]) for row in report["rows"] if row.get("air", {}).get("feasible", True)}
    pair = next((option for option in ranking if len(option) == 2 and tuple(option) in feasible), None)
    if pair is None:
        raise ModelError("No feasible pair to test.")
    if progress:
        progress(screen, pair)
    native_minutes = 1 if report.get("screening_only", True) else 10
    if native_minutes == 10:
        kwargs["reuse"] = False
    full = matrix(study_id, pair, minutes=native_minutes, **kwargs)
    check_stop(cancel_file)
    result = {"criterion": criterion, "pair": pair, **confirmation(screen, full)}
    save_json(screen.parent / "confirmation.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("ids", nargs="+")
    parser.add_argument("--minutes", type=int, choices=[1, 10], default=10)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--criteria", type=argparse.FileType("r"), help="Frozen threshold, basis and optional quotes JSON")
    parser.add_argument("--confirm", nargs="?", const="SET", choices=["SET", "air"],
                        help="Re-solve the top interaction and both single factors at the baseline timestep (default SET)")
    parser.add_argument("--reuse", action="store_true", help="Reuse verified raw files and recompute metrics")
    args = parser.parse_args()
    confirm = vars(args).pop("confirm")
    if args.criteria:
        args.criteria = json.load(args.criteria)
    if confirm and (args.minutes != 10 or confirm == "air" and args.criteria is None):
        parser.error("Confirmation starts at 10 minutes. Air ranking needs --criteria.")
    if confirm:
        vars(args).pop("minutes")
        result = search(**vars(args), criterion=confirm)
        print(result["screen"], result["full"], sep="\n")
    else:
        print(matrix(**vars(args)))
